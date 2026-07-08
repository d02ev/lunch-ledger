from __future__ import annotations
from datetime import datetime, timedelta

import pytest
import pytest_asyncio

from app.db.ledger import LedgerRepository
from app.models import OrderItem, PlacedOrder


def make_order(session_id="S001", channel_id="C001", mode="delivery",
               total=1200, placed_at=None) -> PlacedOrder:
    return PlacedOrder(
        session_id=session_id,
        channel_id=channel_id,
        restaurant_name="Spice Garden",
        restaurant_id="rest_123",
        mode=mode,
        total_amount=total,
        per_member=[
            OrderItem(member_name="Alice", items=[], amount=total // 2),
            OrderItem(member_name="Bob",   items=[], amount=total // 2),
        ],
        placed_at=placed_at or datetime.utcnow(),
    )


@pytest.mark.asyncio
class TestSaveAndSummary:
    async def test_save_and_retrieve(self, db):
        repo = LedgerRepository()
        order = make_order()
        await repo.save_order(order)

        summary = await repo.get_spend_summary("C001", "weekly")
        assert summary.total_spend == 1200
        assert summary.session_count == 1
        assert summary.top_restaurant == "Spice Garden"

    async def test_delivery_dineout_split(self, db):
        repo = LedgerRepository()
        await repo.save_order(make_order(session_id="S001", mode="delivery", total=600))
        await repo.save_order(make_order(session_id="S002", mode="dine_out", total=800))

        summary = await repo.get_spend_summary("C001", "weekly")
        assert summary.delivery_spend == 600
        assert summary.dineout_spend == 800

    async def test_per_member_spend(self, db):
        repo = LedgerRepository()
        await repo.save_order(make_order(total=1000))

        summary = await repo.get_spend_summary("C001", "weekly")
        assert summary.per_member["Alice"] == 500
        assert summary.per_member["Bob"] == 500

    async def test_duplicate_save_ignored(self, db):
        repo = LedgerRepository()
        order = make_order()
        await repo.save_order(order)
        await repo.save_order(order)  # should not raise

        summary = await repo.get_spend_summary("C001", "weekly")
        assert summary.session_count == 1  # only one order saved

    async def test_monthly_uses_calendar_month(self, db):
        repo = LedgerRepository()
        now = datetime.utcnow()

        # Order from last month — should NOT appear in monthly summary
        last_month = now.replace(day=1) - timedelta(days=1)
        await repo.save_order(make_order(session_id="S001", total=500, placed_at=last_month))

        # Order from this month
        await repo.save_order(make_order(session_id="S002", total=800, placed_at=now))

        summary = await repo.get_spend_summary("C001", "monthly")
        assert summary.total_spend == 800

    async def test_weekly_excludes_old_orders(self, db):
        repo = LedgerRepository()
        old = datetime.utcnow() - timedelta(days=8)
        await repo.save_order(make_order(session_id="S001", total=500, placed_at=old))
        await repo.save_order(make_order(session_id="S002", total=300))

        summary = await repo.get_spend_summary("C001", "weekly")
        assert summary.total_spend == 300


@pytest.mark.asyncio
class TestBudget:
    async def test_default_budget(self, db):
        repo = LedgerRepository()
        budget = await repo.get_budget("C001")
        assert budget == 15000

    async def test_set_and_get_budget(self, db):
        repo = LedgerRepository()
        await repo.set_budget("C001", 20000)
        assert await repo.get_budget("C001") == 20000

    async def test_budget_alert_pct(self, db):
        repo = LedgerRepository()
        await repo.set_budget("C001", 1000)
        status = await repo.save_order(make_order(total=850))
        assert status["budget_pct"] == 85
        assert status["budget"] == 1000

    async def test_budget_over_100_pct(self, db):
        repo = LedgerRepository()
        await repo.set_budget("C001", 500)
        status = await repo.save_order(make_order(total=600))
        assert status["budget_pct"] >= 100
