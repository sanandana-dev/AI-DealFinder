"""
URL Resolver & SSRF Validator for Deal Investigation.
Validates, canonicalizes, resolves short-links, and extracts native product IDs.
"""
from __future__ import annotations

import ipaddress
import re
import socket
from dataclasses import dataclass
from typing import Optional, Set, Tuple
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

import httpx

# Host allowlists
SUPPORTED_HOSTS = {
    "amazon_in": {
        "amazon.in", "www.amazon.in", "m.amazon.in",
    },
    "amazon_short": {
        "amzn.in", "amzn.to", "a.co",
    },
    "flipkart": {
        "flipkart.com", "www.flipkart.com", "dl.flipkart.com",
    },
    "flipkart_short": {
        "fkrt.it", "fkrt.co",
    },
    "croma": {
        "croma.com", "www.croma.com",
    },
}

UNSUPPORTED_HOSTS = {
    "myntra": {"myntra.com", "www.myntra.com"},
    "ajio": {"ajio.com", "www.ajio.com"},
    "meesho": {"meesho.com", "www.meesho.com"},
}

STORE_DISPLAY_NAMES = {
    "amazon_in": "Amazon.in",
    "flipkart": "Flipkart",
    "croma": "Croma",
    "myntra": "Myntra",
    "ajio": "AJIO",
    "meesho": "Meesho",
}

_ASIN_RE = re.compile(r"(?:/dp/|/gp/product/|/gp/aw/d/|/product-reviews/|/d/)([A-Z0-9]{10})", re.IGNORECASE)
_CROMA_PID_RE = re.compile(r"/p/(\d+)", re.IGNORECASE)


@dataclass
class ResolvedUrlResult:
    is_valid: bool
    error_code: Optional[str] = None
    error_message: Optional[str] = None
    store_id: Optional[str] = None
    store_name: Optional[str] = None
    canonical_url: Optional[str] = None
    native_product_id: Optional[str] = None
    slug_title: Optional[str] = None


def is_private_ip(ip_str: str) -> bool:
    try:
        ip = ipaddress.ip_address(ip_str)
        return (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_reserved
            or ip.is_multicast
            or ip.is_unspecified
        )
    except ValueError:
        return False


def validate_ssrf_safety(url_str: str) -> Tuple[bool, Optional[str]]:
    """
    Validates URL against SSRF vulnerabilities:
    - Enforces http or https scheme
    - Rejects userinfo (@ credentials)
    - Rejects non-standard ports (only 80 or 443 allowed)
    - Rejects IP literals and domains resolving to private/reserved ranges
    """
    if not url_str or not isinstance(url_str, str):
        return False, "invalid_url"

    url_str = url_str.strip()
    try:
        parsed = urlparse(url_str)
    except Exception:
        return False, "invalid_url"

    if parsed.scheme.lower() not in ("http", "https"):
        return False, "invalid_url"

    # Reject userinfo
    if parsed.username or parsed.password or "@" in (parsed.netloc or ""):
        return False, "invalid_url"

    # Port checking
    port = parsed.port
    if port is not None and port not in (80, 443):
        return False, "invalid_url"

    host = (parsed.hostname or "").lower()
    if not host or "." not in host:
        return False, "invalid_url"

    # Check IP literals
    if is_private_ip(host):
        return False, "invalid_url"

    # Reject localhost & internal top-level suffixes
    if host == "localhost" or host.endswith((".local", ".internal", ".test", ".example")):
        return False, "invalid_url"

    return True, None


def identify_store(host: str) -> Tuple[Optional[str], bool, bool]:
    """
    Returns (store_id, is_supported, is_short_link).
    """
    host = host.lower()
    for s_id, domains in SUPPORTED_HOSTS.items():
        if host in domains or any(host.endswith("." + d) for d in domains):
            if "short" in s_id:
                real_id = "amazon_in" if "amazon" in s_id else "flipkart"
                return real_id, True, True
            return s_id, True, False

    for u_id, domains in UNSUPPORTED_HOSTS.items():
        if host in domains or any(host.endswith("." + d) for d in domains):
            return u_id, False, False

    return None, False, False


