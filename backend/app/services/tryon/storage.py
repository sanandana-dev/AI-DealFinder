"""
Ephemeral storage manager for transient user photos and try-on composites.
Enforces automatic data retention and purging per DPDPA/GDPR compliance.
"""
from __future__ import annotations

import os
import time
import logging
from pathlib import Path
from typing import Optional

logger = logging.getLogger("dealfinder.tryon.storage")


class TemporaryStorageManager:
    def __init__(self, base_dir: str = "./scratch/tryon", retention_minutes: int = 15):
        self.base_dir = Path(base_dir).resolve()
        self.retention_seconds = max(retention_minutes, 1) * 60
        self.base_dir.mkdir(parents=True, exist_ok=True)

    def save_bytes(self, filename: str, data: bytes) -> Path:
        """Save raw bytes to a sanitized file inside base_dir."""
        # Clean filename to avoid path traversal
        clean_name = os.path.basename(filename)
        dest = self.base_dir / clean_name
        with open(dest, "wb") as f:
            f.write(data)
        return dest

    def get_path(self, filename: str) -> Optional[Path]:
        clean_name = os.path.basename(filename)
        p = self.base_dir / clean_name
        return p if p.exists() else None

    def prune_expired(self) -> int:
        """Purge files older than the retention threshold."""
        now = time.time()
        deleted_count = 0
        if not self.base_dir.exists():
            return 0

        for f in self.base_dir.iterdir():
            if f.is_file():
                try:
                    mtime = f.stat().st_mtime
                    if now - mtime > self.retention_seconds:
                        f.unlink()
                        deleted_count += 1
                except Exception as exc:
                    logger.debug("Could not remove temp tryon file %s: %s", f, exc)

        if deleted_count > 0:
            logger.info("[Storage] Purged %d expired transient tryon files", deleted_count)
        return deleted_count

    def remove_file(self, filename: str) -> bool:
        clean_name = os.path.basename(filename)
        p = self.base_dir / clean_name
        if p.exists():
            try:
                p.unlink()
                return True
            except Exception:
                return False
        return False


storage_manager = TemporaryStorageManager()
