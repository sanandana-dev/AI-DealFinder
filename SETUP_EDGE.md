# DealFinder Zero-Cost Edge & SWR Setup Guide

This guide covers running the **Cloudflare Worker Edge Shield** (`edge-worker/`) in front of the **FastAPI SWR + RetailerGuard** origin (`backend/`) on a **₹0/free-tier** stack.

---

## 1. Run FastAPI Origin Locally

```powershell
cd backend
.venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8000
```

Verify observability endpoint:
```powershell
curl http://127.0.0.1:8000/health/search-engine
```

---

## 2. Run Cloudflare Worker Locally (`wrangler dev`)

Prerequisites: Node.js 18+ installed.

```powershell
cd edge-worker
npm install
npx wrangler dev
```

`wrangler dev` starts the Edge Shield on `http://127.0.0.1:8787` and proxies cache misses to `ORIGIN_URL` (`http://127.0.0.1:8000` in `wrangler.toml`).

Test query normalization & edge caching:
```powershell
# First request -> X-Edge-Cache: MISS, X-Canonical-Query: iphone-15-128gb
curl -i "http://127.0.0.1:8787/api/v1/search?q=iPhone%2015%20128GB"

# Equivalent variant -> X-Edge-Cache: HIT (served from Cloudflare edge cache)
curl -i "http://127.0.0.1:8787/api/v1/search?q=iphone+15+128+gb"
```

---

## 3. Prove 100 Concurrent Requests = 1 Outbound Fetch

Run the standalone `asyncio` + `httpx` proof script:

```powershell
cd backend
.venv\Scripts\python.exe scripts\test_concurrent_coalescing.py
```

Or run the full pytest suite for SWR, coalescing, and `RetailerGuard`:
```powershell
cd backend
.venv\Scripts\python.exe -m pytest tests\test_edge_swr_coalescing.py -v
```

---

## 4. Deploy Cloudflare Worker on the Free Tier

1. Authenticate Wrangler (one-time):
   ```powershell
   cd edge-worker
   npx wrangler login
   ```
2. Set your public FastAPI origin URL in `edge-worker/wrangler.toml`:
   ```toml
   [vars]
   ORIGIN_URL = "https://your-fastapi-origin.example.com"
   ```
3. Deploy:
   ```powershell
   npx wrangler deploy
   ```
4. Point the frontend (`?api=https://dealfinder-edge-shield.<your-subdomain>.workers.dev`) or your custom domain DNS to the deployed Worker.
