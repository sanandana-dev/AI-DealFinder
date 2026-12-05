# DealFinder Operations Runbook

## 1. Observability Endpoints
- **Prometheus Metrics:** `GET /metrics` (exposes `dealfinder_worker_requests_total`, `dealfinder_worker_retries_total`, `dealfinder_domain_pause_events_total`, `dealfinder_domain_paused`, `dealfinder_observations_written_total`, `dealfinder_browser_use_steps_total`, `dealfinder_browser_use_cost_usd_total`, cache hits/misses).
- **Store Health & Circuit State (Admin):** `GET /api/v1/admin/store-health` (requires `X-Admin-Key`).

## 2. Pausing and Resuming a Domain Manually
When a retailer changes layout or starts returning `403`/`429`:
```powershell
# Pause amazon.in for 1 hour (3600s)
curl -X POST "http://127.0.0.1:8000/api/v1/admin/domains/amazon.in/pause?duration_seconds=3600" `
  -H "X-Admin-Key: $env:ADMIN_API_KEY"

# Resume amazon.in
curl -X POST "http://127.0.0.1:8000/api/v1/admin/domains/amazon.in/resume" `
  -H "X-Admin-Key: $env:ADMIN_API_KEY"
```

## 3. Escalating Automatic Pause Schedule
Repeated `403`, `429`, or CAPTCHA events within `DOMAIN_PAUSE_WINDOW_SECONDS` (default 120s) pause the domain automatically:
- Level 0 → **15 minutes**
- Level 1 → **1 hour**
- Level 2 → **6 hours**
- Level 3 → **24 hours**

After cooldown expires, the domain enters `HALF_OPEN` and permits a single probe request before returning to `CLOSED`.

## 4. Recommended Alert Rules
1. **Domain Paused:** Alert if `dealfinder_domain_paused == 1` for > 30 minutes on a primary Tier 1/2 store.
2. **Low Success Rate:** Alert if `ok_200 / total_requests < 0.70` over 15 minutes for any domain.
3. **Browser Use Budget:** Alert if `dealfinder_browser_use_cost_usd_total` or step count spikes unexpectedly.
4. **Queue Depth Growth:** Alert if `arq:http` or `arq:playwright` depth exceeds 200 jobs for > 10 minutes.
