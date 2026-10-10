# ULTRA Buyer Intelligence — Verification Report

Date: 2026-10-06 · Scope: backend + frontend implementation of the 7-engine,
server-gated ULTRA Buyer Intelligence feature set integrated with Ask DealFinder.

## 1. Security invariants (verified by tests)

| Invariant | Status |
| --- | --- |
| Unauthenticated callers get `401` on every `/api/ultra` route | ✅ `test_ultra_security.py` |
| FREE/PRO callers get the EXACT 403 payload on every route | ✅ payload equality asserted |
| Client-supplied plan signals (`x-user-plan`, `?plan=`, JSON `plan`) never trusted | ✅ forged headers/query/body all stay `403` |
| Plan resolved server-side only (DB tier / demo token); never from client input | ✅ `gating.py` |
| Non-ULTRA UI renders a locked card and never receives intelligence | ✅ `test_ultra_intelligence.mjs` |
| Forged frontend plan cannot unlock data (server re-checks every call) | ✅ architecture + 403 tests |

Exact 403 payload:
```json
{"error":"FORBIDDEN","message":"Ultra subscription required to access Buyer Intelligence features.","upgrade_url":"/pricing"}
```

## 2. Anti-lie semantics (never fabricate a PASS)

| Engine | Rule verified |
| --- | --- |
| 1 Spec Verification | Known value below requirement → `VIOLATED` + ineligible; unknown value → `UNVERIFIED` (never a pass); no requirements → `INSUFFICIENT_DATA` / `NO_REQUIREMENTS` |
| 2 Cost Intelligence | Upfront = listed + delivery + platform + mandatory − coupons; effective = upfront − cashback; NULL delivery/platform fee → `UNVERIFIED` (never silently ₹0); percent coupons computed correctly |
| 3 Policy Guard | Missing warranty/returns/seller → `UNVERIFIED`/`PARTIALLY_VERIFIED`; never assumed safe |
| 5 Cart Optimizer | 0/1 knapsack; `total_upfront_payable` never exceeds budget |
| 7 Negotiation | Every lever carries verified supporting data; walkaway = verified upfront |

## 3. Requirement-filter leak fixes (deterministic search integrity)

- Ranter STEP 3 now evaluates every SKU with `app/requirements.py`; violators are never promoted into `primary` (land in `alternatives` flagged `is_match=False`); empty-primary fallback promotes compliant items only.
- AI inference can no longer freely invent requirements: it is stripped of the budget misparse bug ("RTX 4050" → ₹4,050) and the LLM `best_match` name is validated against deterministically-filtered primary products.
- Cache key now includes `ram_min_gb`, `storage_min_gb`, `storage_type`, required specs and clean query, so requirement changes can never hit a stale cached answer.
- Orchestrator `_apply_intent_filters` enforces RAM/storage numerically (unknown spec = keep, known but below requirement = drop) instead of lossy string equality.
- Extractor retains spec tokens ("RTX 4050", "16GB RAM", "512GB SSD") in the clean search query for laptop/phone/other device types.
- Pre-existing battery `TypeError` (`'Not verified'` vs float) in ask service fixed.

## 4. Test results

Backend (`.venv\Scripts\python.exe -m pytest tests/ -m "not live" -q --no-header -p no:warnings`):
```
611 passed, 8 deselected in 643.76s
```
- New ULTRA tests included: 55 (security 30+, engines 16, integration 9).

Frontend (`node --test frontend_tests/test_ultra_intelligence.mjs`):
```
8/8 pass
```
- New: gating matrix, `hasUltra()`, lock-card for non-ULTRA turns, full-panel render for ULTRA turns, XSS escaping of catalog text, ineligibility surfacing, unverified-fees rendering.

Note: two pre-existing frontend test files still carry failures unrelated to this
feature (`test_free_tier_permissions.mjs` deal-card expectations; 
`test_ask_dealfinder_fullpage.mjs` expects a non-existent `id="ask-requirements-box"`).
They predate this work; neither touches ULTRA code.

## 5. Deliverables

Backend
- `app/db.py`: `ultra_buyer_profiles`, `offer_costs`, `offer_policies`, `ultra_carts`, `ultra_cart_items` schema + idempotent migration + `delete_user`.
- `app/requirements.py`: shared deterministic verifier.
- `app/ultra/`: `gating.py`, `store.py`, `service.py`, `router.py`, `engines/` (config_intelligence, cost_intelligence, policy_guard, alternative_finder, cart_optimizer, profile_engine, negotiation).
- `app/main.py`: ULTRA router + handler registration + `_attach_ultra_intelligence` (ULTRA-only enrichment of Ask DealFinder responses) + profile injection into `ask_dealfinder`.
- `app/services/ask_dealfinder/`: `models` (NormalizedProduct verdicts, `ultra_intelligence` field), `ranker` (deterministic STEP 3), `service` (profile merge, battery fix, best_match guard), `extractor` (spec-token retention); `app/orchestrator.py` (numeric filter), `app/models.py` (cache key), `app/ai/qwen_intent.py` (budget fix).
- Tests: `tests/test_ultra_security.py`, `tests/test_ultra_engines.py`, `tests/test_ultra_integration.py`, `tests/ultra_fixtures.py`.

Endpoints
- `GET /api/ultra/intelligence/product/{product_id}?offer_id=&requirements=`
- `POST /api/ultra/cart/optimize`
- `GET|PUT /api/ultra/profile`, `POST /api/ultra/profile/reset`, `PATCH /api/ultra/profile/toggle`

Frontend
- `frontend/ultra.js` (gated renderers + live modal + cart optimizer client), `frontend/app.js` (`ultra_intelligence` gate + ask-thread hook), `frontend/index.html` (script include), `frontend/style.css` (ULTRA panel/lock/modal styles), `frontend_tests/test_ultra_intelligence.mjs`.

## 6. How to try it
1. Start backend (port 8001 preferred): demo login `ultra@gmail.com` (demo ULTRA account).
2. Ask DealFinder a laptop query → each AI turn shows the ULTRA panel (verified specs, true-cost vs listed, policy guard, alternatives, negotiation targets) for a logged-in ULTRA user; FREE/PRO users see a lock card.
3. `POST /api/ultra/cart/optimize` packs a bundle against a verified-cost budget.