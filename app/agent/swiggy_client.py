from __future__ import annotations
import logging
import os
import random
from typing import Any

import httpx
from dotenv import load_dotenv

from app.auth import swiggy_auth, AuthRequiredError

load_dotenv()

logger = logging.getLogger(__name__)

SWIGGY_BASE_URL = os.getenv("SWIGGY_MCP_URL", "https://mcp.swiggy.com")
SWIGGY_MOCK = os.getenv("SWIGGY_MOCK", "false").lower() in ("true", "1", "yes")


# ── Mock responses ────────────────────────────────────────────────────────────

MOCK_RESTAURANTS = [
    {
        "id": "rest_001", "name": "Meghana Foods", "cuisines": ["Indian", "Biryani"],
        "rating": 4.5, "price_for_two": 800, "delivery_time": "30-40 min",
        "dietary": ["vegetarian", "vegan", "halal"],
    },
    {
        "id": "rest_002", "name": "Empire Restaurant", "cuisines": ["South Indian", "Chinese"],
        "rating": 4.3, "price_for_two": 600, "delivery_time": "25-35 min",
        "dietary": ["vegetarian", "halal"],
    },
    {
        "id": "rest_003", "name": "Truffles", "cuisines": ["Italian", "Continental"],
        "rating": 4.4, "price_for_two": 900, "delivery_time": "35-45 min",
        "dietary": ["vegetarian"],
    },
    {
        "id": "rest_004", "name": "Beijing Bites", "cuisines": ["Chinese", "Thai"],
        "rating": 4.2, "price_for_two": 700, "delivery_time": "25-30 min",
        "dietary": ["vegetarian", "vegan", "no_nuts", "halal"],
    },
    {
        "id": "rest_005", "name": "Taaza Thindi", "cuisines": ["South Indian"],
        "rating": 4.1, "price_for_two": 400, "delivery_time": "20-25 min",
        "dietary": ["vegetarian", "vegan", "no_nuts"],
    },
]

MOCK_MENUS = {
    "rest_001": {
        "restaurant_id": "rest_001",
        "restaurant_name": "Meghana Foods",
        "items": [
            {"item_id": "item_001", "name": "Veg Biryani", "price": 220, "dietary": ["vegetarian", "no_nuts"], "description": "Fragrant rice with mixed vegetables"},
            {"item_id": "item_002", "name": "Paneer Butter Masala", "price": 280, "dietary": ["vegetarian", "no_nuts"], "description": "Creamy tomato curry with paneer"},
            {"item_id": "item_003", "name": "Chicken Biryani", "price": 300, "dietary": ["halal"], "description": "Hyderabadi style chicken biryani"},
            {"item_id": "item_004", "name": "Dal Fry", "price": 160, "dietary": ["vegetarian", "vegan", "no_nuts", "halal"], "description": "Tempered yellow lentils"},
            {"item_id": "item_005", "name": "Butter Naan", "price": 60, "dietary": ["vegetarian"], "description": "Soft leavened bread"},
            {"item_id": "item_006", "name": "Gulab Jamun", "price": 80, "dietary": ["vegetarian"], "description": "Deep-fried milk dumplings in sugar syrup"},
        ],
    },
    "rest_004": {
        "restaurant_id": "rest_004",
        "restaurant_name": "Beijing Bites",
        "items": [
            {"item_id": "item_101", "name": "Veg Hakka Noodles", "price": 180, "dietary": ["vegetarian", "vegan", "no_nuts"], "description": "Stir-fried noodles with vegetables"},
            {"item_id": "item_102", "name": "Manchurian Dry", "price": 200, "dietary": ["vegetarian", "vegan", "no_nuts"], "description": "Crispy veg balls in tangy sauce"},
            {"item_id": "item_103", "name": "Chilli Paneer", "price": 240, "dietary": ["vegetarian", "no_nuts"], "description": "Spicy paneer with bell peppers"},
            {"item_id": "item_104", "name": "Veg Fried Rice", "price": 170, "dietary": ["vegetarian", "vegan", "no_nuts"], "description": "Wok-fried rice with mixed vegetables"},
            {"item_id": "item_105", "name": "Hot and Sour Soup", "price": 120, "dietary": ["vegetarian", "vegan", "no_nuts"], "description": "Tangy and spicy vegetable soup"},
        ],
    },
}

