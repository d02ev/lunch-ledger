from __future__ import annotations
import asyncio
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse, HTMLResponse
from slack_bolt.adapter.socket_mode.async_handler import AsyncSocketModeHandler
from dotenv import load_dotenv

from app.db import init_db
from app.bot.handlers import app as slack_app, handler
from app.auth import swiggy_auth, AuthRequiredError

load_dotenv()

SLACK_APP_TOKEN = os.getenv("SLACK_APP_TOKEN")


# ── Lifespan: DB init + Socket Mode startup ────────────────────────────────────

@asynccontextmanager
async def lifespan(api: FastAPI):
    await init_db()
    print("✅ Database initialised")

    socket_handler = AsyncSocketModeHandler(slack_app, SLACK_APP_TOKEN)
    task = asyncio.create_task(socket_handler.start_async())
    print("✅ Slack Socket Mode connected")

    if swiggy_auth.is_authenticated():
        hrs = swiggy_auth.token_expires_in() / 3600
        print(f"✅ Swiggy MCP authenticated — token expires in {hrs:.1f}h")
    else:
        print("⚠️  Swiggy MCP not authenticated — visit http://localhost:8000/auth/swiggy/start")

    yield

    task.cancel()
    print("🔌 Slack Socket Mode disconnected")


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
    return {
        "status": "ok",
        "service": "LunchLedger",
        "swiggy_authenticated": swiggy_auth.is_authenticated(),
        "swiggy_token_expires_in_seconds": swiggy_auth.token_expires_in(),
    }


# ── Swiggy OAuth 2.1 + PKCE ────────────────────────────────────────────────────

@api.get("/auth/swiggy/start", include_in_schema=False)
async def auth_start():
    """
    Step 1 — Open this in a browser to begin the Swiggy OAuth flow.
    Redirects to Swiggy's consent UI where you log in via phone + OTP.
    """
    url = swiggy_auth.build_authorize_url()
    return RedirectResponse(url)


@api.get("/auth/swiggy/callback", include_in_schema=False)
async def auth_callback(code: str, state: str):
    """
    Step 2 — Swiggy redirects here after the user authenticates.
    Exchanges the authorization code for an access token.
    """
    try:
        token = await swiggy_auth.handle_callback(code=code, state=state)
        hrs   = token.expires_at and swiggy_auth.token_expires_in() / 3600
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
    """Revoke the current Swiggy token and clear local storage."""
    await swiggy_auth.logout()
    return {"status": "logged out"}


# ── Slack fallback ─────────────────────────────────────────────────────────────

@api.post("/slack/events")
async def slack_events(req: Request):
    """Fallback HTTP endpoint — not used in Socket Mode but useful for testing."""
    return await handler.handle(req)


# ── Global error handler ───────────────────────────────────────────────────────

@api.exception_handler(AuthRequiredError)
async def auth_required_handler(request: Request, exc: AuthRequiredError):
    return JSONResponse(
        status_code=401,
        content={"error": str(exc), "auth_url": "/auth/swiggy/start"},
    )


@api.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    return JSONResponse(
        status_code=500,
        content={"error": str(exc)},
    )