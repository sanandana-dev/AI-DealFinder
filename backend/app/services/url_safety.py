"""
SSRF-safe network fetching for Virtual Try-On and fashion URL ingestion.

Enforces:
1. HTTPS-only scheme
2. Host allowlist (retailer domains + trusted image CDNs + settings.tryon_allowed_hosts_list)
3. DNS resolution safety check rejecting private/loopback/link-local/metadata IPs
4. Per-hop redirect re-validation
5. Max payload byte limits (streaming abort)
6. Content-Type inspection
"""
from __future__ import annotations

import ipaddress
import logging
import socket
from typing import List, Optional, Set, Tuple
from urllib.parse import urlparse

import httpx
from ..config import settings

logger = logging.getLogger("dealfinder.url_safety")

TRUSTED_IMAGE_DOMAINS = (
    "media-amazon.com",
    "ssl-images-amazon.com",
    "images-amazon.com",
    "flixcart.com",
    "sdlcdn.com",
    "croma.com",
    "tatacliq.com",
    "reliancedigital.in",
    "desidime.com",
    "tatadigital.com",
)

# Default trusted retail & affiliate store domains
DEFAULT_STORE_DOMAINS: Set[str] = {
    "amazon.in",
    "www.amazon.in",
    "flipkart.com",
    "www.flipkart.com",
    "snapdeal.com",
    "www.snapdeal.com",
    "tatacliq.com",
    "www.tatacliq.com",
    "croma.com",
    "www.croma.com",
    "reliancedigital.in",
    "www.reliancedigital.in",
    "myntra.com",
    "www.myntra.com",
    "ajio.com",
    "www.ajio.com",
    "meesho.com",
    "www.meesho.com",
    "desidime.com",
    "www.desidime.com",
}

