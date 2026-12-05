"""
Structured JSON Logging & Prometheus-format Metrics Registry.
"""
from __future__ import annotations

import json
import logging
from collections import Counter
from typing import Any, Dict, Optional


def log_worker_event(
    logger: logging.Logger,
    event: str,
    *,
    job_id: Optional[str] = None,
    task_id: Optional[str] = None,
    domain: Optional[str] = None,
    tier: Optional[int] = None,
    attempt: Optional[int] = None,
    **extra: Any,
) -> None:
    payload: Dict[str, Any] = {
        "event": event,
        "job_id": job_id,
        "task_id": task_id,
        "domain": domain,
        "tier": tier,
        "attempt": attempt,
        **extra,
    }
    logger.info(json.dumps(payload, default=str))


class WorkerMetricsRegistry:
    def __init__(self) -> None:
        self.requests_total: Counter[tuple[str, str, str]] = Counter()  # (domain, tier, outcome)
        self.retries_total: Counter[str] = Counter()                    # domain
        self.retry_after_waits_seconds: Counter[str] = Counter()        # domain (sum)
        self.domain_pause_events: Counter[str] = Counter()              # domain
        self.dead_letter_jobs: Counter[str] = Counter()                 # job_type
        self.observations_written: int = 0
        self.browser_use_steps: int = 0
        self.browser_use_estimated_cost_usd: float = 0.0

    def inc_request(self, domain: str, tier: int, outcome: str) -> None:
        self.requests_total[(domain.lower(), str(tier), outcome)] += 1

    def inc_retry(self, domain: str, wait_seconds: float = 0.0) -> None:
        self.retries_total[domain.lower()] += 1
        self.retry_after_waits_seconds[domain.lower()] += int(round(wait_seconds))

    def inc_pause(self, domain: str) -> None:
        self.domain_pause_events[domain.lower()] += 1

    def inc_dlq(self, job_type: str) -> None:
        self.dead_letter_jobs[job_type] += 1

    def to_prometheus_text(self, domain_states: Optional[Dict[str, dict]] = None, cache_stats: Optional[Dict[str, Any]] = None) -> str:
        lines = [
            "# HELP dealfinder_worker_requests_total Outbound worker requests by domain, tier, and outcome",
            "# TYPE dealfinder_worker_requests_total counter",
        ]
        for (domain, tier, outcome), val in sorted(self.requests_total.items()):
            lines.append(f'dealfinder_worker_requests_total{{domain="{domain}",tier="{tier}",outcome="{outcome}"}} {val}')

        lines.extend([
            "# HELP dealfinder_worker_retries_total Retries scheduled per domain",
            "# TYPE dealfinder_worker_retries_total counter",
        ])
        for domain, val in sorted(self.retries_total.items()):
            lines.append(f'dealfinder_worker_retries_total{{domain="{domain}"}} {val}')

        lines.extend([
            "# HELP dealfinder_domain_pause_events_total Domain pause events triggered",
            "# TYPE dealfinder_domain_pause_events_total counter",
            *(f'dealfinder_domain_pause_events_total{{domain="{d}"}} {v}' for d, v in sorted(self.domain_pause_events.items())),
            "# HELP dealfinder_observations_written_total Price observations written to DB",
            "# TYPE dealfinder_observations_written_total counter",
            f"dealfinder_observations_written_total {self.observations_written}",
            "# HELP dealfinder_browser_use_steps_total Browser Use agent steps executed",
            "# TYPE dealfinder_browser_use_steps_total counter",
            f"dealfinder_browser_use_steps_total {self.browser_use_steps}",
            "# HELP dealfinder_browser_use_cost_usd_total Estimated LLM cost in USD",
            "# TYPE dealfinder_browser_use_cost_usd_total counter",
            f"dealfinder_browser_use_cost_usd_total {self.browser_use_estimated_cost_usd:.6f}",
        ])

        if domain_states:
            lines.append("# HELP dealfinder_domain_paused 1 if domain is currently paused")
            lines.append("# TYPE dealfinder_domain_paused gauge")
            for domain, info in sorted(domain_states.items()):
                paused = 1 if info.get("status") == "PAUSED" else 0
                lines.append(f'dealfinder_domain_paused{{domain="{domain}"}} {paused}')

        if cache_stats:
            hits = cache_stats.get("cache_hits", {}).get("total", 0)
            misses = cache_stats.get("cache_misses", 0)
            lines.append("# HELP dealfinder_search_cache_hits_total Search cache hits")
            lines.append("# TYPE dealfinder_search_cache_hits_total counter")
            lines.append(f"dealfinder_search_cache_hits_total {hits}")
            lines.append("# HELP dealfinder_search_cache_misses_total Search cache misses")
            lines.append("# TYPE dealfinder_search_cache_misses_total counter")
            lines.append(f"dealfinder_search_cache_misses_total {misses}")

        return "\n".join(lines) + "\n"


worker_metrics = WorkerMetricsRegistry()