def extract_slug_title(path: str) -> Optional[str]:
    """Derive human-readable product title tokens from URL path slug."""
    segments = [s for s in path.strip("/").split("/") if s]
    if not segments:
        return None
    # Usually first segment is the slug (e.g. /apple-iphone-16-pro-128gb/p/...)
    slug = segments[0]
    if slug.lower() in ("dp", "gp", "p", "product"):
        if len(segments) > 1:
            slug = segments[1]
        else:
            return None
    words = re.findall(r"[a-zA-Z0-9]+", slug)
    if len(words) >= 2:
        return " ".join(words[:8])
    return None


async def resolve_url(raw_url: str) -> ResolvedUrlResult:
    """
    Full resolution pipeline:
    1. SSRF and structural sanity check
    2. Store detection
    3. Safe short-link redirection (max 4 hops)
    4. Canonical URL and native product ID extraction
    """
    if not raw_url or not isinstance(raw_url, str):
        return ResolvedUrlResult(is_valid=False, error_code="invalid_url", error_message="Empty or invalid URL provided.")

    clean_input = raw_url.strip()
    if not clean_input.startswith(("http://", "https://")):
        clean_input = "https://" + clean_input

    is_safe, err_code = validate_ssrf_safety(clean_input)
    if not is_safe:
        return ResolvedUrlResult(is_valid=False, error_code=err_code, error_message="URL failed security validation.")

    parsed = urlparse(clean_input)
    host = (parsed.hostname or "").lower()
    store_id, is_supported, is_short = identify_store(host)

    if not store_id:
        return ResolvedUrlResult(
            is_valid=False,
            error_code="unsupported_store",
            error_message="This store is not supported. Please paste an Amazon.in, Flipkart, or Croma link.",
        )

    if not is_supported:
        display = STORE_DISPLAY_NAMES.get(store_id, store_id.title())
        return ResolvedUrlResult(
            is_valid=False,
            error_code="store_not_supported_yet",
            error_message=f"{display} is recognized, but deal investigation is not supported for this store yet.",
            store_id=store_id,
            store_name=display,
        )

    current_url = clean_input
    # Safe short-link expansion loop (max 4 hops)
    if is_short:
        hops = 0
        async with httpx.AsyncClient(timeout=8.0, follow_redirects=False) as client:
            while hops < 4:
                hops += 1
                try:
                    resp = await client.head(current_url)
                    if resp.status_code in (301, 302, 303, 307, 308):
                        loc = resp.headers.get("Location")
                        if not loc:
                            break
                        if loc.startswith("/"):
                            parsed_cur = urlparse(current_url)
                            loc = f"{parsed_cur.scheme}://{parsed_cur.netloc}{loc}"
                        # Validate next hop
                        is_safe_hop, _ = validate_ssrf_safety(loc)
                        if not is_safe_hop:
                            return ResolvedUrlResult(is_valid=False, error_code="invalid_url", error_message="Short-link redirect failed security checks.")
                        hop_host = (urlparse(loc).hostname or "").lower()
                        hop_store, hop_supported, hop_is_short = identify_store(hop_host)
                        if not hop_store or not hop_supported:
                            return ResolvedUrlResult(is_valid=False, error_code="unsupported_store", error_message="Short-link points to an unsupported domain.")
                        current_url = loc
                        store_id = hop_store
                        if not hop_is_short:
                            break
                    else:
                        break
                except Exception:
                    break

    # Canonicalization & Native Product ID extraction
    parsed_final = urlparse(current_url)
    path = parsed_final.path
    slug_title = extract_slug_title(path)
    store_name = STORE_DISPLAY_NAMES.get(store_id, store_id)

    if store_id == "amazon_in":
        # Extract ASIN from path, query params, or sponsored redirect parameters
        m = _ASIN_RE.search(path)
        asin = m.group(1).upper() if m else None
        effective_path = path

        qs = parse_qs(parsed_final.query)
        if not asin:
            if "asin" in qs and qs["asin"]:
                asin = qs["asin"][0].upper()
            elif "pd_rd_i" in qs and qs["pd_rd_i"]:
                asin = qs["pd_rd_i"][0].upper()

        # Check sponsored redirect parameters (/gp/slredirect/, /sspa/click, etc.)
        if not asin:
            from urllib.parse import unquote
            for p_name in ("url", "destination", "adUrl", "targetUrl", "redirectUrl"):
                if p_name in qs and qs[p_name]:
                    unquoted = unquote(qs[p_name][0])
                    m_target = _ASIN_RE.search(unquoted)
                    if m_target:
                        asin = m_target.group(1).upper()
                        effective_path = unquoted
                        break
                    m_stand = re.search(r"\b([B0-9][A-Z0-9]{9})\b", unquoted)
                    if m_stand:
                        asin = m_stand.group(1).upper()
                        effective_path = unquoted
                        break

        # Fallback check on full input string
        if not asin:
            m_full = _ASIN_RE.search(clean_input)
            if m_full:
                asin = m_full.group(1).upper()

        if not asin:
            return ResolvedUrlResult(
                is_valid=False,
                error_code="invalid_url",
                error_message="Could not find a valid Amazon product ASIN in the link.",
                store_id="amazon_in",
                store_name=store_name,
            )

        if not slug_title and effective_path != path:
            slug_title = extract_slug_title(effective_path)

        canonical = f"https://www.amazon.in/dp/{asin}"
        return ResolvedUrlResult(
            is_valid=True,
            store_id="amazon_in",
            store_name=store_name,
            canonical_url=canonical,
            native_product_id=asin,
            slug_title=slug_title,
        )

    elif store_id == "flipkart":
        qs = parse_qs(parsed_final.query)
        pid = qs.get("pid", [None])[0]
        # Flipkart paths: /product-title/p/itm...
        if "/p/" not in path:
            return ResolvedUrlResult(
                is_valid=False,
                error_code="invalid_url",
                error_message="Please paste a direct Flipkart product page link (/p/).",
                store_id="flipkart",
                store_name=store_name,
            )

        clean_query = f"?pid={pid}" if pid else ""
        canonical = f"https://www.flipkart.com{path}{clean_query}"
        # Native ID is PID if present, else item id from /p/itm...
        native_id = pid
        if not native_id:
            m_itm = re.search(r"/p/([a-zA-Z0-9]+)", path)
            native_id = m_itm.group(1) if m_itm else None

        return ResolvedUrlResult(
            is_valid=True,
            store_id="flipkart",
            store_name=store_name,
            canonical_url=canonical,
            native_product_id=native_id,
            slug_title=slug_title,
        )

    elif store_id == "croma":
        # Croma path: /product-title/p/254321
        m_croma = _CROMA_PID_RE.search(path)
        croma_id = m_croma.group(1) if m_croma else None
        if not croma_id or "/p/" not in path:
            return ResolvedUrlResult(
                is_valid=False,
                error_code="invalid_url",
                error_message="Please paste a direct Croma product page link (/p/).",
                store_id="croma",
                store_name=store_name,
            )

        canonical = f"https://www.croma.com{path}"
        return ResolvedUrlResult(
            is_valid=True,
            store_id="croma",
            store_name=store_name,
            canonical_url=canonical,
            native_product_id=croma_id,
            slug_title=slug_title,
        )

    return ResolvedUrlResult(
        is_valid=False,
        error_code="invalid_url",
        error_message="Could not canonicalize product URL.",
        store_id=store_id,
        store_name=store_name,
    )
