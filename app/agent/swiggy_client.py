from __future__ import annotations
import logging
import os
from typing import Any

import httpx
from dotenv import load_dotenv

from app.auth import swiggy_auth, AuthRequiredError

load_dotenv()

logger = logging.getLogger(__name__)

SWIGGY_BASE_URL = os.getenv("SWIGGY_MCP_URL", "https://mcp.swiggy.com")


# ── Generic MCP call ───────────────────────────────────────────────────────────

async def _call(tool: str, params: dict) -> dict[str, Any]:
    """
    Execute a Swiggy MCP tool call.

    Auth: reads a fresh Bearer token from swiggy_auth before every call.
    On 401: raises AuthRequiredError so callers can surface a re-auth prompt.
    """
    token = swiggy_auth.get_bearer_token()   # raises AuthRequiredError if absent/expired

    payload = {
        "jsonrpc": "2.0",
        "method":  "tools/call",
        "params":  {"name": tool, "arguments": params},
        "id":      1,
    }
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type":  "application/json",
    }

    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.post(
            f"{SWIGGY_BASE_URL}/mcp",
            json=payload,
            headers=headers,
        )

    if resp.status_code == 401:
        swiggy_auth._token = None          # invalidate cached token
        swiggy_auth._clear_disk()
        raise AuthRequiredError(
            "Swiggy returned 401 — token may have been revoked. "
            "Visit GET /auth/swiggy/start to re-authenticate."
        )

    resp.raise_for_status()
    result = resp.json()

    # JSON-RPC error envelope
    if "error" in result:
        raise RuntimeError(
            f"Swiggy MCP error [{result['error'].get('code')}]: "
            f"{result['error'].get('message')}"
        )

    return result.get("result", result)


# ── Food MCP tools ─────────────────────────────────────────────────────────────

async def search_restaurants(
    query: str,
    latitude: float,
    longitude: float,
    dietary_filters: list[str] | None = None,
) -> dict:
    return await _call("search_restaurants", {
        "query":           query,
        "latitude":        latitude,
        "longitude":       longitude,
        "dietary_filters": dietary_filters or [],
    })


async def get_restaurant_menu(restaurant_id: str) -> dict:
    return await _call("get_restaurant_menu", {
        "restaurant_id": restaurant_id,
    })


async def update_food_cart(restaurant_id: str, items: list[dict]) -> dict:
    """items: [{"item_id": str, "quantity": int}]"""
    return await _call("update_food_cart", {
        "restaurant_id": restaurant_id,
        "items":         items,
    })


async def place_food_order(cart_id: str, address: str) -> dict:
    return await _call("place_food_order", {
        "cart_id":          cart_id,
        "delivery_address": address,
    })


async def track_food_order(order_id: str) -> dict:
    return await _call("track_food_order", {"order_id": order_id})


# ── Dineout MCP tools ──────────────────────────────────────────────────────────

async def search_dineout_restaurants(
    query: str,
    latitude: float,
    longitude: float,
    dietary_filters: list[str] | None = None,
) -> dict:
    return await _call("search_restaurants_dineout", {
        "query":           query,
        "latitude":        latitude,
        "longitude":       longitude,
        "dietary_filters": dietary_filters or [],
    })


async def get_available_slots(
    restaurant_id: str,
    date: str,
    party_size: int,
) -> dict:
    """date: YYYY-MM-DD"""
    return await _call("get_available_slots", {
        "restaurant_id": restaurant_id,
        "date":          date,
        "party_size":    party_size,
    })


async def book_table(
    restaurant_id: str,
    slot_id: str,
    party_size: int,
    user_name: str,
) -> dict:
    return await _call("book_table", {
        "restaurant_id": restaurant_id,
        "slot_id":       slot_id,
        "party_size":    party_size,
        "user_name":     user_name,
    })