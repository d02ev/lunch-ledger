from __future__ import annotations
import os
import pytest
import pytest_asyncio

# Use in-memory SQLite for all tests — must be set before any app module is imported
os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///:memory:")

from app.core.session_manager import SessionManager
from app.models import MemberPreference


@pytest.fixture
def sample_prefs() -> dict[str, MemberPreference]:
    return {
        "U001": MemberPreference(
            member_id="U001", member_name="Alice",
            dietary=["vegetarian"], cuisine=["indian", "chinese"],
            budget=350, mode="delivery",
        ),
        "U002": MemberPreference(
            member_id="U002", member_name="Bob",
            dietary=["no_nuts"], cuisine=["indian"],
            budget=500, mode="dine_out",
        ),
        "U003": MemberPreference(
            member_id="U003", member_name="Charlie",
            dietary=[], cuisine=["chinese", "italian"],
            budget=400, mode="delivery",
        ),
    }


@pytest.fixture
def fresh_session_manager() -> SessionManager:
    """Returns a fresh SessionManager instance (not the module singleton)."""
    return SessionManager()


@pytest_asyncio.fixture
async def db():
    """Initialize in-memory DB tables and yield; drop all after test."""
    from app.db.database import engine, Base
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
