from __future__ import annotations
import os
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import (
    CheckConstraint, Column, DateTime, Index,
    Integer, String, Text, UniqueConstraint,
)
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent.parent.parent
DEFAULT_DB_PATH = BASE_DIR / "data" / "lunchleger.db"
DATABASE_URL = os.getenv("DATABASE_URL", f"sqlite+aiosqlite:///{DEFAULT_DB_PATH}")

engine = create_async_engine(DATABASE_URL, echo=False)
AsyncSessionLocal = async_sessionmaker(engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


# ── Orders ─────────────────────────────────────────────────────────────────────

class OrderRecord(Base):
    """One row per completed lunch session."""
    __tablename__ = "orders"
    __table_args__ = (
        CheckConstraint("mode IN ('delivery', 'dine_out')", name="ck_orders_mode"),
    )

    session_id      = Column(String, primary_key=True)
    channel_id      = Column(String, nullable=False, index=True)
    restaurant_name = Column(String, nullable=False)
    restaurant_id   = Column(String, nullable=False)
    mode            = Column(String, nullable=False)
    total_amount    = Column(Integer, nullable=False)
    agent_reasoning = Column(Text, default="")
    agent_steps     = Column(Text, nullable=True)
    order_ref       = Column(String, nullable=True)
    placed_at       = Column(DateTime, default=datetime.utcnow)


class MemberSpend(Base):
    """Per-member spend breakdown for each session."""
    __tablename__ = "member_spend"
    __table_args__ = (
        UniqueConstraint("session_id", "member_name", name="uq_member_spend_session_member"),
        Index("ix_member_spend_channel_placed", "channel_id", "placed_at"),
    )

    id          = Column(Integer, primary_key=True, autoincrement=True)
    session_id  = Column(String, nullable=False, index=True)
    channel_id  = Column(String, nullable=False)
    member_name = Column(String, nullable=False)
    amount      = Column(Integer, nullable=False)
    placed_at   = Column(DateTime, default=datetime.utcnow)


class TeamBudget(Base):
    """Monthly budget per channel."""
    __tablename__ = "team_budget"

    channel_id     = Column(String, primary_key=True)
    monthly_budget = Column(Integer, default=15000)
    updated_at     = Column(DateTime, default=datetime.utcnow)


# ── Sessions ───────────────────────────────────────────────────────────────────

class SessionRecord(Base):
    """Persistent store for lunch sessions — survives server restarts."""
    __tablename__ = "sessions"

    session_id = Column(String, primary_key=True)
    channel_id = Column(String, nullable=False, index=True)
    created_by = Column(String, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)
    expires_at = Column(DateTime, nullable=False)
    status     = Column(String, nullable=False, default="open")
    message_ts = Column(String, nullable=True)


class SessionPreferenceRecord(Base):
    """Per-member preferences captured during a session."""
    __tablename__ = "session_preferences"
    __table_args__ = (
        UniqueConstraint("session_id", "member_id", name="uq_session_pref_member"),
    )

    id          = Column(Integer, primary_key=True, autoincrement=True)
    session_id  = Column(String, nullable=False, index=True)
    member_id   = Column(String, nullable=False)
    member_name = Column(String, nullable=False)
    dietary     = Column(Text, nullable=False)   # JSON array
    cuisine     = Column(Text, nullable=False)   # JSON array
    budget      = Column(Integer, nullable=False)
    mode        = Column(String, nullable=False)


# ── Init ───────────────────────────────────────────────────────────────────────

async def init_db() -> None:
    """Create all tables and apply safe additive migrations on startup."""
    from sqlalchemy import text
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        # Add agent_steps column to existing orders tables that predate this column
        try:
            await conn.execute(text("ALTER TABLE orders ADD COLUMN agent_steps TEXT"))
        except Exception:
            pass  # column already exists


async def get_session() -> AsyncSession:
    async with AsyncSessionLocal() as session:
        yield session
