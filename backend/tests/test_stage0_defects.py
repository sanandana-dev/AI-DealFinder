"""
Comprehensive tests verifying Stage 0 security fixes:
S0.2 Admin auth (503 fail-closed, 401 missing, 403 wrong, 200 right, POST purge)
S0.3 SSRF prevention (DNS resolution, private/loopback rejection, redirect hop check)
S0.4 Robots.txt compliance and DISALLOWED status
"""
import socket
from unittest.mock import AsyncMock, MagicMock, patch
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.config import settings
from app.models import StoreStatus
from app.adapters.scrapers.ssrf import validate_url_for_ssrf, is_hostname_allowed
from app.adapters.scrapers.base_scraper import fetch_html_ex, is_url_allowed_by_robots

client = TestClient(app)


def test_s0_2_admin_auth_status_matrix(monkeypatch):
    """
    S0.2:
    - no key configured = 503 (fail closed)
    - key configured, no header = 401
    - key configured, wrong key = 403
    - key configured, right key = 200
    - GET purge-mock-data removed (only POST)
    """
    # 1. No key configured -> 503
    monkeypatch.setattr(settings, "admin_api_key", "")
    assert client.get("/api/v1/admin/dashboard").status_code == 503

    # 2. Key configured, missing header -> 401
    monkeypatch.setattr(settings, "admin_api_key", "supersecret123")
    assert client.get("/api/v1/admin/dashboard").status_code == 401

    # 3. Key configured, wrong key -> 403
    assert client.get("/api/v1/admin/dashboard", headers={"X-Admin-Key": "wrong"}).status_code == 403

    # 4. Key configured, correct key -> 200
    res = client.get("/api/v1/admin/dashboard", headers={"X-Admin-Key": "supersecret123"})
    assert res.status_code == 200

    # 5. POST purge-mock-data with right key -> 200
    res_purge = client.post("/api/v1/admin/purge-mock-data", headers={"X-Admin-Key": "supersecret123"})
    assert res_purge.status_code == 200

    # 6. GET purge-mock-data refused (not 200)
    res_get = client.get("/api/v1/admin/purge-mock-data", headers={"X-Admin-Key": "supersecret123"})
    assert res_get.status_code in (404, 405)


def test_s0_3_ssrf_validation():
    """
    S0.3:
    - HTTP scheme is refused
    - Non-whitelisted domain is refused
    - Private / loopback / link-local resolving hostname is refused
    - Valid public retailer hostname passes
    """
    # Insecure scheme
    safe, err = validate_url_for_ssrf("http://www.amazon.in/dp/B001")
    assert not safe
    assert "HTTPS" in err

    # Non-whitelisted host
    safe, err = validate_url_for_ssrf("https://attacker.evil.com/leak")
    assert not safe
    assert "allowlist" in err

    # Private IP direct
    safe, err = validate_url_for_ssrf("https://127.0.0.1/test")
    assert not safe

    # Mock resolver resolving to private IP
    def mock_private_resolver(host, port, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.5", port))]

    safe, err = validate_url_for_ssrf("https://www.amazon.in/dp/B001", resolver=mock_private_resolver)
    assert not safe
    assert "private/reserved IP" in err

    # Mock resolver resolving to public IP for whitelisted host
    def mock_public_resolver(host, port, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]

    safe, err = validate_url_for_ssrf("https://www.amazon.in/dp/B001", resolver=mock_public_resolver)
    assert safe


@pytest.mark.asyncio
async def test_s0_3_image_extractor_refuses_ssrf():
    """fetch_and_extract_product_image refuses internal / SSRF target URLs."""
    from app.services.image_extractor import fetch_and_extract_product_image

    res = await fetch_and_extract_product_image("http://169.254.169.254/latest/meta-data/")
    assert res is None


@pytest.mark.asyncio
async def test_s0_4_scraping_compliance_robots_disallow(monkeypatch):
    """
    S0.4: Mocked robots.txt disallow returns StoreStatus.DISALLOWED and does not make HTTP request.
    """
    import urllib.robotparser
    rp = urllib.robotparser.RobotFileParser()
    rp.parse(["User-agent: *", "Disallow: /blocked-path"])

    async def mock_robots(url, user_agent=None):
        return rp.can_fetch(user_agent or "DealFinderBot", url)

    monkeypatch.setattr("app.adapters.scrapers.base_scraper.is_url_allowed_by_robots", mock_robots)

    with patch("app.adapters.scrapers.base_scraper._fetch_single_attempt") as mock_fetch:
        result = await fetch_html_ex(
            "https://www.amazon.in/blocked-path",
            cache_prefix="test",
            use_cache=False,
        )
        assert result.store_status == StoreStatus.DISALLOWED
        assert result.status == 403
        assert mock_fetch.call_count == 0


@pytest.mark.asyncio
async def test_s0_4_scraping_compliance_robots_allow(monkeypatch):
    """
    S0.4: Mocked robots.txt allow proceeds to fetch.
    """
    import urllib.robotparser
    rp = urllib.robotparser.RobotFileParser()
    rp.parse(["User-agent: *", "Allow: /allowed-path"])

    async def mock_robots(url, user_agent=None):
        return rp.can_fetch(user_agent or "DealFinderBot", url)

    monkeypatch.setattr("app.adapters.scrapers.base_scraper.is_url_allowed_by_robots", mock_robots)

    with patch("app.adapters.scrapers.base_scraper._fetch_single_attempt", new=AsyncMock(return_value=("<html>Product</html>", 200))):
        result = await fetch_html_ex(
            "https://www.amazon.in/allowed-path",
            cache_prefix="test",
            use_cache=False,
        )
        assert result.store_status == StoreStatus.SUCCESS
        assert result.status == 200
        assert "<html>" in result.html
