from __future__ import annotations
import json
import logging
from datetime import datetime, timedelta

from sqlalchemy import select, func, update
from sqlalchemy.exc import IntegrityError

from app.db.database import (
    OrderRecord, MemberSpend, TeamBudget,
    SessionRecord, SessionPreferenceRecord,
    AsyncSessionLocal,
)
from app.models import LunchSession, MemberPreference, PlacedOrder, SpendSummary

logger = logging.getLogger(__name__)


class LedgerRepository:
    """All DB operations for LunchLedger's financial and session layers."""

    # ── Session persistence ────────────────────────────────────────────────────

    async def save_session(self, session: LunchSession) -> None:
        async with AsyncSessionLocal() as db:
            existing = await db.get(SessionRecord, session.session_id)
            if existing:
                existing.status     = session.status
                existing.message_ts = session.message_ts
            else:
                db.add(SessionRecord(
                    session_id  = session.session_id,
                    channel_id  = session.channel_id,
                    created_by  = session.created_by,
                    created_at  = session.created_at,
                    expires_at  = session.expires_at,
                    status      = session.status,
                    message_ts  = session.message_ts,
                ))
            await db.commit()

    async def save_preference(self, session_id: str, pref: MemberPreference) -> None:
        async with AsyncSessionLocal() as db:
            db.add(SessionPreferenceRecord(
                session_id  = session_id,
                member_id   = pref.member_id,
                member_name = pref.member_name,
                dietary     = json.dumps(pref.dietary),
                cuisine     = json.dumps(pref.cuisine),
                budget      = pref.budget,
                mode        = pref.mode,
            ))
            try:
                await db.commit()
            except IntegrityError:
                await db.rollback()
                # Member re-submitted — update existing preference
                await db.execute(
                    update(SessionPreferenceRecord)
                    .where(
                        SessionPreferenceRecord.session_id == session_id,
                        SessionPreferenceRecord.member_id  == pref.member_id,
                    )
                    .values(
                        dietary=json.dumps(pref.dietary),
                        cuisine=json.dumps(pref.cuisine),
                        budget=pref.budget,
                        mode=pref.mode,
                    )
                )
                await db.commit()

    async def update_session_status(self, session_id: str, status: str) -> None:
        async with AsyncSessionLocal() as db:
            record = await db.get(SessionRecord, session_id)
            if record:
                record.status = status
                await db.commit()

    async def load_active_sessions(self) -> list[LunchSession]:
        """Load non-expired open/processing sessions from DB for in-memory hydration."""
        now = datetime.utcnow()
        async with AsyncSessionLocal() as db:
            rows = (
                await db.execute(
                    select(SessionRecord).where(
                        SessionRecord.status.in_(["open", "processing"]),
                        SessionRecord.expires_at > now,
                    )
                )
            ).scalars().all()

            sessions = []
            for row in rows:
                # Load preferences for this session
                pref_rows = (
                    await db.execute(
                        select(SessionPreferenceRecord).where(
                            SessionPreferenceRecord.session_id == row.session_id
                        )
                    )
                ).scalars().all()

                prefs = {
                    p.member_id: MemberPreference(
                        member_id   = p.member_id,
                        member_name = p.member_name,
                        dietary     = json.loads(p.dietary),
                        cuisine     = json.loads(p.cuisine),
                        budget      = p.budget,
                        mode        = p.mode,
                    )
                    for p in pref_rows
                }

                sessions.append(LunchSession(
                    session_id  = row.session_id,
                    channel_id  = row.channel_id,
                    created_by  = row.created_by,
                    created_at  = row.created_at,
                    expires_at  = row.expires_at,
                    status      = row.status,
                    message_ts  = row.message_ts,
                    preferences = prefs,
                ))
        return sessions

    # ── Order writes ───────────────────────────────────────────────────────────

    async def save_order(self, order: PlacedOrder) -> dict:
        """
        Persist a completed order. Returns budget status dict:
        {"budget_pct": int, "monthly_spend": int, "budget": int}
        Silently ignores duplicate saves (same session_id).
        """
        async with AsyncSessionLocal() as db:
            record = OrderRecord(
                session_id      = order.session_id,
                channel_id      = order.channel_id,
                restaurant_name = order.restaurant_name,
                restaurant_id   = order.restaurant_id,
                mode            = order.mode,
                total_amount    = order.total_amount,
                agent_reasoning = order.agent_reasoning,
                order_ref       = order.order_ref,
                placed_at       = order.placed_at,
            )
            db.add(record)

            for member in order.per_member:
                db.add(MemberSpend(
                    session_id  = order.session_id,
                    channel_id  = order.channel_id,
                    member_name = member.member_name,
                    amount      = member.amount,
                    placed_at   = order.placed_at,
                ))

            try:
                await db.commit()
            except IntegrityError:
                await db.rollback()
                logger.warning("Duplicate save_order for session %s — ignored", order.session_id)

        budget       = await self.get_budget(order.channel_id)
        monthly_spend = await self._get_monthly_total(order.channel_id)
        pct = int(monthly_spend / budget * 100) if budget else 0
        return {"budget_pct": pct, "monthly_spend": monthly_spend, "budget": budget}

    async def _get_monthly_total(self, channel_id: str) -> int:
        now   = datetime.utcnow()
        since = datetime(now.year, now.month, 1)
        async with AsyncSessionLocal() as db:
            result = await db.execute(
                select(func.sum(OrderRecord.total_amount)).where(
                    OrderRecord.channel_id == channel_id,
                    OrderRecord.placed_at  >= since,
                )
            )
            return result.scalar() or 0

    # ── Budget ─────────────────────────────────────────────────────────────────

    async def set_budget(self, channel_id: str, amount: int) -> None:
        async with AsyncSessionLocal() as db:
            result = await db.get(TeamBudget, channel_id)
            if result:
                result.monthly_budget = amount
                result.updated_at     = datetime.utcnow()
            else:
                db.add(TeamBudget(channel_id=channel_id, monthly_budget=amount))
            await db.commit()

    async def get_budget(self, channel_id: str) -> int:
        async with AsyncSessionLocal() as db:
            result = await db.get(TeamBudget, channel_id)
            return result.monthly_budget if result else 15000

    # ── Spend summaries ────────────────────────────────────────────────────────

    async def get_spend_summary(
        self, channel_id: str, period: str = "weekly"
    ) -> SpendSummary:
        if period == "weekly":
            since = datetime.utcnow() - timedelta(days=7)
        else:
            now   = datetime.utcnow()
            since = datetime(now.year, now.month, 1)

        async with AsyncSessionLocal() as db:
            orders = (
                await db.execute(
                    select(OrderRecord).where(
                        OrderRecord.channel_id == channel_id,
                        OrderRecord.placed_at  >= since,
                    )
                )
            ).scalars().all()

            total          = sum(o.total_amount for o in orders)
            delivery_total = sum(o.total_amount for o in orders if o.mode == "delivery")
            dineout_total  = sum(o.total_amount for o in orders if o.mode == "dine_out")

            restaurant_freq: dict[str, int] = {}
            for o in orders:
                restaurant_freq[o.restaurant_name] = restaurant_freq.get(o.restaurant_name, 0) + 1
            top_restaurant = max(restaurant_freq, key=restaurant_freq.get) if restaurant_freq else None

            member_rows = (
                await db.execute(
                    select(MemberSpend.member_name, func.sum(MemberSpend.amount))
                    .where(
                        MemberSpend.channel_id == channel_id,
                        MemberSpend.placed_at  >= since,
                    )
                    .group_by(MemberSpend.member_name)
                )
            ).all()
            per_member = {row[0]: row[1] for row in member_rows}

            budget = await self.get_budget(channel_id)

            return SpendSummary(
                period         = period,
                total_spend    = total,
                budget         = budget,
                delivery_spend = delivery_total,
                dineout_spend  = dineout_total,
                session_count  = len(orders),
                top_restaurant = top_restaurant,
                per_member     = per_member,
            )

    async def get_raw_orders(self, channel_id: str, days: int = 30) -> list[OrderRecord]:
        since = datetime.utcnow() - timedelta(days=days)
        async with AsyncSessionLocal() as db:
            result = await db.execute(
                select(OrderRecord).where(
                    OrderRecord.channel_id == channel_id,
                    OrderRecord.placed_at  >= since,
                ).order_by(OrderRecord.placed_at.desc())
            )
            return result.scalars().all()


ledger = LedgerRepository()
