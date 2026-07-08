from __future__ import annotations
import pytest

from app.core.preference_aggregator import aggregate, format_for_agent
from app.models import MemberPreference


def make_pref(member_id: str, name: str, dietary=None, cuisine=None, budget=400, mode="no_preference"):
    return MemberPreference(
        member_id=member_id, member_name=name,
        dietary=dietary or [], cuisine=cuisine or [],
        budget=budget, mode=mode,
    )


class TestAggregate:
    def test_dietary_union(self):
        prefs = {
            "A": make_pref("A", "Alice", dietary=["vegetarian"]),
            "B": make_pref("B", "Bob",   dietary=["no_nuts"]),
            "C": make_pref("C", "Carol", dietary=[]),
        }
        result = aggregate(prefs)
        assert set(result.hard_constraints) == {"vegetarian", "no_nuts"}

    def test_dietary_none_excluded(self):
        prefs = {"A": make_pref("A", "Alice", dietary=["none"])}
        result = aggregate(prefs)
        assert result.hard_constraints == []

    def test_budget_is_median_not_mean(self):
        prefs = {
            "A": make_pref("A", "Alice", budget=200),
            "B": make_pref("B", "Bob",   budget=400),
            "C": make_pref("C", "Carol", budget=1000),
        }
        result = aggregate(prefs)
        assert result.budget_ceiling == 400  # median, not 533 (mean)

    def test_cuisine_scoring(self):
        prefs = {
            "A": make_pref("A", "Alice", cuisine=["indian", "chinese"]),
            "B": make_pref("B", "Bob",   cuisine=["indian"]),
            "C": make_pref("C", "Carol", cuisine=["chinese"]),
        }
        result = aggregate(prefs)
        assert result.cuisine_scores["indian"] == 2
        assert result.cuisine_scores["chinese"] == 2

    def test_cuisine_any_excluded(self):
        prefs = {"A": make_pref("A", "Alice", cuisine=["any"])}
        result = aggregate(prefs)
        assert "any" not in result.cuisine_scores

    def test_mode_majority_delivery(self):
        prefs = {
            "A": make_pref("A", "Alice", mode="delivery"),
            "B": make_pref("B", "Bob",   mode="delivery"),
            "C": make_pref("C", "Carol", mode="dine_out"),
        }
        result = aggregate(prefs)
        assert result.mode == "delivery"

    def test_mode_majority_dineout(self):
        prefs = {
            "A": make_pref("A", "Alice", mode="dine_out"),
            "B": make_pref("B", "Bob",   mode="dine_out"),
            "C": make_pref("C", "Carol", mode="delivery"),
        }
        result = aggregate(prefs)
        assert result.mode == "dine_out"

    def test_mode_tie_defaults_to_delivery(self):
        """Tie-break: delivery wins when votes are equal or all abstain."""
        prefs = {
            "A": make_pref("A", "Alice", mode="no_preference"),
            "B": make_pref("B", "Bob",   mode="no_preference"),
        }
        result = aggregate(prefs)
        assert result.mode == "delivery"

    def test_member_count(self, sample_prefs):
        result = aggregate(sample_prefs)
        assert result.member_count == 3


class TestFormatForAgent:
    def test_returns_string(self, sample_prefs):
        agg = aggregate(sample_prefs)
        text = format_for_agent(agg)
        assert isinstance(text, str)
        assert "vegetarian" in text
        assert "no_nuts" in text
