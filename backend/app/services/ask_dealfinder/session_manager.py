"""
Conversation & Session State Manager for Ask DealFinder.
Maintains retrieved product datasets and interaction history across follow-up queries.
"""
from __future__ import annotations

import logging
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .models import ConversationState, NormalizedProduct, ShoppingRequirements

logger = logging.getLogger("dealfinder.ai.session_manager")


@dataclass
class AskSession:
    session_id: str
    original_query: str
    requirements: ShoppingRequirements
    products: List[NormalizedProduct]
    products_by_index: Dict[int, NormalizedProduct] = field(default_factory=dict)
    products_by_id: Dict[str, NormalizedProduct] = field(default_factory=dict)
    first_recommendation: Optional[NormalizedProduct] = None
    current_recommendation: Optional[NormalizedProduct] = None
    current_recommendation_id: Optional[str] = None
    current_product_ids: List[str] = field(default_factory=list)
    current_product_index_map: Dict[str, str] = field(default_factory=dict)
    priority_weights: Dict[str, str] = field(default_factory=dict)
    conversation_history: List[Dict[str, Any]] = field(default_factory=list)
    turn_count: int = 0
    turn_number: int = 1
    previous_query: Optional[str] = None
    current_query: str = ""
    previous_answer: str = ""
    previous_reasoning: str = ""
    filters: Dict[str, Any] = field(default_factory=dict)
    sort: Optional[str] = None
    created_at: float = field(default_factory=time.time)
    last_active_at: float = field(default_factory=time.time)

    def index_products(self, prods: List[NormalizedProduct]) -> None:
        """Assign display indices (1..N) and index by key for instant resolution."""
        self.products = prods
        self.products_by_index.clear()
        self.products_by_id.clear()
        self.current_product_ids.clear()
        self.current_product_index_map.clear()

        for idx, p in enumerate(prods, start=1):
            p.display_index = idx
            self.products_by_index[idx] = p
            p_id = p.id or f"prod-{abs(hash(p.url or p.name)) % 10000000}"
            self.products_by_id[p_id] = p
            if p.id:
                self.products_by_id[p.id] = p
            self.current_product_ids.append(p_id)
            self.current_product_index_map[str(idx)] = p_id
            if p.variant_key:
                self.products_by_id[p.variant_key] = p

        if prods:
            if not self.first_recommendation:
                self.first_recommendation = prods[0]
            self.current_recommendation = prods[0]
            self.current_recommendation_id = self.current_product_ids[0] if self.current_product_ids else None

    def resolve_product_reference(self, ref_text: str) -> Optional[NormalizedProduct]:
        """Resolves pronouns, ordinals, brand references, product IDs, and superlatives against session products."""
        raw_ref = (ref_text or "").strip()
        if raw_ref in self.products_by_id:
            return self.products_by_id[raw_ref]
        lowered = raw_ref.lower()
        if lowered in self.products_by_id:
            return self.products_by_id[lowered]


        # 0. Check brand-qualified ordinal references (e.g., "first HP option", "the HP one", "first Samsung option")
        for b in ("hp", "samsung", "lenovo", "acer", "asus", "dell", "apple", "motorola", "infinix", "realme", "redmi", "xiaomi", "oneplus", "sony"):
            if b in lowered:
                matching_brand_prods = [
                    p for p in self.products
                    if (p.brand and b in p.brand.lower()) or b in p.name.lower()
                ]
                if matching_brand_prods:
                    if any(w in lowered for w in ("second", "2nd", "option 2")):
                        return matching_brand_prods[1] if len(matching_brand_prods) > 1 else matching_brand_prods[0]
                    return matching_brand_prods[0]

        # 1. Ordinals
        if any(w in lowered for w in ("first", "1st", "number 1", "option 1", "recommend first", "top one", "best match")):
            return self.products_by_index.get(1) or self.first_recommendation
        if any(w in lowered for w in ("second", "2nd", "number 2", "option 2")):
            return self.products_by_index.get(2)
        if any(w in lowered for w in ("third", "3rd", "number 3", "option 3")):
            return self.products_by_index.get(3)
        if any(w in lowered for w in ("fourth", "4th", "number 4", "option 4")):
            return self.products_by_index.get(4)
        if any(w in lowered for w in ("last one", "last option")):
            return self.products[-1] if self.products else None

        # 2. Pronouns and demonstratives ("this laptop", "this phone", "this one", "that one", "current", "the laptop", "the phone")
        if any(w in lowered for w in ("this laptop", "this phone", "this device", "this one", "this", "that one", "that", "current", "the laptop", "the phone", "the product", "the recommendation")):
            return self.current_recommendation or self.products_by_index.get(1)

        # 3. Superlatives ("cheaper one", "cheapest", "expensive one", "most expensive")
        if any(w in lowered for w in ("cheaper", "cheapest", "lowest price", "more affordable")):
            if self.products:
                return min(self.products, key=lambda p: p.price)
        if any(w in lowered for w in ("expensive", "pricier", "highest price", "top tier")):
            if self.products:
                return max(self.products, key=lambda p: p.price)

        # 4. Previous references
        if any(w in lowered for w in ("previous product", "previous recommendation", "earlier one", "first recommended")):
            return self.first_recommendation or self.products_by_index.get(1)

        # 5. General brand match
        for p in self.products:
            if p.brand and p.brand.lower() in lowered:
                return p
            p_name_words = p.name.lower().split()
            if p_name_words and p_name_words[0] in lowered:
                return p

        return self.current_recommendation or self.products_by_index.get(1)

    def to_conversation_state(self) -> ConversationState:
        """Exports complete, structured conversation state matching API specification."""
        prod_summaries = []
        for p in self.products[:8]:
            p_id = p.id or f"prod-{abs(hash(p.url or p.name)) % 10000000}"
            prod_summaries.append({
                "product_id": p_id,
                "name": p.name,
                "brand": p.brand,
                "price": p.price,
                "store": p.store,
                "rating": p.rating,
                "specifications": p.specifications or {},
            })

        curr_rec_dict = None
        if self.current_recommendation:
            cr = self.current_recommendation
            cr_id = cr.id or self.current_recommendation_id or f"prod-{abs(hash(cr.url or cr.name)) % 10000000}"
            curr_rec_dict = {
                "product_id": cr_id,
                "name": cr.name,
                "brand": cr.brand,
                "price": cr.price,
                "store": cr.store,
                "rating": cr.rating,
                "specifications": cr.specifications or {},
            }

        return ConversationState(
            conversation_id=self.session_id,
            turn_number=self.turn_number,
            current_intent="purchase",
            category=self.requirements.category or self.requirements.product_type,
            subcategory=self.requirements.sub_category,
            budget_min=self.requirements.budget_min,
            budget_max=self.requirements.budget_max,
            currency=self.requirements.currency or "INR",
            required_specs=self.requirements.required_specs,
            use_cases=self.requirements.use_case,
            preferred_brands=self.requirements.brand_preferences,
            excluded_brands=[],
            priority_order=self.requirements.priority_order,
            explicit_requirements=self.requirements.preferences,
            current_products=prod_summaries,
            current_product_ids=list(self.current_product_ids),
            current_recommendation=curr_rec_dict,
            current_recommendation_id=self.current_recommendation_id,
            current_product_index_map=dict(self.current_product_index_map),
            product_index_map=dict(self.current_product_index_map),
            previous_query=self.previous_query,
            current_query=self.current_query or self.original_query,
            filters=dict(self.filters),
            active_filters=dict(self.filters),
            sort=self.sort,
            active_sort=self.sort,
            previous_answer=self.previous_answer,
            conversation_history=list(self.conversation_history),
        )


