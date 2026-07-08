from __future__ import annotations
import pytest

from app.agent.lunch_agent import parse_agent_output


class TestParseAgentOutput:
    def test_clean_json_block(self):
        text = """
I found a great restaurant for you!

```json
{
  "restaurant_name": "Spice Garden",
  "restaurant_id": "rest_123",
  "reasoning": "Great vegetarian options and fits the budget.",
  "cart_or_slot": "cart_abc",
  "estimated_total": 1200
}
```
"""
        result = parse_agent_output(text)
        assert result.restaurant_name == "Spice Garden"
        assert result.restaurant_id == "rest_123"
        assert result.estimated_total == 1200
        assert result.cart_or_slot == "cart_abc"

    def test_json_with_colons_in_reasoning(self):
        text = """```json
{
  "restaurant_name": "The Grand",
  "restaurant_id": "rest_456",
  "reasoning": "Top pick: great reviews, vegetarian-friendly: confirmed.",
  "cart_or_slot": null,
  "estimated_total": 800
}
```"""
        result = parse_agent_output(text)
        assert result.restaurant_name == "The Grand"
        assert "top pick" in result.reasoning.lower()

    def test_missing_fields_use_defaults(self):
        text = '```json\n{"restaurant_name": "Cafe Blue"}\n```'
        result = parse_agent_output(text)
        assert result.restaurant_name == "Cafe Blue"
        assert result.restaurant_id == "unknown_id"
        assert result.estimated_total == 0

    def test_malformed_json_returns_defaults(self):
        text = "I recommend Spice Garden. It is great."
        result = parse_agent_output(text)
        assert result.restaurant_name == "Unknown Restaurant"
        assert result.estimated_total == 0
        assert "Spice Garden" in result.reasoning  # reasoning gets raw text fallback

    def test_invalid_json_in_block_returns_defaults(self):
        text = "```json\n{not valid json\n```"
        result = parse_agent_output(text)
        assert result.restaurant_name == "Unknown Restaurant"

    def test_estimated_total_zero_on_missing(self):
        text = '```json\n{"restaurant_name": "X", "restaurant_id": "y"}\n```'
        result = parse_agent_output(text)
        assert result.estimated_total == 0