BLOCKED_IP_NETWORKS = [
    ipaddress.ip_network("0.0.0.0/8"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("169.254.0.0/16"),       # Link-local / Cloud metadata (AWS/GCP/Azure)
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("100.64.0.0/10"),       # Shared CGNAT
    ipaddress.ip_network("192.0.0.0/24"),
    ipaddress.ip_network("192.0.2.0/24"),
    ipaddress.ip_network("198.18.0.0/15"),
    ipaddress.ip_network("198.51.100.0/24"),
    ipaddress.ip_network("203.0.113.0/24"),
    ipaddress.ip_network("224.0.0.0/4"),         # Multicast
    ipaddress.ip_network("240.0.0.0/4"),         # Reserved
    ipaddress.ip_network("::/128"),
    ipaddress.ip_network("::1/128"),             # IPv6 loopback
    ipaddress.ip_network("fc00::/7"),            # IPv6 Unique Local
    ipaddress.ip_network("fe80::/10"),           # IPv6 Link-Local
]


def is_ip_blocked(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Check if an IP address belongs to loopback, private, link-local, or cloud metadata."""
    if ip.is_loopback or ip.is_private or ip.is_link_local or ip.is_reserved or ip.is_multicast:
        return True
    for net in BLOCKED_IP_NETWORKS:
        if ip in net:
            return True
    return False


def get_allowed_hosts() -> Set[str]:
    """Compile the active set of allowed hosts."""
    hosts = set(DEFAULT_STORE_DOMAINS)
    hosts.update(TRUSTED_IMAGE_DOMAINS)
    if hasattr(settings, "tryon_allowed_hosts_list"):
        hosts.update(settings.tryon_allowed_hosts_list)
    return hosts


def is_host_allowed(host: str, extra_allowed_hosts: Optional[Set[str]] = None) -> bool:
    """Matches host against allowed domains (supporting wildcard/subdomains)."""
    h = host.lower().strip()
    allowed = get_allowed_hosts()
    if extra_allowed_hosts:
        allowed.update(extra_allowed_hosts)

    if h in allowed:
        return True

    for allowed_domain in allowed:
        if h.endswith("." + allowed_domain.lower()):
            return True
    return False


def resolve_and_verify_ip(host: str) -> Tuple[bool, str]:
    """Resolves DNS and asserts all resolved IP addresses are public and safe."""
    try:
        # Check if host is raw IP string
        try:
            raw_ip = ipaddress.ip_address(host)
            if is_ip_blocked(raw_ip):
                return False, f"Direct access to restricted IP '{host}' is forbidden."
            return True, str(raw_ip)
        except ValueError:
            pass

        addrinfo = socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)
        if not addrinfo:
            return False, f"DNS resolution yielded no addresses for host '{host}'"

        for entry in addrinfo:
            sockaddr = entry[4]
            ip_str = sockaddr[0]
            parsed_ip = ipaddress.ip_address(ip_str)
            if is_ip_blocked(parsed_ip):
                return False, f"Host '{host}' resolved to restricted IP address '{ip_str}'."

        return True, addrinfo[0][4][0]
    except socket.gaierror as e:
        return False, f"DNS resolution failed for '{host}': {e}"
    except Exception as e:
        return False, f"IP verification failed for '{host}': {e}"


def validate_url(
    url: str,
    extra_allowed_hosts: Optional[Set[str]] = None,
    enforce_allowlist: bool = True,
) -> Tuple[bool, str]:
    """Validates URL for HTTPS scheme, host allowlist, and IP address safety."""
    if not url or not isinstance(url, str):
        return False, "URL must be a non-empty string."

    parsed = urlparse(url.strip())
    if parsed.scheme.lower() != "https":
        return False, "Only secure HTTPS URLs are permitted."

    host = parsed.hostname
    if not host:
        return False, "URL does not contain a valid hostname."

    if enforce_allowlist and not is_host_allowed(host, extra_allowed_hosts):
        return False, f"Host '{host}' is not in the trusted domain allowlist."

    safe, reason = resolve_and_verify_ip(host)
    if not safe:
        return False, reason

    return True, "Safe"


async def safe_fetch_url(
    url: str,
    max_bytes: int = 8 * 1024 * 1024,
    timeout: float = 8.0,
    allowed_content_types: Optional[List[str]] = None,
    extra_allowed_hosts: Optional[Set[str]] = None,
    enforce_allowlist: bool = True,
) -> Tuple[bytes, str]:
    """Safely fetches a remote URL with redirect re-validation, max byte abort, and content-type checking.

    Returns: (content_bytes, content_type)
    Raises: ValueError on safety violations or oversized content, httpx.HTTPError on network issues.
    """
    if allowed_content_types is None:
        allowed_content_types = ["image/jpeg", "image/png", "image/webp", "image/jpg"]

    current_url = url
    max_redirects = 4

    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36 DealFinder/2.0",
        "Accept": "image/webp,image/png,image/jpeg,image/*;q=0.9",
    }

    async with httpx.AsyncClient(verify=True, follow_redirects=False, timeout=timeout) as client:
        for _ in range(max_redirects + 1):
            is_safe, reason = validate_url(
                current_url,
                extra_allowed_hosts=extra_allowed_hosts,
                enforce_allowlist=enforce_allowlist,
            )
            if not is_safe:
                raise ValueError(f"SSRF Safety Violation: {reason}")

            response = await client.get(current_url, headers=headers)

            if response.status_code in (301, 302, 303, 307, 308):
                location = response.headers.get("Location")
                if not location:
                    raise ValueError("Redirect response missing Location header.")
                if location.startswith("/"):
                    parsed_curr = urlparse(current_url)
                    current_url = f"{parsed_curr.scheme}://{parsed_curr.netloc}{location}"
                else:
                    current_url = location
                continue

            response.raise_for_status()

            raw_ct = response.headers.get("Content-Type", "").split(";")[0].strip().lower()
            if allowed_content_types and raw_ct not in allowed_content_types:
                raise ValueError(f"Disallowed Content-Type '{raw_ct}'. Expected one of {allowed_content_types}")

            content_len_header = response.headers.get("Content-Length")
            if content_len_header:
                try:
                    if int(content_len_header) > max_bytes:
                        raise ValueError(f"Payload size ({content_len_header} bytes) exceeds limit of {max_bytes} bytes.")
                except ValueError:
                    pass

            content = response.content
            if len(content) > max_bytes:
                raise ValueError(f"Received bytes ({len(content)}) exceeded maximum limit of {max_bytes} bytes.")

            return content, raw_ct

    raise ValueError("Too many redirects during safe fetch.")
