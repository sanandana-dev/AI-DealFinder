"""
Escalating Domain Pause & HALF_OPEN Probe Manager + Priority Shedding.

Escalation schedule on repeated 403/429/CAPTCHA events:
  15 min -> 1 hour -> 6 hours -> 24 hours
"""
from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass, field
from typing import Deque, Dict, Optional

ESCALATION_COOLDOWNS_SECONDS = (
    15 * 60,       # 15 minutes
    60 * 60,       # 1 hour
    6 * 60 * 60,   # 6 hours
    24 * 60 * 60,  # 24 hours
)

PRIORITY_USER_DISCOVERY = 1
PRIORITY_TRACKED_REFRESH = 2
PRIORITY_CATEGORY_SWEEP = 3


@dataclass
class DomainPauseRecord:
    domain: str
    status: str = "CLOSED"  # CLOSED | PAUSED | HALF_OPEN
    escalation_level: int = 0
    failure_timestamps: Deque[float] = field(default_factory=deque)
    paused_until: Optional[float] = None
    last_reason: Optional[str] = None
    manual_override: bool = False
    probe_in_flight: bool = False


class DomainPauseManager:
    def __init__(
        self,
        failure_threshold: int = 3,
        failure_window_seconds: float = 120.0,
    ) -> None:
        self.failure_threshold = failure_threshold
        self.failure_window_seconds = failure_window_seconds
        self._records: Dict[str, DomainPauseRecord] = {}

    def _get(self, domain: str) -> DomainPauseRecord:
        d = domain.lower()
        if d not in self._records:
            self._records[d] = DomainPauseRecord(domain=d)
        return self._records[d]

    def can_request(self, domain: str, priority: int = PRIORITY_USER_DISCOVERY, now: Optional[float] = None) -> bool:
        rec = self._get(domain)
        t = now if now is not None else time.time()

        if rec.status == "PAUSED":
            if not rec.manual_override and rec.paused_until is not None and t >= rec.paused_until:
                rec.status = "HALF_OPEN"
                rec.probe_in_flight = False
            else:
                return False

        if rec.status == "HALF_OPEN":
            if rec.probe_in_flight:
                return False
            # Shed low-priority sweeps when recovering
            if priority > PRIORITY_TRACKED_REFRESH:
                return False
            rec.probe_in_flight = True
            return True

        # Pressure shedding: if domain already has >= threshold-1 recent failures, shed category sweeps
        cutoff = t - self.failure_window_seconds
        recent = sum(1 for ts in rec.failure_timestamps if ts >= cutoff)
        if recent >= max(1, self.failure_threshold - 1) and priority >= PRIORITY_CATEGORY_SWEEP:
            return False

        return True

    def record_success(self, domain: str) -> None:
        rec = self._get(domain)
        rec.status = "CLOSED"
        rec.escalation_level = 0
        rec.failure_timestamps.clear()
        rec.paused_until = None
        rec.last_reason = None
        rec.manual_override = False
        rec.probe_in_flight = False

    def record_restriction(self, domain: str, reason: str, now: Optional[float] = None) -> DomainPauseRecord:
        rec = self._get(domain)
        t = now if now is not None else time.time()
        cutoff = t - self.failure_window_seconds
        while rec.failure_timestamps and rec.failure_timestamps[0] < cutoff:
            rec.failure_timestamps.popleft()
        rec.failure_timestamps.append(t)
        rec.last_reason = reason
        rec.probe_in_flight = False

        if rec.status == "HALF_OPEN" or len(rec.failure_timestamps) >= self.failure_threshold:
            idx = min(rec.escalation_level, len(ESCALATION_COOLDOWNS_SECONDS) - 1)
            cooldown = ESCALATION_COOLDOWNS_SECONDS[idx]
            rec.status = "PAUSED"
            rec.paused_until = t + cooldown
            rec.escalation_level = min(rec.escalation_level + 1, len(ESCALATION_COOLDOWNS_SECONDS) - 1)
        return rec

    def manual_pause(self, domain: str, reason: str = "manual_admin_pause", duration_seconds: int = 3600, now: Optional[float] = None) -> DomainPauseRecord:
        rec = self._get(domain)
        t = now if now is not None else time.time()
        rec.status = "PAUSED"
        rec.manual_override = True
        rec.paused_until = t + duration_seconds
        rec.last_reason = reason
        return rec

    def manual_resume(self, domain: str) -> DomainPauseRecord:
        rec = self._get(domain)
        self.record_success(domain)
        return rec

    def snapshot(self) -> Dict[str, dict]:
        return {
            d: {
                "status": r.status,
                "escalation_level": r.escalation_level,
                "paused_until": r.paused_until,
                "last_reason": r.last_reason,
                "manual_override": r.manual_override,
            }
            for d, r in sorted(self._records.items())
        }


domain_pause_manager = DomainPauseManager()
