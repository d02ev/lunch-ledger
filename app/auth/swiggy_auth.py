from __future__ import annotations
import base64
import hashlib
import json
import logging
import os
import secrets
import time
from dataclasses import asdict, dataclass
from pathlib import Path

import httpx
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)

SWIGGY_BASE_URL  = os.getenv("SWIGGY_MCP_URL", "https://mcp.swiggy.com")
CLIENT_ID        = os.getenv("SWIGGY_CLIENT_ID", "")
REDIRECT_URI     = os.getenv("SWIGGY_REDIRECT_URI", "http://localhost:8000/auth/swiggy/callback")
TOKEN_PATH       = Path(os.getenv("SWIGGY_TOKEN_PATH", "./data/swiggy_token.json"))
SCOPE            = "mcp:tools"
TOKEN_EXPIRY_BUFFER_SECS = 60   # treat token as expired this many seconds early
SWIGGY_MOCK      = os.getenv("SWIGGY_MOCK", "false").lower() in ("true", "1", "yes")


class AuthRequiredError(Exception):
    """Raised when a Swiggy MCP call is attempted without a valid token."""


# ── Token dataclass ────────────────────────────────────────────────────────────

@dataclass
class SwiggyToken:
    access_token: str
    expires_at: float   # Unix timestamp
    scope: str


# ── Auth manager ───────────────────────────────────────────────────────────────