class AskSessionManager:
    """
    Lightweight, thread-safe session store with automatic TTL eviction.
    """

    def __init__(self, ttl_seconds: float = 3600.0) -> None:
        self.ttl_seconds = ttl_seconds
        self._sessions: Dict[str, AskSession] = {}
        self._lock = threading.Lock()

    def get_or_create_session(
        self,
        session_id: Optional[str] = None,
        query: str = "",
        requirements: Optional[ShoppingRequirements] = None,
        products: Optional[List[NormalizedProduct]] = None,
    ) -> AskSession:
        """Retrieve an existing session or initialize a new one."""
        self._cleanup_expired()

        with self._lock:
            if session_id and session_id in self._sessions:
                sess = self._sessions[session_id]
                sess.last_active_at = time.time()
                # Update products if new search results provided
                if products:
                    sess.index_products(products)
                if requirements:
                    sess.requirements = requirements
                return sess

            # Create new session
            new_id = session_id or str(uuid.uuid4())
            sess = AskSession(
                session_id=new_id,
                original_query=query,
                requirements=requirements or ShoppingRequirements(),
                products=products or [],
            )
            if products:
                sess.index_products(products)
            self._sessions[new_id] = sess
            return sess

    def get_session(self, session_id: str) -> Optional[AskSession]:
        """Fetch session without modifying state."""
        self._cleanup_expired()
        with self._lock:
            return self._sessions.get(session_id)

    def delete_session(self, session_id: str) -> None:
        """Evicts a session from store."""
        with self._lock:
            self._sessions.pop(session_id, None)

    def append_turn(
        self,
        session_id: str,
        user_text: str,
        ai_summary: str,
        recommended_product_id: Optional[str] = None,
        extra_data: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Record a conversational turn."""
        with self._lock:
            sess = self._sessions.get(session_id)
            if sess:
                sess.previous_query = sess.current_query or sess.original_query
                sess.current_query = user_text
                sess.turn_count += 1
                sess.turn_number = sess.turn_count
                sess.previous_answer = ai_summary
                if recommended_product_id:
                    sess.current_recommendation_id = recommended_product_id
                sess.conversation_history.append({"role": "user", "content": user_text})
                sess.conversation_history.append({"role": "assistant", "content": ai_summary})
                sess.last_active_at = time.time()

    def _cleanup_expired(self) -> None:
        """Prune stale sessions exceeding TTL."""
        now = time.time()
        with self._lock:
            expired_keys = [
                k for k, v in self._sessions.items() if (now - v.last_active_at) > self.ttl_seconds
            ]
            for k in expired_keys:
                del self._sessions[k]


# Global session manager instance
ask_session_manager = AskSessionManager()

