import io
import socket
from PIL import Image
import pytest
from app import db
from app.config import settings
from app.services.url_safety import validate_url, is_ip_blocked, is_host_allowed
from app.services.image_pipeline import process_image, ImagePipelineError, get_image_sha256
from app.services.rate_limit import limiter
from app.services.tryon.jobs import compute_cache_key, submit_job, get_job
from app.services.tryon.person import save_person_image, get_person_bytes, delete_person
from app.services.tryon.garment import resolve_garment


@pytest.fixture(autouse=True)
def setup_isolated_env(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test_p2.db")
    db.init_db()
    limiter.reset_for_tests()
    yield


def test_url_safety_https_and_private_ips(monkeypatch):
    # Reject non-https
    safe, msg = validate_url("http://amazon.in/dp/12345")
    assert not safe
    assert "https" in msg.lower()

    # Reject localhost / loopback
    safe, msg = validate_url("https://127.0.0.1/test.jpg")
    assert not safe

    # Reject cloud metadata IP
    safe, msg = validate_url("https://169.254.169.254/latest/meta-data")
    assert not safe

    # Reject private RFC1918 IPs
    safe, msg = validate_url("https://192.168.1.1/router.jpg")
    assert not safe

    safe, msg = validate_url("https://10.0.0.5/test.jpg")
    assert not safe

    # Reject unallowed hosts
    safe, msg = validate_url("https://untrusted-evil-site.com/image.jpg")
    assert not safe
    assert "not in the trusted domain allowlist" in msg

    # Allowed hosts check
    assert is_host_allowed("m.media-amazon.com")
    assert is_host_allowed("rukminim2.flixcart.com")
    assert is_host_allowed("assets.myntassets.com") is False  # Unless in allowed list
    assert is_host_allowed("myntra.com")


def test_image_pipeline_sanitization_and_bounds():
    # 1. Reject SVG / XML / HTML
    svg_payload = b"<svg width='100' height='100'><circle cx='50' cy='50' r='40'/></svg>"
    with pytest.raises(ImagePipelineError, match="Vector"):
        process_image(svg_payload)

    html_payload = b"<html><body><script>alert(1)</script></body></html>"
    with pytest.raises(ImagePipelineError):
        process_image(html_payload)

    # 2. Reject animated GIF
    gif_buf = io.BytesIO()
    f1 = Image.new("RGB", (600, 600), (255, 0, 0))
    f2 = Image.new("RGB", (600, 600), (0, 255, 0))
    f1.save(gif_buf, format="GIF", save_all=True, append_images=[f2])
    with pytest.raises(ImagePipelineError, match="format|Animated"):
        process_image(gif_buf.getvalue())

    # 3. Valid large image is downscaled to max 1024px long side
    large_img = Image.new("RGB", (2000, 1000), (100, 150, 200))
    bio = io.BytesIO()
    large_img.save(bio, format="JPEG")
    sanitized, hsh, w, h = process_image(bio.getvalue(), max_long_side=1024)
    assert max(w, h) == 1024
    assert min(w, h) == 512
    assert len(hsh) == 64

    # 4. Hash determinism
    sanitized2, hsh2, _, _ = process_image(bio.getvalue(), max_long_side=1024)
    assert hsh == hsh2


def test_rate_limiting_sliding_window_and_quotas():
    # 1. Per-key rate limit
    for _ in range(5):
        assert limiter.check_rate_limit("client_1", limit=5) is True
    assert limiter.check_rate_limit("client_1", limit=5) is False

    # 2. Session daily limit
    sess_id = "sess_xyz_123"
    assert limiter.check_session_daily_limit(sess_id, limit=2) is True
    limiter.record_usage(sess_id)
    assert limiter.check_session_daily_limit(sess_id, limit=2) is True
    limiter.record_usage(sess_id)
    assert limiter.check_session_daily_limit(sess_id, limit=2) is False

    # 3. Global daily limit
    assert limiter.check_global_daily_limit(limit=3) is True
    limiter.record_usage("sess_other")
    assert limiter.check_global_daily_limit(limit=3) is False


def test_cache_key_stability():
    k1 = compute_cache_key("person_abc", "garment_123", "tops", "fashn", "high")
    k2 = compute_cache_key("person_abc", "garment_123", "tops", "fashn", "high")
    assert k1 == k2

    # Different category changes key
    k3 = compute_cache_key("person_abc", "garment_123", "bottoms", "fashn", "high")
    assert k1 != k3


@pytest.mark.asyncio
async def test_person_and_garment_lifecycle_and_jobs(monkeypatch):
    # 1. Create person image
    p_img = Image.new("RGB", (600, 800), (200, 200, 200))
    p_bio = io.BytesIO()
    p_img.save(p_bio, format="JPEG")
    person_id, p_hash, pw, ph = save_person_image(p_bio.getvalue(), session_id="test_sess")
    assert person_id.startswith("p_")
    assert get_person_bytes(person_id) is not None

    # 2. Create garment
    g_img = Image.new("RGB", (600, 600), (40, 100, 220))
    g_bio = io.BytesIO()
    g_img.save(g_bio, format="PNG")
    g_res = await resolve_garment(image_bytes=g_bio.getvalue(), category_hint="tops")
    garment_id = g_res["garment_id"]
    assert garment_id.startswith("g_")

    # 3. Submit Try-On job
    job = await submit_job(
        session_id="test_sess",
        person_id=person_id,
        garment_id=garment_id,
        category="tops",
        provider_name="fashn",
    )
    job_id = job["id"]
    assert job["status"] in ("queued", "preparing", "generating", "done")

    # 4. In-flight dedup: submit same job again returns existing job
    duplicate_job = await submit_job(
        session_id="test_sess",
        person_id=person_id,
        garment_id=garment_id,
        category="tops",
        provider_name="fashn",
    )
    assert duplicate_job["id"] == job_id

    # Clean up person
    assert delete_person(person_id) is True
    assert get_person_bytes(person_id) is None
