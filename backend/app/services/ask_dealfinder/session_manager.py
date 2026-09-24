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

from .models import NormalizedProduct, ShoppingRequirements

logger = logging.getLogger("dealfinder.ai.session_manager")


@dataclass
class AskSession:
    session_id: str
    original_query: str
    requirements: ShoppingRequirements
    products: List[NormalizedProduct]
    conversation_history: List[Dict[str, str]] = field(default_factory=list)
    created_at: float = field(default_factory=time.time)
    last_active_at: float = field(default_factory=time.time)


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
                    sess.products = products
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
            self._sessions[new_id] = sess
            return sess

    def get_session(self, session_id: str) -> Optional[AskSession]:
        """Fetch session without modifying state."""
        self._cleanup_expired()
        with self._lock:
            return self._sessions.get(session_id)

    def append_turn(self, session_id: str, user_text: str, ai_summary: str) -> None:
        """Record a conversational turn."""
        with self._lock:
            sess = self._sessions.get(session_id)
            if sess:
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