class SwiggyAuthManager:
    """
    Manages the full OAuth 2.1 + PKCE flow for Swiggy MCP.

    Usage (one-time setup per token lifetime):
        1. GET /auth/swiggy/start   → browser opens Swiggy consent UI
        2. User logs in via phone + OTP
        3. Swiggy redirects to /auth/swiggy/callback?code=...
        4. Token stored to disk — valid for 5 days

    All MCP calls then use get_bearer_token() which reads from memory / disk.
    On expiry, step 1–3 must be repeated (no refresh token in v1.0).
    """

    def __init__(self) -> None:
        self._token: SwiggyToken | None = None
        self._pending_verifier: str | None = None
        self._pending_state: str | None = None
        self._load_from_disk()

    # ── PKCE helpers ──────────────────────────────────────────────────────────

    @staticmethod
    def _pkce_pair() -> tuple[str, str]:
        """Return (code_verifier, code_challenge) using S256 method."""
        verifier  = secrets.token_urlsafe(32)
        digest    = hashlib.sha256(verifier.encode()).digest()
        challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
        return verifier, challenge

    # ── Step 1: Build authorize URL ───────────────────────────────────────────

    def build_authorize_url(self) -> str:
        """
        Generate a fresh PKCE verifier + challenge, store the verifier in memory,
        and return the full /auth/authorize URL to redirect the user to.
        """
        if not CLIENT_ID:
            raise ValueError(
                "SWIGGY_CLIENT_ID is not set. Add it to your .env file."
            )
        verifier, challenge = self._pkce_pair()
        state = secrets.token_urlsafe(16)

        self._pending_verifier = verifier
        self._pending_state    = state

        params = "&".join([
            "response_type=code",
            f"client_id={CLIENT_ID}",
            f"redirect_uri={REDIRECT_URI}",
            f"code_challenge={challenge}",
            "code_challenge_method=S256",
            f"state={state}",
            f"scope={SCOPE}",
        ])
        url = f"{SWIGGY_BASE_URL}/auth/authorize?{params}"
        logger.info("Built authorize URL (state=%s)", state)
        return url

    # ── Step 2: Exchange code → token ─────────────────────────────────────────

    async def handle_callback(self, code: str, state: str) -> SwiggyToken:
        """
        Exchange the authorization code received at the redirect_uri for an
        access token. Validates the state parameter and uses the stored verifier.
        """
        if state != self._pending_state:
            raise ValueError(
                f"State mismatch — expected {self._pending_state!r}, got {state!r}. "
                "Possible CSRF attack or stale flow."
            )
        if not self._pending_verifier:
            raise AuthRequiredError(
                "No PKCE verifier in memory. "
                "Start a fresh flow via GET /auth/swiggy/start."
            )

        async with httpx.AsyncClient() as client:
            resp = await client.post(
                f"{SWIGGY_BASE_URL}/auth/token",
                json={
                    "grant_type":    "authorization_code",
                    "code":          code,
                    "code_verifier": self._pending_verifier,
                    "client_id":     CLIENT_ID,
                    "redirect_uri":  REDIRECT_URI,
                },
                timeout=15,
            )
            resp.raise_for_status()
            data = resp.json()

        # Consume the one-time verifier
        self._pending_verifier = None
        self._pending_state    = None

        token = SwiggyToken(
            access_token=data["access_token"],
            expires_at=time.time() + data["expires_in"],
            scope=data.get("scope", SCOPE),
        )
        self._token = token
        self._save_to_disk()

        logger.info(
            "Token obtained — expires in %.0f hours",
            data["expires_in"] / 3600,
        )
        return token

    # ── Token access ──────────────────────────────────────────────────────────

    def get_bearer_token(self) -> str:
        """
        Return a valid Bearer token string.
        Raises AuthRequiredError if no token exists or it has expired.
        """
        if SWIGGY_MOCK:
            return "mock_token_for_demo"
        token = self._token
        if token is None:
            raise AuthRequiredError(
                "Not authenticated with Swiggy MCP. "
                "Visit GET /auth/swiggy/start to log in."
            )
        if time.time() >= token.expires_at - TOKEN_EXPIRY_BUFFER_SECS:
            self._token = None
            self._clear_disk()
            raise AuthRequiredError(
                "Swiggy access token has expired. "
                "Visit GET /auth/swiggy/start to re-authenticate."
            )
        return token.access_token

    def is_authenticated(self) -> bool:
        try:
            self.get_bearer_token()
            return True
        except AuthRequiredError:
            return False

    def token_expires_in(self) -> int:
        """Returns seconds until token expiry, or 0 if expired/absent."""
        if SWIGGY_MOCK:
            return 86400 * 5  # 5 days
        if not self._token:
            return 0
        remaining = self._token.expires_at - time.time()
        return max(0, int(remaining))

    # ── Logout ────────────────────────────────────────────────────────────────

    async def logout(self) -> None:
        """Revoke the current token server-side and clear local storage."""
        if self._token:
            try:
                async with httpx.AsyncClient() as client:
                    await client.post(
                        f"{SWIGGY_BASE_URL}/auth/logout",
                        headers={"Authorization": f"Bearer {self._token.access_token}"},
                        timeout=10,
                    )
            except Exception as e:
                logger.warning("Server-side logout failed (token cleared locally): %s", e)
        self._token = None
        self._clear_disk()
        logger.info("Logged out from Swiggy MCP")

    # ── Persistence ───────────────────────────────────────────────────────────

    def _save_to_disk(self) -> None:
        """
        Persist token to disk so it survives server restarts.
        Never log the token value itself.
        """
        if self._token:
            TOKEN_PATH.parent.mkdir(parents=True, exist_ok=True)
            TOKEN_PATH.write_text(json.dumps(asdict(self._token)))

    def _load_from_disk(self) -> None:
        if not TOKEN_PATH.exists():
            return
        try:
            data = json.loads(TOKEN_PATH.read_text())
            token = SwiggyToken(**data)
            # Don't load if already expired
            if time.time() < token.expires_at - TOKEN_EXPIRY_BUFFER_SECS:
                self._token = token
                logger.info(
                    "Loaded existing Swiggy token from disk — expires in %.1f hours",
                    self.token_expires_in() / 3600,
                )
            else:
                logger.info("Stored Swiggy token is expired — re-auth required")
                self._clear_disk()
        except Exception as e:
            logger.warning("Could not load Swiggy token from disk: %s", e)

    def _clear_disk(self) -> None:
        if TOKEN_PATH.exists():
            TOKEN_PATH.unlink()


# ── Singleton ──────────────────────────────────────────────────────────────────
swiggy_auth = SwiggyAuthManager()