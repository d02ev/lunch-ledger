from __future__ import annotations
import json
import logging
import os
import re
from datetime import date

from langchain.tools import tool
from langchain_openai import ChatOpenAI
from langgraph.prebuilt import create_react_agent
from pydantic import BaseModel
from tenacity import retry, stop_after_attempt, wait_exponential

from app.agent import swiggy_client
from app.models import AggregatedPreference, OrderItem, PlacedOrder

logger = logging.getLogger(__name__)

DEFAULT_LAT = float(os.getenv("DEFAULT_LAT", "12.9716"))
DEFAULT_LNG = float(os.getenv("DEFAULT_LNG", "77.5946"))

GITHUB_TOKEN = os.getenv("GITHUB_TOKEN")
GITHUB_MODELS_URL = "https://models.inference.ai.azure.com"


# ── Tool input schemas ─────────────────────────────────────────────────────────

class CheckDineoutSlotsInput(BaseModel):
    restaurant_id: str
    party_size: int = 4


class BuildDeliveryCartItem(BaseModel):
    item_id: str
    quantity: int


class BuildDeliveryCartInput(BaseModel):
    restaurant_id: str
    items: list[BuildDeliveryCartItem]


# ── Agent output schema ────────────────────────────────────────────────────────

class AgentOutput(BaseModel):
    restaurant_name: str = "Unknown Restaurant"
    restaurant_id: str = "unknown_id"
    reasoning: str = ""
    cart_or_slot: str | None = None
    estimated_total: int = 0


# ── LangChain Tools ────────────────────────────────────────────────────────────

@tool
async def search_delivery_restaurants(query: str) -> str:
    """Search for food delivery restaurants matching a cuisine query."""
    result = await swiggy_client.search_restaurants(
        query=query,
        latitude=DEFAULT_LAT,
        longitude=DEFAULT_LNG,
    )
    return str(result)


@tool
async def search_dineout_restaurants(query: str) -> str:
    """Search for dine-out restaurants matching a cuisine query."""
    result = await swiggy_client.search_dineout_restaurants(
        query=query,
        latitude=DEFAULT_LAT,
        longitude=DEFAULT_LNG,
    )
    return str(result)


@tool
async def get_menu(restaurant_id: str) -> str:
    """Get the menu for a specific restaurant by its ID."""
    result = await swiggy_client.get_restaurant_menu(restaurant_id)
    text = str(result)
    if len(text) > 3000:
        text = text[:3000] + "\n... [menu truncated — showing top items only]"
    return text


@tool(args_schema=CheckDineoutSlotsInput)
async def check_dineout_slots(restaurant_id: str, party_size: int = 4) -> str:
    """Check available dine-out booking slots for a restaurant."""
    result = await swiggy_client.get_available_slots(
        restaurant_id=restaurant_id,
        date=date.today().isoformat(),
        party_size=party_size,
    )
    return str(result)


@tool(args_schema=BuildDeliveryCartInput)
async def build_delivery_cart(restaurant_id: str, items: list[BuildDeliveryCartItem]) -> str:
    """Build a delivery cart for a restaurant with specified items and quantities."""
    cart_items = [{"item_id": i.item_id, "quantity": i.quantity} for i in items]
    result = await swiggy_client.update_food_cart(restaurant_id, cart_items)
    return str(result)


TOOLS = [
    search_delivery_restaurants,
    search_dineout_restaurants,
    get_menu,
    check_dineout_slots,
    build_delivery_cart,
]


# ── Agent singleton ────────────────────────────────────────────────────────────

_agent = None


def _build_llm() -> ChatOpenAI:
    return ChatOpenAI(
        model="gpt-4o-mini",
        temperature=0,
        base_url=GITHUB_MODELS_URL,
        api_key=GITHUB_TOKEN,
    )


def get_agent():
    global _agent
    if _agent is None:
        _agent = create_react_agent(model=_build_llm(), tools=TOOLS)
    return _agent


