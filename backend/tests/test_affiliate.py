import pytest

from app.config import settings
from app.services import affiliate


def test_amazon_tag_appended_to_clean_url(monkeypatch):
    monkeypatch.setattr(settings, "amazon_associate_tag", "dealfinder-21")
    url = "https://www.amazon.in/dp/B0BDK62PDX"
    aff_url, has_aff = affiliate.get_affiliate_url("amazon_in", url)
    assert has_aff is True
    assert aff_url is not None
    assert "tag=dealfinder-21" in aff_url
    assert aff_url.startswith("https://www.amazon.in/dp/B0BDK62PDX?tag=dealfinder-21")


def test_amazon_tag_appended_with_existing_query_params(monkeypatch):
    monkeypatch.setattr(settings, "amazon_associate_tag", "dealfinder-21")
    url = "https://www.amazon.in/dp/B0BDK62PDX?th=1&psc=1"
    aff_url, has_aff = affiliate.get_affiliate_url("amazon_in", url)
    assert has_aff is True
    assert aff_url is not None
    assert "tag=dealfinder-21" in aff_url
    assert "th=1" in aff_url
    assert "psc=1" in aff_url


def test_amazon_unconfigured_tag_returns_none(monkeypatch):
    monkeypatch.setattr(settings, "amazon_associate_tag", "")
    url = "https://www.amazon.in/dp/B0BDK62PDX"
    aff_url, has_aff = affiliate.get_affiliate_url("amazon_in", url)
    assert has_aff is False
    assert aff_url is None


def test_flipkart_returns_none_fallback(monkeypatch):
    monkeypatch.setattr(settings, "flipkart_affiliate_id", "my_flipkart_id")
    url = "https://www.flipkart.com/apple-iphone-16/p/itm12345"
    aff_url, has_aff = affiliate.get_affiliate_url("flipkart", url)
    # As specified in spec: stub returning (None, False) until official API partner format is documented
    assert has_aff is False
    assert aff_url is None


def test_unknown_store_returns_none():
    url = "https://www.croma.com/product/p/123"
    aff_url, has_aff = affiliate.get_affiliate_url("croma", url)
    assert has_aff is False
    assert aff_url is None


def test_empty_url_returns_none():
    aff_url, has_aff = affiliate.get_affiliate_url("amazon_in", "")
    assert has_aff is False
    assert aff_url is None
