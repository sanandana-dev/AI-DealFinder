"""
Affiliate link generator service.

Strict constraint: Only generate affiliate URLs via each store's documented,
sanctioned mechanism and when configured with genuine credentials. Never invent
or guess URL query parameters.

If no affiliate program is configured or implemented for a store, gracefully
return (None, False) so the caller uses the plain, unmodified product URL.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Dict, Optional, Tuple
from urllib.parse import urlparse, parse_qs, urlencode, urlunparse

from ..config import settings


class AffiliateLinkGenerator(ABC):
    store_id: str

    @abstractmethod
    def generate(self, product_url: str) -> Optional[str]:
        """Generate an affiliate tracking link, or None if not configured/available."""
        ...


class AmazonAssociatesAffiliate(AffiliateLinkGenerator):
    store_id = "amazon_in"

    def generate(self, product_url: str) -> Optional[str]:
        tag = (settings.amazon_associate_tag or "").strip()
        if not tag:
            return None

        # Amazon's documented mechanism: append tag=<associate-id> to query string.
        # Cleanly parse URL and add/replace tag query parameter.
        parsed = urlparse(product_url)
        query_params = parse_qs(parsed.query, keep_blank_values=True)
        query_params["tag"] = [tag]
        
        # Flatten query parameters (preserving multiple values if any, but tag is single)
        flat_query = []
        for k, v_list in query_params.items():
            for v in v_list:
                flat_query.append((k, v))
                
        new_query = urlencode(flat_query)
        return urlunparse((
            parsed.scheme,
            parsed.netloc,
            parsed.path,
            parsed.params,
            new_query,
            parsed.fragment,
        ))


class FlipkartAffiliateAffiliate(AffiliateLinkGenerator):
    store_id = "flipkart"

    def generate(self, product_url: str) -> Optional[str]:
        affiliate_id = (settings.flipkart_affiliate_id or "").strip()
        if not affiliate_id:
            return None
        # Flipkart's official affiliate program uses dedicated redirect APIs
        # and signed tracking links rather than a simple static query param.
        # Until an active partner integration format is verified and documented,
        # we return None to avoid fabricating non-working affiliate links.
        return None


_REGISTRY: Dict[str, AffiliateLinkGenerator] = {
    "amazon_in": AmazonAssociatesAffiliate(),
    "flipkart": FlipkartAffiliateAffiliate(),
}


def get_affiliate_url(store_id: str, product_url: str) -> Tuple[Optional[str], bool]:
    """Returns (affiliate_url_or_None, has_affiliate_link).

    - If a valid generator exists and returns a URL: (url, True)
    - If no affiliate generator exists or tag is unconfigured: (None, False)
    """
    if not product_url:
        return None, False

    generator = _REGISTRY.get(store_id)
    if not generator:
        return None, False

    try:
        affiliate_url = generator.generate(product_url)
        if affiliate_url:
            return affiliate_url, True
    except Exception:
        # Never let an affiliate generation failure crash the deal pipeline
        return None, False

    return None, False
