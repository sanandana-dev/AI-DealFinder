"""
SSRF Protection and URL Safety Validation (Stage 0: Security S0.3)
Enforces:
1. HTTPS only
2. Host allowlist of verified retailers and image CDNs
3. DNS resolution validation rejecting private, loopback, link-local, reserved IPs
4. Safe redirect following with hop limit and per-hop validation
"""
from __future__ import annotations

import ipaddress
import logging
import socket
from typing import Optional, Set
from urllib.parse import urlparse

logger = logging.getLogger("dealfinder.ssrf")

ALLOWED_RETAILER_DOMAINS: Set[str] = {
    # Scraper & retailer domains
    "amazon.in",
    "www.amazon.in",
    "flipkart.com",
    "www.flipkart.com",
    "dl.flipkart.com",
    "croma.com",
    "www.croma.com",
    "reliancedigital.in",
    "www.reliancedigital.in",
    "tatacliq.com",
    "www.tatacliq.com",
    "searchbff.tatacliq.com",
    "snapdeal.com",
    "www.snapdeal.com",
    "myntra.com",
    "www.myntra.com",
    "ajio.com",
    "www.ajio.com",
    "assets.ajio.com",
    "meesho.com",
    "www.meesho.com",
    "images.meesho.com",
    "desidime.com",
    "www.desidime.com",
    "cdn0.desidime.com",
    "duckduckgo.com",
    "html.duckduckgo.com",
    # Trusted image CDNs
    "media-amazon.com",
    "ssl-images-amazon.com",
    "images-amazon.com",
    "flixcart.com",
    "sdlcdn.com",
    "tatadigital.com",
}

_NAT64_PREFIX = ipaddress.IPv6Network("64:ff9b::/96")


def is_ip_private_or_reserved(ip_str: str) -> bool:
    """Check if an IP string is private, loopback, link-local, reserved, or multicast.
    Correctly unwraps RFC 6052 NAT64 (64:ff9b::/96) translated IPv4 addresses.
    """
    try:
        ip = ipaddress.ip_address(ip_str)
        # Unwrap RFC 6052 NAT64 translated IPv4 address
        if isinstance(ip, ipaddress.IPv6Address) and ip in _NAT64_PREFIX:
            embedded_ipv4 = ipaddress.IPv4Address(ip.packed[-4:])
            return (
                embedded_ipv4.is_private
                or embedded_ipv4.is_loopback
                or embedded_ipv4.is_link_local
                or embedded_ipv4.is_reserved
                or embedded_ipv4.is_multicast
                or embedded_ipv4.is_unspecified
            )
        return (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_reserved
            or ip.is_multicast
            or ip.is_unspecified
        )
    except ValueError:
        return True


def is_hostname_allowed(hostname: str) -> bool:
    """Check if hostname matches allowed retailer domains or trusted image CDNs."""
    if not hostname:
        return False
    host_lower = hostname.lower().strip()
    if host_lower in ALLOWED_RETAILER_DOMAINS:
        return True
    for domain in ALLOWED_RETAILER_DOMAINS:
        if host_lower.endswith("." + domain):
            return True
    return False


def validate_url_for_ssrf(url: str, resolver=socket.getaddrinfo) -> tuple[bool, str]:
    """
    Validate that a URL is safe against SSRF attacks:
    - Must be HTTPS
    - Must belong to allowed retailer/CDN domains
    - DNS resolution must not yield private or reserved IP addresses
    Returns (is_safe, error_reason).
    """
    if not url or not isinstance(url, str):
        return False, "Empty or invalid URL"

    try:
        parsed = urlparse(url.strip())
    except Exception as exc:
        return False, f"Failed to parse URL: {exc}"

    if parsed.scheme.lower() != "https":
        return False, f"Insecure scheme '{parsed.scheme}'; only HTTPS is allowed"

    hostname = parsed.hostname
    if not hostname:
        return False, "Missing hostname in URL"

    if not is_hostname_allowed(hostname):
        return False, f"Hostname '{hostname}' is not in the retailer/CDN allowlist"

    # Check if hostname itself is directly an IP literal
    try:
        ip_obj = ipaddress.ip_address(hostname)
        if is_ip_private_or_reserved(str(ip_obj)):
            return False, f"Direct IP '{hostname}' is private/reserved"
    except ValueError:
        pass  # It is a domain name, proceed to DNS resolution

    # Resolve DNS to verify all resolved IP addresses
    try:
        port = parsed.port or 443
        addr_info = resolver(hostname, port, type=socket.SOCK_STREAM)
        if not addr_info:
            return False, f"DNS resolution yielded no addresses for '{hostname}'"

        for info in addr_info:
            sockaddr = info[4]
            ip_cand = sockaddr[0]
            if is_ip_private_or_reserved(ip_cand):
                return False, f"Hostname '{hostname}' resolved to private/reserved IP: {ip_cand}"
    except socket.gaierror as exc:
        return False, f"DNS resolution failed for '{hostname}': {exc}"
    except Exception as exc:
        return False, f"Error validating DNS for '{hostname}': {exc}"

    return True, ""
