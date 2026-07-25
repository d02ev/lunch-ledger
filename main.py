from __future__ import annotations
import asyncio
import logging
import os
from contextlib import asynccontextmanager

from dotenv import load_dotenv
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from slack_bolt.adapter.socket_mode.async_handler import AsyncSocketModeHandler
from sqlalchemy import text

from app.auth import AuthRequiredError, swiggy_auth
from app.auth.swiggy_auth import SWIGGY_MOCK
from app.bot.handlers import app as slack_app, handler
from app.core.session_manager import session_manager
from app.db import init_db
from app.db.database import engine
from app.db.ledger import ledger
from app.logging_config import configure_logging

load_dotenv()
configure_logging()

logger = logging.getLogger(__name__)

SLACK_APP_TOKEN = os.getenv("SLACK_APP_TOKEN")

_socket_task: asyncio.Task | None = None


# ── Lifespan ───────────────────────────────────────────────────────────────────

@asynccontextmanager
async def lifespan(api: FastAPI):
    global _socket_task

    await init_db()
    logger.info("Database initialised")

    # Hydrate in-memory sessions from DB
    active_sessions = await ledger.load_active_sessions()
    for s in active_sessions:
        session_manager._sessions[s.session_id] = s
    if active_sessions:
        logger.info("Hydrated %d active session(s) from DB", len(active_sessions))

    socket_handler = AsyncSocketModeHandler(slack_app, SLACK_APP_TOKEN)
    _socket_task = asyncio.create_task(socket_handler.start_async())
    logger.info("Slack Socket Mode connected")

    if SWIGGY_MOCK:
        logger.info("Running in MOCK mode — Swiggy MCP calls return fake data")
    elif swiggy_auth.is_authenticated():
        hrs = swiggy_auth.token_expires_in() / 3600
        logger.info("Swiggy MCP authenticated — token expires in %.1fh", hrs)
    else:
        logger.warning("Swiggy MCP not authenticated — visit http://localhost:8000/auth/swiggy/start")

    yield

    _socket_task.cancel()
    logger.info("Slack Socket Mode disconnected")


# ── FastAPI app ────────────────────────────────────────────────────────────────

api = FastAPI(
    title="LunchLedger",
    description="Team Lunch Coordinator + Food Spend Intelligence",
    version="1.0.0",
    lifespan=lifespan,
)


# ── Health ─────────────────────────────────────────────────────────────────────

@api.get("/health")
async def health():
    db_ok = False
    try:
        async with engine.begin() as conn:
            await conn.execute(text("SELECT 1"))
        db_ok = True
    except Exception:
        pass

    socket_ok = _socket_task is not None and not _socket_task.done()

    status = "ok" if (db_ok and socket_ok) else "degraded"
    return JSONResponse(
        status_code=200 if status == "ok" else 503,
        content={
            "status": status,
            "db": db_ok,
            "slack_socket": socket_ok,
            "swiggy_authenticated": swiggy_auth.is_authenticated(),
            "swiggy_token_expires_in_seconds": swiggy_auth.token_expires_in(),
        },
    )


# ── Swiggy OAuth 2.1 + PKCE ────────────────────────────────────────────────────

@api.get("/auth/swiggy/start", include_in_schema=False)
async def auth_start():
    url = swiggy_auth.build_authorize_url()
    return RedirectResponse(url)


@api.get("/auth/swiggy/callback", include_in_schema=False)
async def auth_callback(code: str, state: str):
    try:
        token = await swiggy_auth.handle_callback(code=code, state=state)
        hrs   = swiggy_auth.token_expires_in() / 3600
        return HTMLResponse(
            f"""
            <html><body style="font-family:monospace;padding:2rem">
            <h2>✅ Swiggy MCP authenticated</h2>
            <p>Token stored — expires in <strong>{hrs:.1f} hours</strong>.</p>
            <p>You can close this tab and return to Slack.</p>
            </body></html>
            """
        )
    except ValueError as e:
        return HTMLResponse(
            f"""
            <html><body style="font-family:monospace;padding:2rem">
            <h2>❌ Authentication failed</h2>
            <p>{e}</p>
            <p><a href="/auth/swiggy/start">Try again</a></p>
            </body></html>
            """,
            status_code=400,
        )


@api.post("/auth/swiggy/logout", include_in_schema=False)
async def auth_logout():
    await swiggy_auth.logout()
    return {"status": "logged out"}


# ── Slack fallback ─────────────────────────────────────────────────────────────

@api.post("/slack/events")
async def slack_events(req: Request):
    """Fallback HTTP endpoint — not used in Socket Mode but useful for testing."""
    return await handler.handle(req)


# ── Error handlers ─────────────────────────────────────────────────────────────

@api.exception_handler(AuthRequiredError)
async def auth_required_handler(request: Request, exc: AuthRequiredError):
    return JSONResponse(
        status_code=401,
        content={"error": str(exc), "auth_url": "/auth/swiggy/start"},
    )


@api.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    logger.exception("Unhandled exception on %s %s", request.method, request.url.path)
    return JSONResponse(
        status_code=500,
        content={"error": str(exc)},
    )
