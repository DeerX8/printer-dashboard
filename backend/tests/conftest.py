"""Pytest fixtures. Sets a test DB URL BEFORE app.db is imported, and ensures
the schema exists for each test."""
import os

import pytest_asyncio

# Must be set before anything imports app.db (which reads it at module load).
os.environ.setdefault("FLEET_DB_URL", "sqlite+aiosqlite:///./data/test_fleet.db")
# Route the app's lifespan to a fake-only config (no real hardware in tests).
os.environ.setdefault(
    "FLEET_CONFIG", os.path.join(os.path.dirname(__file__), "test_config.yaml")
)


@pytest_asyncio.fixture(autouse=True)
async def _init_db():
    from app.db import init_db

    await init_db()
    yield
