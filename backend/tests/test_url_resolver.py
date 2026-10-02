"""
Unit tests for URL Resolver:
- Canonicalization and native ID extraction (Amazon, Flipkart, Croma)
- SSRF security protections (localhost, private IPs, userinfo, non-standard ports)
- Recognized but unsupported store rejection (Myntra, Ajio, Meesho)
"""

import pytest
from app.services.url_resolver import (
    resolve_url,
    validate_ssrf_safety,
    ResolvedUrlResult,
    SUPPORTED_HOSTS,
    UNSUPPORTED_HOSTS,
)


@pytest.mark.asyncio
async def test_valid_amazon_url_canonicalization():
    url = "https://www.amazon.in/Apple-iPhone-15-128-GB/dp/B0CHX1W1XY?th=1&psc=1&ref_=nav_signin"
    res = await resolve_url(url)
    assert res.is_valid is True
    assert res.store_id == "amazon_in"
    assert res.native_product_id == "B0CHX1W1XY"
    assert res.canonical_url == "https://www.amazon.in/dp/B0CHX1W1XY"
    assert "Apple iPhone 15" in (res.slug_title or "")


@pytest.mark.asyncio
async def test_valid_amazon_gp_url_canonicalization():
    url = "https://amazon.in/gp/product/B08L5WHFT9/"
    res = await resolve_url(url)
    assert res.is_valid is True
    assert res.store_id == "amazon_in"
    assert res.native_product_id == "B08L5WHFT9"
    assert res.canonical_url == "https://www.amazon.in/dp/B08L5WHFT9"


@pytest.mark.asyncio
async def test_valid_flipkart_url_canonicalization():
    url = "https://www.flipkart.com/apple-iphone-15-black-128-gb/p/itm6ac6485515ae4?pid=MOBGTAGPTB3VS24W&lid=LSTMOBGTAGPTB3VS24WVUQ0OG"
    res = await resolve_url(url)
    assert res.is_valid is True
    assert res.store_id == "flipkart"
    assert res.native_product_id == "MOBGTAGPTB3VS24W"
    assert "pid=MOBGTAGPTB3VS24W" in (res.canonical_url or "")


@pytest.mark.asyncio
async def test_valid_croma_url_canonicalization():
    url = "https://www.croma.com/apple-iphone-15-128gb-black-/p/300781?utm_source=google"
    res = await resolve_url(url)
    assert res.is_valid is True
    assert res.store_id == "croma"
    assert res.native_product_id == "300781"
    assert "300781" in (res.canonical_url or "")


@pytest.mark.asyncio
async def test_recognized_unsupported_stores():
    urls = [
        ("https://www.myntra.com/tshirts/roadster/123456/buy", "myntra"),
        ("https://www.ajio.com/nike-revolution-6-running-shoes/p/469032128_black", "ajio"),
        ("https://www.meesho.com/s/p/628x3b", "meesho"),
    ]
    for url, domain in urls:
        res = await resolve_url(url)
        assert res.is_valid is False
        assert res.error_code == "store_not_supported_yet"
        assert domain in (res.error_message or "").lower()


@pytest.mark.asyncio
async def test_unknown_store_rejected():
    res = await resolve_url("https://www.ebay.com/itm/123456789")
    assert res.is_valid is False
    assert res.error_code == "unsupported_store"


@pytest.mark.asyncio
async def test_invalid_urls():
    for bad in ["not-a-url", "ftp://amazon.in/dp/1234", "http://", "https://"]:
        res = await resolve_url(bad)
        assert res.is_valid is False
        assert res.error_code == "invalid_url"


@pytest.mark.asyncio
async def test_ssrf_protection_localhost():
    bad_urls = [
        "https://localhost/dp/B0CHX1W1XY",
        "https://127.0.0.1/dp/B0CHX1W1XY",
        "http://localhost:8000/api",
        "https://0.0.0.0/dp/test",
    ]
    for url in bad_urls:
        res = await resolve_url(url)
        assert res.is_valid is False
        assert res.error_code == "invalid_url"


@pytest.mark.asyncio
async def test_ssrf_protection_private_ips():
    bad_urls = [
        "https://10.0.0.1/dp/B0CHX1W1XY",
        "https://192.168.1.1/dp/B0CHX1W1XY",
        "https://172.16.0.1/dp/B0CHX1W1XY",
        "https://169.254.169.254/latest/meta-data/",
    ]
    for url in bad_urls:
        res = await resolve_url(url)
        assert res.is_valid is False
        assert res.error_code == "invalid_url"


@pytest.mark.asyncio
async def test_ssrf_protection_userinfo_and_ports():
    bad_urls = [
        "https://admin:password@amazon.in/dp/B0CHX1W1XY",
        "https://user@flipkart.com/p/item?pid=123",
        "https://www.amazon.in:8443/dp/B0CHX1W1XY",
    ]
    for url in bad_urls:
        res = await resolve_url(url)
        assert res.is_valid is False
        assert res.error_code == "invalid_url"