# ── Output parser ──────────────────────────────────────────────────────────────

def parse_agent_output(text: str) -> AgentOutput:
    """
    Extracts a JSON block from the agent's final message.
    Falls back to safe defaults if parsing fails.
    """
    # Try ```json ... ``` block first
    match = re.search(r"```json\s*(\{.*?\})\s*```", text, re.DOTALL)
    if match:
        raw = match.group(1)
    else:
        # Try bare JSON object anywhere in the text
        match = re.search(r"\{[^{}]*\"restaurant_name\"[^{}]*\}", text, re.DOTALL)
        raw = match.group(0) if match else None

    if raw:
        try:
            data = json.loads(raw)
            return AgentOutput(
                restaurant_name=data.get("restaurant_name", "Unknown Restaurant"),
                restaurant_id=data.get("restaurant_id", "unknown_id"),
                reasoning=data.get("reasoning", text[:300]),
                cart_or_slot=data.get("cart_or_slot"),
                estimated_total=int(data.get("estimated_total", 0)),
            )
        except (json.JSONDecodeError, ValueError) as e:
            logger.warning("Failed to parse agent JSON output: %s", e)

    logger.warning("Agent output did not contain a parseable JSON block; using defaults")
    return AgentOutput(reasoning=text[:300])


# ── Retry wrapper ──────────────────────────────────────────────────────────────

@retry(wait=wait_exponential(multiplier=1, min=2, max=10), stop=stop_after_attempt(3))
async def _invoke_agent(task: str) -> str:
    result = await get_agent().ainvoke({"messages": [{"role": "user", "content": task}]})
    return result["messages"][-1].content


# ── Main Orchestration Entry Point ─────────────────────────────────────────────

async def run_lunch_agent(
    agg: AggregatedPreference,
    session_id: str,
    channel_id: str,
    team_members: list[str],
) -> PlacedOrder:
    """
    Runs the LangGraph ReAct agent with aggregated team preferences.
    Returns a PlacedOrder (dry-run — actual placement is gated by the Slack confirm button).
    """
    constraints = ", ".join(agg.hard_constraints) if agg.hard_constraints else "none"
    top_cuisines = sorted(agg.cuisine_scores.items(), key=lambda x: x[1], reverse=True)
    cuisine_hint = top_cuisines[0][0] if top_cuisines else "any"

    task = f"""
You are a team lunch coordinator. Find the best restaurant for a team and explain your reasoning.

Team preferences:
- Mode: {agg.mode}
- Dietary restrictions (HARD — must satisfy ALL): {constraints}
- Top cuisine preference: {cuisine_hint}
- Budget ceiling per person: ₹{agg.budget_ceiling}
- Team size: {agg.member_count}

Search for {agg.mode} restaurants for "{cuisine_hint}" cuisine.
If mode is "delivery", check the menu and build a sample cart.
If mode is "dine_out", check available slots for today.
Pick the best restaurant that satisfies ALL dietary restrictions and fits the budget.

Return your final answer as a JSON block (and nothing else after it):
```json
{{
  "restaurant_name": "<name>",
  "restaurant_id": "<id>",
  "reasoning": "<2-3 sentence explanation>",
  "cart_or_slot": "<cart_id or slot_id, or null>",
  "estimated_total": <integer total in rupees>
}}
```
"""

    output_text = await _invoke_agent(task)
    parsed = parse_agent_output(output_text)

    per_person = parsed.estimated_total // max(len(team_members), 1)
    per_member = [
        OrderItem(member_name=name, items=[], amount=per_person)
        for name in team_members
    ]

    return PlacedOrder(
        session_id=session_id,
        channel_id=channel_id,
        restaurant_name=parsed.restaurant_name,
        restaurant_id=parsed.restaurant_id,
        mode=agg.mode,
        total_amount=parsed.estimated_total,
        per_member=per_member,
        agent_reasoning=parsed.reasoning,
    )