MOCK_DINEOUT_RESTAURANTS = [
    {
        "id": "rest_d01", "name": "Cubbon Pavilion", "cuisines": ["Continental", "Indian"],
        "rating": 4.6, "price_for_two": 2000, "location": "MG Road",
        "dietary": ["vegetarian", "vegan", "gluten_free"],
    },
    {
        "id": "rest_d02", "name": "Olive Beach", "cuisines": ["Italian", "Mediterranean"],
        "rating": 4.5, "price_for_two": 1800, "location": "Ashok Nagar",
        "dietary": ["vegetarian", "gluten_free"],
    },
]

MOCK_SLOTS = [
    {"slot_id": "slot_001", "time": "12:30 PM", "available": True},
    {"slot_id": "slot_002", "time": "01:00 PM", "available": True},
    {"slot_id": "slot_003", "time": "01:30 PM", "available": False},
    {"slot_id": "slot_004", "time": "02:00 PM", "available": True},
]


def _mock_response(tool: str, params: dict) -> dict[str, Any]:
    """Return realistic mock data for each Swiggy MCP tool."""
    logger.info("[MOCK] Intercepted tool=%s params=%s", tool, params)

    if tool == "search_restaurants":
        query = params.get("query", "").lower()
        filters = params.get("dietary_filters", [])
        matches = MOCK_RESTAURANTS
        if query and query not in ("any", ""):
            matches = [r for r in matches if query in " ".join(r["cuisines"]).lower()]
        if filters:
            matches = [r for r in matches if all(f in r.get("dietary", []) for f in filters)]
        if not matches:
            matches = MOCK_RESTAURANTS[:2]
        return {"restaurants": matches, "total": len(matches)}

    if tool == "search_restaurants_dineout":
        return {"restaurants": MOCK_DINEOUT_RESTAURANTS, "total": len(MOCK_DINEOUT_RESTAURANTS)}

    if tool == "get_restaurant_menu":
        rid = params.get("restaurant_id", "")
        return MOCK_MENUS.get(rid, MOCK_MENUS["rest_001"])

    if tool == "update_food_cart":
        cart_id = f"cart_{random.randint(1000, 9999)}"
        total = sum(random.randint(150, 300) for _ in params.get("items", []))
        return {"cart_id": cart_id, "total": total, "status": "created"}

    if tool == "get_available_slots":
        return {"slots": MOCK_SLOTS, "restaurant_id": params.get("restaurant_id")}

    if tool == "book_table":
        return {
            "booking_id": f"bk_{random.randint(10000, 99999)}",
            "status": "confirmed",
            "restaurant_id": params.get("restaurant_id"),
            "slot_id": params.get("slot_id"),
            "party_size": params.get("party_size"),
        }

    if tool == "place_food_order":
        return {
            "order_id": f"ord_{random.randint(10000, 99999)}",
            "status": "placed",
            "estimated_delivery": "30-40 min",
        }

    if tool == "track_food_order":
        return {"order_id": params.get("order_id"), "status": "preparing", "eta": "25 min"}

    return {"result": "mock_ok"}


# ── Generic MCP call ───────────────────────────────────────────────────────────

async def _call(tool: str, params: dict) -> dict[str, Any]:
    """
    Execute a Swiggy MCP tool call.

    Auth: reads a fresh Bearer token from swiggy_auth before every call.
    On 401: raises AuthRequiredError so callers can surface a re-auth prompt.
    """
    if SWIGGY_MOCK:
        return _mock_response(tool, params)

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