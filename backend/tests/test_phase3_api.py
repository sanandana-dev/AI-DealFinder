import base64
import io
from PIL import Image
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app import db
from app.config import settings
from app.services.rate_limit import limiter


@pytest.fixture(autouse=True)
def setup_api_env(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test_api.db")
    db.init_db()
    limiter.reset_for_tests()
    # Enable feature flag for tests
    monkeypatch.setattr(settings, "tryon_enabled", True)
    monkeypatch.setattr(settings, "virtual_tryon_dev_mode", True)
    yield


def test_tryon_feature_flag_gate(monkeypatch):
    client = TestClient(app)
    # Turn off both flags
    monkeypatch.setattr(settings, "tryon_enabled", False)
    monkeypatch.setattr(settings, "virtual_tryon_dev_mode", False)

    res = client.post("/api/v1/tryon/garments/resolve", json={"category_hint": "tops"})
    assert res.status_code == 403
    assert res.json()["detail"]["error_code"] == "FEATURE_DISABLED"


def test_tryon_garment_resolve_api():
    client = TestClient(app)

    # 1. Create a synthetic test garment image
    img = Image.new("RGB", (600, 600), (255, 120, 40))
    bio = io.BytesIO()
    img.save(bio, format="JPEG")
    b64_str = f"data:image/jpeg;base64,{base64.b64encode(bio.getvalue()).decode('ascii')}"

    res = client.post(
        "/api/v1/tryon/garments/resolve",
        json={"image_b64": b64_str, "category_hint": "tops"},
        headers={"X-Session-Id": "sess_unit_test_123"},
    )
    assert res.status_code == 200
    data = res.json()
    assert data["garment_id"].startswith("g_")
    assert data["category"] == "tops"
    assert data["width"] > 0
    assert data["height"] > 0
    # Security: internal server filesystem path must NOT be leaked
    assert "image_path" not in data
    assert "C:\\" not in str(data) and "/data/tryon" not in str(data)


def test_tryon_person_multipart_upload_and_delete():
    client = TestClient(app)

    # 1. Invalid file format (text/plain)
    res_bad = client.post(
        "/api/v1/tryon/person",
        files={"file": ("test.txt", b"plain text payload", "text/plain")},
        headers={"X-Session-Id": "sess_person_test_1"},
    )
    assert res_bad.status_code in (400, 415)

    # 2. Valid JPEG upload
    img = Image.new("RGB", (600, 800), (180, 200, 220))
    bio = io.BytesIO()
    img.save(bio, format="JPEG")

    res_good = client.post(
        "/api/v1/tryon/person",
        files={"file": ("selfie.jpg", bio.getvalue(), "image/jpeg")},
        headers={"X-Session-Id": "sess_person_test_1"},
    )
    assert res_good.status_code == 200
    p_data = res_good.json()
    assert p_data["person_id"].startswith("p_")
    person_id = p_data["person_id"]

    # 3. Explicit delete
    res_del = client.delete(f"/api/v1/tryon/person/{person_id}")
    assert res_del.status_code == 200
    assert res_del.json()["status"] == "deleted"


def test_tryon_job_submission_polling_and_result_delivery():
    client = TestClient(app)

    # 1. Upload person
    p_img = Image.new("RGB", (600, 800), (180, 200, 220))
    p_bio = io.BytesIO()
    p_img.save(p_bio, format="JPEG")
    res_p = client.post(
        "/api/v1/tryon/person",
        files={"file": ("selfie.jpg", p_bio.getvalue(), "image/jpeg")},
        headers={"X-Session-Id": "sess_full_pipeline"},
    )
    person_id = res_p.json()["person_id"]

    # 2. Resolve garment
    g_img = Image.new("RGB", (600, 600), (30, 90, 200))
    g_bio = io.BytesIO()
    g_img.save(g_bio, format="JPEG")
    b64_str = f"data:image/jpeg;base64,{base64.b64encode(g_bio.getvalue()).decode('ascii')}"

    res_g = client.post(
        "/api/v1/tryon/garments/resolve",
        json={"image_b64": b64_str, "category_hint": "tops"},
        headers={"X-Session-Id": "sess_full_pipeline"},
    )
    garment_id = res_g.json()["garment_id"]

    # 3. Submit Try-On job
    res_job = client.post(
        "/api/v1/tryon/jobs",
        json={
            "person_id": person_id,
            "garment_id": garment_id,
            "category": "tops",
            "quality": "high",
        },
        headers={"X-Session-Id": "sess_full_pipeline"},
    )
    assert res_job.status_code == 200
    job_info = res_job.json()
    job_id = job_info["id"]
    assert job_info["status"] in ("queued", "preparing", "generating", "done")
    # Security: no provider API key in response
    assert "api_key" not in str(job_info)

    # 4. Poll job status
    res_poll = client.get(f"/api/v1/tryon/jobs/{job_id}")
    assert res_poll.status_code == 200
    assert res_poll.json()["id"] == job_id

    # 5. Result route 404 on unready or valid image on completion
    res_img = client.get(f"/api/v1/tryon/result/{job_id}.jpg")
    assert res_img.status_code in (200, 404)
    if res_img.status_code == 200:
        assert res_img.headers.get("Content-Type") == "image/jpeg"
        assert "max-age" in res_img.headers.get("Cache-Control", "")


def test_rate_limit_and_quota_error_codes(monkeypatch):
    client = TestClient(app)

    # Set rate limit to 2 per minute
    monkeypatch.setattr(settings, "tryon_rate_limit_per_minute", 2)

    # 2 requests succeed
    res1 = client.post("/api/v1/tryon/garments/resolve", json={"category_hint": "tops"})
    res2 = client.post("/api/v1/tryon/garments/resolve", json={"category_hint": "tops"})

    # 3rd request rejected with QUOTA_EXCEEDED (429)
    res3 = client.post("/api/v1/tryon/garments/resolve", json={"category_hint": "tops"})
    assert res3.status_code == 429
    assert res3.json()["detail"]["error_code"] == "QUOTA_EXCEEDED"
