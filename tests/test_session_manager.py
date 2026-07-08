from __future__ import annotations
from datetime import datetime, timedelta

import pytest

from app.core.session_manager import SessionManager
from app.models import MemberPreference


def make_pref(member_id="U001", name="Alice"):
    return MemberPreference(
        member_id=member_id, member_name=name,
        dietary=[], cuisine=[], budget=400, mode="no_preference",
    )


class TestSessionLifecycle:
    def test_create_and_get(self, fresh_session_manager: SessionManager):
        sm = fresh_session_manager
        session = sm.create(channel_id="C001", created_by="U001")
        assert session.status == "open"
        assert sm.get(session.session_id) is session

    def test_get_active_for_channel(self, fresh_session_manager: SessionManager):
        sm = fresh_session_manager
        s = sm.create(channel_id="C001", created_by="U001")
        assert sm.get_active_for_channel("C001") is s
        assert sm.get_active_for_channel("C999") is None

    def test_cancel(self, fresh_session_manager: SessionManager):
        sm = fresh_session_manager
        s = sm.create(channel_id="C001", created_by="U001")
        sm.cancel(s.session_id)
        assert sm.get_active_for_channel("C001") is None

    def test_mark_processing_hides_from_active(self, fresh_session_manager: SessionManager):
        sm = fresh_session_manager
        s = sm.create(channel_id="C001", created_by="U001")
        sm.mark_processing(s.session_id)
        assert sm.get_active_for_channel("C001") is None

    def test_expired_session_not_returned(self, fresh_session_manager: SessionManager):
        sm = fresh_session_manager
        s = sm.create(channel_id="C001", created_by="U001")
        s.expires_at = datetime.utcnow() - timedelta(seconds=1)
        assert sm.get_active_for_channel("C001") is None

    def test_time_remaining(self, fresh_session_manager: SessionManager):
        sm = fresh_session_manager
        s = sm.create(channel_id="C001", created_by="U001")
        assert sm.time_remaining(s.session_id) > 0

    def test_time_remaining_expired(self, fresh_session_manager: SessionManager):
        sm = fresh_session_manager
        s = sm.create(channel_id="C001", created_by="U001")
        s.expires_at = datetime.utcnow() - timedelta(seconds=1)
        assert sm.time_remaining(s.session_id) == 0


class TestPreferences:
    def test_add_preference(self, fresh_session_manager: SessionManager):
        sm = fresh_session_manager
        s = sm.create(channel_id="C001", created_by="U001")
        assert sm.add_preference(s.session_id, make_pref()) is True
        assert "U001" in s.preferences

    def test_add_preference_expired_returns_false(self, fresh_session_manager: SessionManager):
        sm = fresh_session_manager
        s = sm.create(channel_id="C001", created_by="U001")
        s.expires_at = datetime.utcnow() - timedelta(seconds=1)
        assert sm.add_preference(s.session_id, make_pref()) is False

    def test_add_preference_cancelled_returns_false(self, fresh_session_manager: SessionManager):
        sm = fresh_session_manager
        s = sm.create(channel_id="C001", created_by="U001")
        sm.cancel(s.session_id)
        assert sm.add_preference(s.session_id, make_pref()) is False

    def test_members_joined(self, fresh_session_manager: SessionManager):
        sm = fresh_session_manager
        s = sm.create(channel_id="C001", created_by="U001")
        sm.add_preference(s.session_id, make_pref("U001", "Alice"))
        sm.add_preference(s.session_id, make_pref("U002", "Bob"))
        names = sm.members_joined(s.session_id)
        assert set(names) == {"Alice", "Bob"}


class TestConcurrencyLock:
    def test_same_channel_returns_same_lock(self, fresh_session_manager: SessionManager):
        sm = fresh_session_manager
        lock1 = sm.get_channel_lock("C001")
        lock2 = sm.get_channel_lock("C001")
        assert lock1 is lock2

    def test_different_channels_different_locks(self, fresh_session_manager: SessionManager):
        sm = fresh_session_manager
        assert sm.get_channel_lock("C001") is not sm.get_channel_lock("C002")
