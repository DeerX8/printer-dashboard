"""Async SQLite layer (SQLModel on SQLAlchemy 2.x + aiosqlite).

The live dashboard reads from the manager's in-memory store, NOT the DB, so DB
contention never affects the UI. The DB holds only durable data: the printer
registry and an append-only event/audit log.
"""
from __future__ import annotations

import os
from collections.abc import AsyncIterator
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel

# Importing models registers their tables on SQLModel.metadata before create_all.
from app import models  # noqa: F401

# File-based by default; override with FLEET_DB_URL (e.g. an in-memory URL in tests).
DB_URL = os.getenv("FLEET_DB_URL", "sqlite+aiosqlite:///./data/fleet.db")

# Ensure the parent directory exists for a file-based SQLite URL.
if DB_URL.startswith("sqlite+aiosqlite:///") and ":memory:" not in DB_URL:
    _db_path = DB_URL.split("///", 1)[1]
    if _db_path:
        Path(_db_path).parent.mkdir(parents=True, exist_ok=True)

engine = create_async_engine(DB_URL, echo=False, future=True)

# expire_on_commit=False is REQUIRED for async: otherwise attribute access after
# commit triggers lazy I/O outside the async context (MissingGreenlet errors).
async_session = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


async def init_db() -> None:
    """Create tables and enable WAL (better concurrent read/write)."""
    async with engine.connect() as conn:
        # WAL is a persistent property of the DB file; setting it once is enough.
        # (PRAGMA must run outside a transaction, hence a plain connect().)
        await conn.exec_driver_sql("PRAGMA journal_mode=WAL")
        await conn.exec_driver_sql("PRAGMA busy_timeout=5000")
    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all)


async def get_session() -> AsyncIterator[AsyncSession]:
    """FastAPI dependency yielding a request-scoped async session."""
    async with async_session() as session:
        yield session
