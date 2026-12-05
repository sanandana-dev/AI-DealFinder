"""
SQLAlchemy 2.x Database Engine & Session Management (PostgreSQL + AsyncPG).

Replaces the legacy single-lock sqlite3 connection model in `db.py` with
connection-pooled async sessions for FastAPI and arq workers, plus a sync
engine helper for Alembic migrations and one-off CLI scripts.
"""
from __future__ import annotations

from typing import AsyncIterator, Optional

from sqlalchemy import Engine, create_engine
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from .config import settings


class Base(DeclarativeBase):
    """Declarative base for all Phase 2+ PostgreSQL ORM models."""


_async_engine: Optional[AsyncEngine] = None
_async_session_factory: Optional[async_sessionmaker[AsyncSession]] = None
_sync_engine: Optional[Engine] = None


def get_async_engine(database_url: Optional[str] = None) -> AsyncEngine:
    global _async_engine
    if _async_engine is None or database_url is not None:
        url = database_url or settings.async_database_url
        engine = create_async_engine(
            url,
            pool_pre_ping=True,
            pool_size=10 if not url.startswith("sqlite") else 5,
            max_overflow=20 if not url.startswith("sqlite") else 0,
        )
        if database_url is not None:
            return engine
        _async_engine = engine
    return _async_engine


def get_async_session_factory(
    engine: Optional[AsyncEngine] = None,
) -> async_sessionmaker[AsyncSession]:
    global _async_session_factory
    if engine is not None:
        return async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    if _async_session_factory is None:
        _async_session_factory = async_sessionmaker(
            get_async_engine(),
            expire_on_commit=False,
            class_=AsyncSession,
        )
    return _async_session_factory


def get_sync_engine(database_url: Optional[str] = None) -> Engine:
    global _sync_engine
    if _sync_engine is None or database_url is not None:
        url = database_url or settings.sync_database_url
        engine = create_engine(url, pool_pre_ping=True)
        if database_url is not None:
            return engine
        _sync_engine = engine
    return _sync_engine


async def get_db_session() -> AsyncIterator[AsyncSession]:
    """FastAPI dependency yielding an async SQLAlchemy session."""
    factory = get_async_session_factory()
    async with factory() as session:
        yield session


async def dispose_engines() -> None:
    global _async_engine, _async_session_factory, _sync_engine
    if _async_engine is not None:
        await _async_engine.dispose()
        _async_engine = None
    _async_session_factory = None
    if _sync_engine is not None:
        _sync_engine.dispose()
        _sync_engine = None
