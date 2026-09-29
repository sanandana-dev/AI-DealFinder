import base64
import io
import uuid
import pytest
from PIL import Image
from fastapi.testclient import TestClient

from app.main import app
from app.config import settings
from app.services.tryon.garment import GarmentProcessor
from app.services.tryon.validator import ImageValidator, ImageValidationError
from app.services.tryon.storage import storage_manager
from app.services.tryon.models import TryOnCategory


def create_test_base64_image(width=300, height=400, color=(200, 100, 100), fmt="JPEG"):
    """Helper to generate a valid base64 test image meeting minimum dimension requirements (>=256px)."""
    img = Image.new("RGB", (width, height), color=color)
    buf = io.BytesIO()
    img.save(buf, format=fmt)
    encoded = base64.b64encode(buf.getvalue()).decode("utf-8")
    return f"data:image/{fmt.lower()};base64,{encoded}"


from app import db as db_module

@pytest.fixture
def client():
    db_module.init_db()
    return TestClient(app)


def test_tryon_health_endpoint(client):
    """Verify /api/v1/tryon/health responds with 200 and complete telemetry."""
    res = client.get("/api/v1/tryon/health")
    assert res.status_code == 200
    data = res.json()
    assert "status" in data
    assert "cuda_available" in data
    assert "recommended_mode" in data
    assert "retention_policy_minutes" in data
    assert data["retention_policy_minutes"] == 15
    assert isinstance(data["active_jobs"], int)


def test_category_inference_heuristics():
    """Verify Fashion title to category mapping (tops, bottoms, one-pieces)."""
    assert GarmentProcessor.infer_category("Men Black Oversized Cotton T-Shirt") == TryOnCategory.TOPS
    assert GarmentProcessor.infer_category("Formal Slim Fit Linen Shirt") == TryOnCategory.TOPS
    assert GarmentProcessor.infer_category("Heavyweight Winter Fleece Hoodie") == TryOnCategory.TOPS
    assert GarmentProcessor.infer_category("Unisex Denim Bomber Jacket") == TryOnCategory.TOPS

    assert GarmentProcessor.infer_category("Men Slim Fit Dark Wash Jeans") == TryOnCategory.BOTTOMS
    assert GarmentProcessor.infer_category("Women High-Rise Tapered Trousers") == TryOnCategory.BOTTOMS
    assert GarmentProcessor.infer_category("Cotton Chino Shorts") == TryOnCategory.BOTTOMS
    assert GarmentProcessor.infer_category("Fleece Jogger Trackpants") == TryOnCategory.BOTTOMS

    assert GarmentProcessor.infer_category("Women Floral Printed Midi Dress") == TryOnCategory.ONE_PIECES
    assert GarmentProcessor.infer_category("Anarkali Kurta Set with Dupatta") == TryOnCategory.ONE_PIECES
    assert GarmentProcessor.infer_category("Casual Sleeveless Jumpsuit") == TryOnCategory.ONE_PIECES
    assert GarmentProcessor.infer_category("Banarasi Silk Evening Saree") == TryOnCategory.ONE_PIECES


def test_image_validator_base64_payloads():
    """Verify ImageValidator accepts compliant images and rejects corrupted/oversized/tiny data."""
    valid_data_url = create_test_base64_image(300, 400)
    raw_bytes, image = ImageValidator.decode_and_sanitize_person_image(valid_data_url)
    assert image.size == (300, 400)
    assert len(raw_bytes) > 0

    # Reject non-base64 malformed string
    with pytest.raises(ImageValidationError):
        ImageValidator.decode_and_sanitize_person_image("not_a_valid_image_payload")

    # Reject non-image text
    fake_b64 = "data:image/jpeg;base64," + base64.b64encode(b"Hello World not an image").decode("utf-8")
    with pytest.raises(ImageValidationError):
        ImageValidator.decode_and_sanitize_person_image(fake_b64)

    # Reject undersized images (< 256px)
    tiny_b64 = create_test_base64_image(100, 100)
    with pytest.raises(ImageValidationError, match="too small"):
        ImageValidator.decode_and_sanitize_person_image(tiny_b64)


def test_image_validator_ssrf_protection():
    """Verify ImageValidator strictly blocks internal/malicious URLs and allows safe retailer domains."""
    # Internal addresses must be rejected
    with pytest.raises(ImageValidationError):
        ImageValidator.validate_garment_url("http://127.0.0.1/admin.jpg")
    with pytest.raises(ImageValidationError):
        ImageValidator.validate_garment_url("http://localhost:8080/secret.png")
    with pytest.raises(ImageValidationError):
        ImageValidator.validate_garment_url("http://169.254.169.254/latest/meta-data/")
    with pytest.raises(ImageValidationError):
        ImageValidator.validate_garment_url("ftp://assets.myntassets.com/image.jpg")

    # Approved retailer domains must be permitted
    assert "assets.myntassets.com" in ImageValidator.validate_garment_url("https://assets.myntassets.com/h_1440,q_90/v1/image.jpg")
    assert "assets.ajio.com" in ImageValidator.validate_garment_url("https://assets.ajio.com/medias/sys_master/root/image.jpg")
    assert "images-na.ssl-images-amazon.com" in ImageValidator.validate_garment_url("https://images-na.ssl-images-amazon.com/images/I/image.jpg")
    assert "rukminim2.flixcart.com" in ImageValidator.validate_garment_url("https://rukminim2.flixcart.com/image/832/832/image.jpeg")
    assert "images.meesho.com" in ImageValidator.validate_garment_url("https://images.meesho.com/images/products/image.jpg")


