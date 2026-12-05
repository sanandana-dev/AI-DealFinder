import hashlib


def build_scrape_job_id(store_id: str, canonical_url: str) -> str:
    """Deterministic job ID so the same (store, canonical URL) is never queued twice."""
    digest = hashlib.sha256(f"{store_id.lower()}|{canonical_url.strip()}".encode("utf-8")).hexdigest()[:24]
    return f"scrape:{store_id.lower()}:{digest}"
