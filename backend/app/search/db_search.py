"""
Phase 3: DB-First Search Engine, Explicit Ranking, and Discovery Task Coalescing.

Zero live scraping in request handlers:
1. Normalize & parse query (`parse_query` + category/accessory intent).
2. Retrieve matching products & active listings from PostgreSQL (with portable
   SQLite fallback for offline unit tests).
3. Enforce hard intent filters (price, brand, storage/RAM/GPU, accessory veto).
4. Rank with explicit, configurable `RankingWeights` (correctness first).
5. On empty/thin results, create or join a coalesced `DiscoveryTask` via Redis
   `SET NX` (with negative cache for repeated zero-result queries).
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import settings
from ..matching import specs_conflict
from ..models import (
    Availability,
    ConfidenceBreakdown,
    DealVerdict,
    ExtractionMethod,
    FakeDiscountFlag,
    HistoryStats,
    NormalizedOffer,
    NormalizedSpecs,
    ParsedIntent,
    ScoredOffer,
    SearchResponse,
    VariantResult,
)
from ..pg_models import DiscoveryTask, MatchReviewItem, PriceObservation, Product, Store, StoreListing
from ..query_parser import parse_query
from ..taxonomy import classify_product_type, is_accessory

logger = logging.getLogger("dealfinder.search.db_search")

FRESH_THRESHOLD_SECONDS = 30 * 60
STALE_THRESHOLD_SECONDS = 6 * 60 * 60
NEGATIVE_CACHE_TTL_SECONDS = 15 * 60
DISCOVERY_LOCK_TTL_SECONDS = 120


@dataclass(frozen=True)
class RankingWeights:
    exact_identifier_or_model: float = 40.0
    brand_and_spec_agreement: float = 25.0
    accessory_penalty: float = -60.0
    in_stock_bonus: float = 15.0
    store_count_per_store: float = 4.0
    freshness_max_bonus: float = 10.0
    deal_quality_weight: float = 0.15


DEFAULT_RANKING_WEIGHTS = RankingWeights()


def normalize_query_hash(query: str) -> Tuple[str, str]:
    norm = re.sub(r"\s+", " ", (query or "").strip().lower())
    q_hash = hashlib.sha256(norm.encode("utf-8")).hexdigest()[:32]
    return norm, q_hash


def _offer_matches_hard_filters(
    prod: Product,
    listing: StoreListing,
    obs: PriceObservation,
    intent: ParsedIntent,
) -> bool:
    # Price bounds
    if intent.max_price is not None and obs.price > intent.max_price * 1.02:
        return False
    if intent.min_price is not None and obs.price < intent.min_price * 0.98:
        return False

    # Brand filter
    if intent.brand and prod.brand and prod.brand.lower() != intent.brand.lower():
        return False

    # Hard spec filters (storage, ram, gpu, cpu)
    specs = prod.normalized_specs or {}
    for field, req_val in (intent.required_specs or {}).items():
        actual = specs.get(field)
        if actual and str(actual).lower() != str(req_val).lower():
            return False

    # Accessory veto when searching for a device
    if not getattr(intent, "accessory_allowed", False):
        pt = classify_product_type(listing.source_title, price=obs.price)
        req_pt = getattr(intent, "requested_product_type", None)
        if pt and is_accessory(pt) and pt != req_pt and pt != "tablet" and intent.category in ("smartphones", "laptops", "tvs", "tablets", "audio"):
            return False
        if intent.category == "smartphones" and re.search(
            r"\b(silicone\s+case|phone\s+case|back\s+cover|tempered\s+glass|screen\s+protector)\b",
            listing.source_title,
            re.I,
        ):
            return False

    return True


def score_product_candidate(
    prod: Product,
    listings_obs: Sequence[Tuple[StoreListing, PriceObservation, Store]],
    intent: ParsedIntent,
    now: datetime,
    weights: RankingWeights = DEFAULT_RANKING_WEIGHTS,
) -> float:
    score = 0.0
    norm_q = re.sub(r"\s+", " ", intent.clean_query.lower().strip())
    title_l = prod.canonical_title.lower()
    model_l = (prod.model or "").lower().replace("-", " ")

    # 1. Exact identifier or model match
    if prod.gtin_ean and prod.gtin_ean.lower() in norm_q:
        score += weights.exact_identifier_or_model
    elif model_l and model_l in norm_q:
        score += weights.exact_identifier_or_model
    elif norm_q and norm_q in title_l:
        score += weights.exact_identifier_or_model * 0.85
    else:
        q_tokens = set(re.findall(r"[a-z0-9]+", norm_q))
        t_tokens = set(re.findall(r"[a-z0-9]+", title_l))
        if q_tokens:
            overlap = len(q_tokens & t_tokens) / len(q_tokens)
            score += weights.exact_identifier_or_model * overlap * 0.7

    # 2. Brand & spec agreement
    if intent.brand and prod.brand and prod.brand.lower() == intent.brand.lower():
        score += weights.brand_and_spec_agreement * 0.5
    specs = prod.normalized_specs or {}
    req_specs = intent.required_specs or {}
    if req_specs:
        matched = sum(1 for k, v in req_specs.items() if str(specs.get(k, "")).lower() == str(v).lower())
        score += (matched / len(req_specs)) * (weights.brand_and_spec_agreement * 0.5)

    # 3. Accessory penalty
    pt = classify_product_type(prod.canonical_title)
    if pt and is_accessory(pt) and not getattr(intent, "accessory_allowed", False):
        score += weights.accessory_penalty

    # 4. Availability & store count
    in_stock_any = any(obs.availability == "in_stock" for _, obs, _ in listings_obs)
    if in_stock_any:
        score += weights.in_stock_bonus
    distinct_stores = len({st.id for _, _, st in listings_obs})
    score += min(5, distinct_stores) * weights.store_count_per_store

    # 5. Freshness
    newest = max(obs.observed_at for _, obs, _ in listings_obs)
    if newest.tzinfo is None:
        newest = newest.replace(tzinfo=timezone.utc)
    age_hours = max(0.0, (now - newest).total_seconds() / 3600.0)
    freshness_factor = max(0.0, 1.0 - (age_hours / 24.0))
    score += freshness_factor * weights.freshness_max_bonus

    return round(score, 3)


def check_listing_merge_candidate(
    listing_specs: NormalizedSpecs,
    product_specs: NormalizedSpecs,
    confidence: float,
) -> str:
    """
    Keep hard specs_conflict veto.
    Returns: 'MERGE' | 'REVIEW' | 'SPLIT'
    """
    if specs_conflict(listing_specs, product_specs) is not None:
        return "SPLIT"
    if confidence >= 0.85:
        return "MERGE"
    if confidence >= 0.75:
        return "REVIEW"
    return "SPLIT"


class DiscoveryCoordinator:
    """
    Manages Redis `SET NX` discovery task coalescing and negative caching,
    with an in-process async singleflight fallback when Redis is unavailable.
    """

    def __init__(self, redis_client: Optional[Any] = None) -> None:
        self._redis = redis_client
        self._mem_locks: Dict[str, Tuple[str, float]] = {}
        self._mem_negative: Dict[str, float] = {}
        self._creating: Dict[str, asyncio.Future[DiscoveryTask]] = {}
        self._lock = asyncio.Lock()

    async def is_negatively_cached(self, query_hash: str) -> bool:
        if self._redis is not None:
            try:
                val = await self._redis.get(f"df:neg:{query_hash}")
                return val is not None
            except Exception:
                pass
        exp = self._mem_negative.get(query_hash)
        if exp and exp > time.time():
            return True
        self._mem_negative.pop(query_hash, None)
        return False

    async def set_negative_cache(self, query_hash: str, ttl_seconds: int = NEGATIVE_CACHE_TTL_SECONDS) -> None:
        if self._redis is not None:
            try:
                await self._redis.set(f"df:neg:{query_hash}", "1", ex=ttl_seconds)
                return
            except Exception:
                pass
        self._mem_negative[query_hash] = time.time() + ttl_seconds

    async def get_or_create_task(
        self,
        session: AsyncSession,
        raw_query: str,
        normalized_query: str,
        query_hash: str,
    ) -> Tuple[DiscoveryTask, bool]:
        """
        Coalesce identical in-flight searches into a single DiscoveryTask.
        Returns (task, created_new).
        """
        lock_key = f"df:disc_lock:{query_hash}"
        loop = asyncio.get_running_loop()

        # Coalesce concurrent in-process callers while the leader commits the task
        async with self._lock:
            inflight_fut = self._creating.get(query_hash)
            if inflight_fut is not None:
                is_leader = False
            else:
                inflight_fut = loop.create_future()
                self._creating[query_hash] = inflight_fut
                is_leader = True

        if not is_leader:
            task = await asyncio.shield(inflight_fut)
            return task, False

        try:
            new_task_id = f"disc_{uuid.uuid4().hex[:12]}"
            existing_task_id: Optional[str] = None
            if self._redis is not None:
                try:
                    acquired = await self._redis.set(lock_key, new_task_id, nx=True, ex=DISCOVERY_LOCK_TTL_SECONDS)
                    if not acquired:
                        existing_task_id = await self._redis.get(lock_key)
                        if isinstance(existing_task_id, bytes):
                            existing_task_id = existing_task_id.decode("utf-8")
                except Exception:
                    existing_task_id = None
            else:
                now_t = time.time()
                cur = self._mem_locks.get(lock_key)
                if cur and cur[1] > now_t:
                    existing_task_id = cur[0]
                else:
                    self._mem_locks[lock_key] = (new_task_id, now_t + DISCOVERY_LOCK_TTL_SECONDS)

            if existing_task_id:
                existing = await session.get(DiscoveryTask, existing_task_id)
                if existing is not None:
                    if not inflight_fut.done():
                        inflight_fut.set_result(existing)
                    return existing, False

            stmt = (
                select(DiscoveryTask)
                .where(DiscoveryTask.query_hash == query_hash, DiscoveryTask.status.in_(["pending", "running"]))
                .order_by(DiscoveryTask.requested_at.desc())
                .limit(1)
            )
            db_existing = (await session.execute(stmt)).scalar_one_or_none()
            if db_existing is not None:
                if not inflight_fut.done():
                    inflight_fut.set_result(db_existing)
                return db_existing, False

            task = DiscoveryTask(
                id=new_task_id,
                query_hash=query_hash,
                raw_query=raw_query,
                normalized_query=normalized_query,
                status="pending",
                per_store_progress={},
                result_counts={"products": 0},
            )
            session.add(task)
            await session.commit()
            if not inflight_fut.done():
                inflight_fut.set_result(task)
            return task, True
        except Exception as exc:
            if not inflight_fut.done():
                inflight_fut.set_exception(exc)
            raise
        finally:
            async with self._lock:
                if self._creating.get(query_hash) is inflight_fut:
                    self._creating.pop(query_hash, None)


class DbSearchService:
    """PostgreSQL-first search service (no live scraping in HTTP handlers)."""

    def __init__(
        self,
        weights: RankingWeights = DEFAULT_RANKING_WEIGHTS,
        coordinator: Optional[DiscoveryCoordinator] = None,
    ) -> None:
        self.weights = weights
        self.coordinator = coordinator or DiscoveryCoordinator()

    async def search(
        self,
        session: AsyncSession,
        query: str,
        *,
        category: Optional[str] = None,
        min_price: Optional[float] = None,
        max_price: Optional[float] = None,
        brand: Optional[str] = None,
        sort_by: str = "deal_score_desc",
        limit: int = 24,
        thin_threshold: int = 1,
    ) -> Tuple[SearchResponse, Optional[DiscoveryTask], str]:
        t0 = time.perf_counter()
        intent = parse_query(query)
        if category:
            intent.category = category
        if min_price is not None:
            intent.min_price = min_price
        if max_price is not None:
            intent.max_price = max_price
        if brand:
            intent.brand = brand

        norm_q, q_hash = normalize_query_hash(intent.clean_query or query)
        tokens = [t for t in re.findall(r"[a-z0-9]+", norm_q) if len(t) >= 2]

        # Build query over Product -> StoreListing -> latest PriceObservation
        prod_stmt = select(Product)
        if tokens:
            # Portable substring match (works on both PG and SQLite); PG can also use GIN/tsvector index
            prod_stmt = prod_stmt.where(
                or_(
                    *[
                        or_(
                            func.lower(Product.canonical_title).contains(tok),
                            func.lower(func.coalesce(Product.brand, "")).contains(tok),
                            func.lower(func.coalesce(Product.model, "")).contains(tok),
                            func.lower(func.coalesce(Product.gtin_ean, "")).contains(tok),
                        )
                        for tok in tokens[:5]
                    ]
                )
            )
        if intent.brand:
            prod_stmt = prod_stmt.where(func.lower(func.coalesce(Product.brand, "")) == intent.brand.lower())

        products = (await session.execute(prod_stmt.limit(100))).scalars().all()
        now = datetime.now(timezone.utc)

        ranked_variants: List[Tuple[float, VariantResult]] = []
        newest_obs_overall: Optional[datetime] = None

        for prod in products:
            l_stmt = (
                select(StoreListing, Store)
                .join(Store, Store.id == StoreListing.store_id)
                .where(StoreListing.product_id == prod.id, StoreListing.active.is_(True))
            )
            listing_rows = (await session.execute(l_stmt)).all()
            valid_triples: List[Tuple[StoreListing, PriceObservation, Store]] = []

            for listing, store in listing_rows:
                obs_stmt = (
                    select(PriceObservation)
                    .where(PriceObservation.listing_id == listing.id)
                    .order_by(PriceObservation.observed_at.desc())
                    .limit(1)
                )
                latest_obs = (await session.execute(obs_stmt)).scalar_one_or_none()
                if latest_obs is None:
                    continue
                if not _offer_matches_hard_filters(prod, listing, latest_obs, intent):
                    continue
                valid_triples.append((listing, latest_obs, store))

            if not valid_triples:
                continue

            rank_score = score_product_candidate(prod, valid_triples, intent, now, self.weights)
            scored_offers: List[ScoredOffer] = []

            for listing, obs, store in sorted(valid_triples, key=lambda x: x[1].price):
                obs_dt = obs.observed_at if obs.observed_at.tzinfo else obs.observed_at.replace(tzinfo=timezone.utc)
                if newest_obs_overall is None or obs_dt > newest_obs_overall:
                    newest_obs_overall = obs_dt

                avail = Availability.IN_STOCK if obs.availability == "in_stock" else Availability.OUT_OF_STOCK
                try:
                    ext = ExtractionMethod(obs.extraction_method)
                except ValueError:
                    ext = ExtractionMethod.STRUCTURED_DATA

                norm_offer = NormalizedOffer(
                    offer_id=f"{store.id}:{listing.id}",
                    store_id=store.id,
                    store_name=store.name,
                    source_title=listing.source_title,
                    url=listing.product_url,
                    price=obs.price,
                    final_price=obs.price,
                    mrp=obs.mrp,
                    availability=avail,
                    seller_name=listing.seller_name,
                    seller_rating=listing.seller_rating,
                    sku=listing.store_sku,
                    image_url=listing.image_url or prod.canonical_image,
                    extraction_method=ext,
                    checked_at=obs_dt,
                    specs=NormalizedSpecs(
                        brand=prod.brand,
                        model=prod.model,
                        storage=(prod.normalized_specs or {}).get("storage"),
                        ram=(prod.normalized_specs or {}).get("ram"),
                        gpu=(prod.normalized_specs or {}).get("gpu"),
                        screen_size=(prod.normalized_specs or {}).get("screen_size"),
                        cpu=(prod.normalized_specs or {}).get("cpu"),
                        color=(prod.normalized_specs or {}).get("color"),
                    ),
                )
                scored_offers.append(
                    ScoredOffer(
                        offer=norm_offer,
                        history=HistoryStats(sufficient=False, days_of_data=0, observed_days=0, trend="insufficient_data"),
                        fake_discount=FakeDiscountFlag(is_fake_discount=False, advertised_discount_pct=0.0),
                        confidence=ConfidenceBreakdown(
                            freshness_weight=1.0,
                            extraction_weight=1.0,
                            match_weight=1.0,
                            source_status_weight=1.0,
                            overall=1.0,
                        ),
                        verdict=DealVerdict.INSUFFICIENT_DATA,
                        deal_score=None,
                        explanation="Verified from catalog observation.",
                    )
                )

            variant = VariantResult(
                variant_key=prod.variant_key,
                canonical_title=prod.canonical_title,
                specs=scored_offers[0].offer.specs,
                best_offer=scored_offers[0],
                all_offers=scored_offers,
                total_offers=len(scored_offers),
                sources_checked=len({o.offer.store_id for o in scored_offers}),
                brand=prod.brand,
                category=prod.category,
                image_url=prod.canonical_image or scored_offers[0].offer.image_url,
            )
            ranked_variants.append((rank_score, variant))

        if sort_by == "price_asc":
            ranked_variants.sort(key=lambda item: item[1].best_offer.offer.final_price)
        elif sort_by == "freshness_desc":
            ranked_variants.sort(key=lambda item: item[1].best_offer.offer.checked_at, reverse=True)
        else:
            ranked_variants.sort(key=lambda item: item[0], reverse=True)

        results = [v for _, v in ranked_variants[:limit]]

        # Determine freshness
        data_freshness = "empty"
        if newest_obs_overall is not None:
            age_s = (now - newest_obs_overall).total_seconds()
            data_freshness = "fresh" if age_s <= FRESH_THRESHOLD_SECONDS else "stale"

        # Discovery on miss / thin results (unless negatively cached)
        discovery_task: Optional[DiscoveryTask] = None
        discovery_meta: Optional[Dict[str, Any]] = None
        if len(results) < thin_threshold:
            if await self.coordinator.is_negatively_cached(q_hash):
                discovery_meta = {"status": "negative_cached", "task_id": None, "stores_pending": 0}
            else:
                discovery_task, _ = await self.coordinator.get_or_create_task(
                    session=session,
                    raw_query=query,
                    normalized_query=norm_q,
                    query_hash=q_hash,
                )
                discovery_meta = {
                    "status": discovery_task.status,
                    "task_id": discovery_task.id,
                    "stores_pending": len(discovery_task.per_store_progress or {}),
                }

        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        resp = SearchResponse(
            query=query,
            status="discovering" if (discovery_task and len(results) == 0) else "success",
            search_time_ms=elapsed_ms,
            stores_compared=len({o.offer.store_id for v in results for o in v.all_offers}),
            best_price=min((v.best_offer.offer.final_price for v in results), default=None),
            parsed_intent=intent,
            sources_checked=0,
            sources_successful=0,
            total_matches=len(results),
            results=results,
            top_result=results[0] if results else None,
            last_updated=newest_obs_overall.isoformat() if newest_obs_overall else None,
            canonical_query=norm_q,
            discovery=discovery_meta,
            data_freshness=data_freshness,
        )
        return resp, discovery_task, data_freshness