def test_storage_manager_lifecycle():
    """Verify StorageManager saves sanitised images, manages retention, and cleans up."""
    dest = storage_manager.save_bytes("test_lifecycle.jpg", b"fake_sanitized_image_bytes")
    assert dest.exists()
    assert dest.stat().st_size > 0

    assert storage_manager.get_path("test_lifecycle.jpg") is not None
    assert storage_manager.remove_file("test_lifecycle.jpg") is True
    assert storage_manager.get_path("test_lifecycle.jpg") is None


def test_tryon_job_submission_and_lifecycle(client):
    """Verify job creation, queue processing, and status inquiry."""
    # Enable mock mode for testing without GPU
    settings.tryon_enable_mock_inference = True

    b64_person = create_test_base64_image(300, 400, color=(180, 140, 120))
    payload = {
        "person_image": b64_person,
        "garment_image_url": "https://assets.myntassets.com/image.jpg",
        "category": "tops",
        "product_id": "test_vkey_123"
    }

    res = client.post("/api/v1/tryon/jobs", json=payload)
    assert res.status_code in [200, 202]
    data = res.json()
    assert "job_id" in data
    job_id = data["job_id"]
    assert data["status"] in ["queued", "preprocessing", "generating", "completed"]

    # Inquire job status
    status_res = client.get(f"/api/v1/tryon/jobs/{job_id}")
    assert status_res.status_code == 200
    job_data = status_res.json()
    assert job_data["job_id"] == job_id
    assert job_data["category"] == "tops"

    # Query nonexistent job
    bad_res = client.get("/api/v1/tryon/jobs/nonexistent-id-0000")
    assert bad_res.status_code == 404


def test_tryon_hardware_guard(client, monkeypatch):
    """Verify when local_gpu is required but unavailable and mock is disabled, request fails with actionable error."""
    settings.tryon_enable_mock_inference = False
    monkeypatch.setattr(settings, "tryon_mode", "local_gpu")

    # In our test environment, CUDA is not available
    b64_person = create_test_base64_image(300, 400)
    payload = {
        "person_image": b64_person,
        "garment_image_url": "https://assets.myntassets.com/image.jpg",
        "category": "tops",
        "product_id": "guard_test"
    }

    res = client.post("/api/v1/tryon/jobs", json=payload)
    assert res.status_code == 503
    assert "Hardware constraint" in res.json()["detail"]

    # Re-enable mock mode
    settings.tryon_enable_mock_inference = True


def test_tryon_ultra_access_verification(client):
    """Verify Ultra access enforcement: unauthenticated (401), Free/Pro user (403), Ultra user (200), and dev mode bypass."""
    original_dev_mode = settings.virtual_tryon_dev_mode
    try:
        # Dev mode bypass test
        settings.virtual_tryon_dev_mode = True
        dev_res = client.get("/api/v1/tryon/verify-access")
        assert dev_res.status_code == 200
        assert dev_res.json()["has_access"] is True
        assert dev_res.json()["dev_mode"] is True

        # Production mode strict enforcement tests
        settings.virtual_tryon_dev_mode = False

        # 1. Unauthenticated -> 401
        unauth_res = client.get("/api/v1/tryon/verify-access")
        assert unauth_res.status_code == 401
        assert "Authentication required" in unauth_res.json()["detail"]

        # 2. Free user signup -> 403 Forbidden
        test_email = f"freetier_{uuid.uuid4().hex[:6]}@dealfinder.test"
        signup_res = client.post("/api/v1/auth/signup", json={"email": test_email, "password": "password123"})
        assert signup_res.status_code == 200
        token = signup_res.json()["token"]
        headers = {"Authorization": f"Bearer {token}"}

        forbidden_res = client.get("/api/v1/tryon/verify-access", headers=headers)
        assert forbidden_res.status_code == 403
        assert "DealFinder ULTRA members" in forbidden_res.json()["detail"]

        # 3. Upgrade to Ultra -> 200 OK
        upg_res = client.post("/api/v1/auth/upgrade", json={"tier": "ultra"}, headers=headers)
        assert upg_res.status_code == 200
        assert upg_res.json()["tier"] == "ultra"

        ultra_res = client.get("/api/v1/tryon/verify-access", headers=headers)
        assert ultra_res.status_code == 200
        assert ultra_res.json()["has_access"] is True
        assert ultra_res.json()["tier"] == "ultra"
    finally:
        settings.virtual_tryon_dev_mode = original_dev_mode


def test_transparent_garment_extraction():
    """Verify GarmentProcessor extracts transparent RGBA PNG removing solid studio backdrop."""
    test_img = Image.new("RGB", (100, 140), (250, 250, 250)) # white e-commerce studio background
    # Add colored shirt in the center
    for x in range(25, 75):
        for y in range(20, 110):
            test_img.putpixel((x, y), (20, 80, 200)) # blue garment

    transparent = GarmentProcessor.extract_transparent_garment(test_img)
    assert transparent.mode == "RGBA"
    # Corner should be 100% transparent (alpha == 0)
    assert transparent.getpixel((0, 0))[3] == 0
    assert transparent.getpixel((99, 0))[3] == 0
    assert transparent.getpixel((0, 139))[3] == 0
    # Shirt center should be fully visible (alpha >= 240)
    assert transparent.getpixel((50, 60))[3] >= 240

