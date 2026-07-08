# 🧾 LunchLedger

> **Team Lunch Coordinator + Food Spend Intelligence**
> A Slack bot that coordinates team lunch orders across Swiggy's Food and Dineout MCPs —
> and tracks every rupee spent, so your team always knows where the food budget goes.

---

## The Problem

Office teams waste 10–15 minutes every day debating where to order lunch. And nobody tracks
how much the team actually spends on food until the month-end bill arrives.

LunchLedger solves both — in Slack, where the conversation already happens.

---

## Demo Flow

```
/lunch start
→ Bot opens a session with a "Join & Set Preferences" button

[Alice, Bob, Charlie each click the button and fill a modal]
→ Dietary restrictions, cuisine preference, budget, delivery vs dine-out

/lunch go
→ LangGraph ReAct agent aggregates preferences
→ Routes to Food MCP (delivery) or Dineout MCP (dine-in) based on majority vote
→ Applies hard dietary constraints, scores cuisine preferences, enforces budget ceiling
→ Posts: restaurant pick + reasoning + per-person cost breakdown + Confirm button

[Team clicks Confirm]
→ Order logged to SQLite ledger

/lunch report monthly
→ Total spend vs budget, delivery/dine-out split, top restaurant, per-person breakdown
→ AI-generated insight: "You're on track but spending 40% more on Fridays..."
```

---

## Architecture

```
Slack (Bolt + Socket Mode)
         │
    FastAPI app
    ┌────┴────────────────────┐
Session Manager          SQLite Ledger
(in-memory)              (aiosqlite)
    │                         │
Preference               Spend Reports
Aggregator               + Budget Tracking
    │                         │
LangGraph Agent ──────────────┘
  ┌──────┴──────┐
Food MCP    Dineout MCP     GitHub Models
(delivery)  (dine-in)       gpt-4o-mini
                            (agent + insights)
         │
    Swiggy Auth
  OAuth 2.1 + PKCE
  (token persisted
   to disk)
```

### Key Design Decisions

| Decision | Rationale |
|---|---|
| Socket Mode | Zero infrastructure overhead — no public URL, no inbound webhook needed |
| OAuth 2.1 + PKCE | Swiggy MCP requirement; token persisted to disk, survives restarts |
| Token stored to disk | 5-day lifetime — persists across `uv run` and Docker restarts |
| SQLite + aiosqlite | No DB server needed; persists across restarts via Docker volume |
| uv | Fast, deterministic installs; single tool for env + package management |
| GitHub Models (free tier) | Single `GITHUB_TOKEN` covers all LLM calls — agent and insights |
| `gpt-4o-mini` for everything | Best tool-calling support on GitHub Models; well within free-tier rate limits |
| Dietary = hard constraint | Union of all restrictions — any violation disqualifies a restaurant |
| Budget = median | Protects against outliers pulling the ceiling too high or low |
| Mode = majority vote | Democratic; agent explains the tiebreak in its reasoning |

---

## Setup

### 1. Install uv

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

uv is the package and environment manager for this project. It replaces pip and venv.

### 2. Create a Slack App

1. Go to [api.slack.com/apps](https://api.slack.com/apps) → **Create New App** → **From scratch**
2. Under **Socket Mode** → Enable → Generate an App-Level Token (`xapp-...`) with `connections:write` scope
3. Under **OAuth & Permissions** → Add Bot Token Scopes:
   `commands`, `chat:write`, `chat:write.public`, `channels:read`, `groups:read`, `im:write`, `views:open`
4. Under **Slash Commands** → Add `/lunch`
5. Under **Interactivity & Shortcuts** → Enable (required for modals and buttons)
6. Install to workspace → copy Bot Token (`xoxb-...`)
7. Invite the bot to your channel: `/invite @LunchLedger`

> **No redirect URI needed for Slack.** Socket Mode uses an outbound WebSocket —
> your server connects to Slack, not the other way around.

### 3. Apply for Swiggy MCP Access

Apply at [mcp.swiggy.com/builders/access](https://mcp.swiggy.com/builders/access/) with:

| Field | Value |
|---|---|
| Redirect URI | `http://localhost:8000/auth/swiggy/callback` |
| Scopes | `mcp:tools` |
| Servers | Food, Dineout |
| Use case | Slack bot for team lunch coordination + spend tracking |

Swiggy will issue a `client_id` once approved.

### 4. Get a GitHub Token

Go to [github.com/settings/tokens](https://github.com/settings/tokens) → Generate a classic token.
No special scopes needed — GitHub Models only requires a valid token.

This single token covers **all LLM calls** (agent orchestration + spend insights).

### 5. Configure environment

```bash
cp .env.example .env
```

Fill in the required variables:

```bash
SLACK_BOT_TOKEN=xoxb-...
SLACK_APP_TOKEN=xapp-...
SWIGGY_CLIENT_ID=...               # from Swiggy access approval
SWIGGY_REDIRECT_URI=http://localhost:8000/auth/swiggy/callback
GITHUB_TOKEN=ghp_...
```

Everything else has a working default and can be left as-is for the demo.

### 6. Run

```bash
# Option A — Local with uv (recommended during development)
uv sync
uv run uvicorn main:api --reload

# Option B — Docker
docker compose up --build
```

### 7. Authenticate with Swiggy MCP (one-time)

On first run you'll see:

```
⚠️  Swiggy MCP not authenticated — visit http://localhost:8000/auth/swiggy/start
```

Open that URL in a browser → log in with your Swiggy phone number + OTP →
browser returns to a confirmation page. The token is stored to `./data/swiggy_token.json`
and lasts **5 days**. On the next restart the server loads it automatically:

```
✅ Swiggy MCP authenticated — token expires in 119.8h
```

When it expires, repeat this step.

---

## Health Check

```
GET http://localhost:8000/health
```

```json
{
  "status": "ok",
  "db": true,
  "slack_socket": true,
  "swiggy_authenticated": true,
  "swiggy_token_expires_in_seconds": 431820
}
```

`status` is `"ok"` when both `db` and `slack_socket` are `true`; `"degraded"` (HTTP 503) otherwise.
Use this to confirm the Swiggy token is valid before running a session.

---

## Auth Endpoints

| Endpoint | Method | Description |
|---|---|---|
| `/auth/swiggy/start` | `GET` | Opens Swiggy consent UI (phone + OTP) |
| `/auth/swiggy/callback` | `GET` | Receives code, exchanges for token, confirms in browser |
| `/auth/swiggy/logout` | `POST` | Revokes token server-side + clears local file |

---

## Environment Variables

### Required

| Variable | Where to get it |
|---|---|
| `SLACK_BOT_TOKEN` | Slack App → OAuth & Permissions → Bot User OAuth Token (`xoxb-...`) |
| `SLACK_APP_TOKEN` | Slack App → Basic Information → App-Level Tokens (`xapp-...`) |
| `SWIGGY_CLIENT_ID` | Issued by Swiggy after access approval |
| `SWIGGY_REDIRECT_URI` | `http://localhost:8000/auth/swiggy/callback` (must match registered value) |
| `GITHUB_TOKEN` | [github.com/settings/tokens](https://github.com/settings/tokens) |

### Optional (have sensible defaults)

| Variable | Default | Notes |
|---|---|---|
| `SWIGGY_MCP_URL` | `https://mcp.swiggy.com` | Override if Swiggy changes their base URL |
| `SWIGGY_TOKEN_PATH` | `./data/swiggy_token.json` | Where the OAuth token is persisted |
| `DATABASE_URL` | `sqlite+aiosqlite:///./data/lunchleger.db` | SQLite file path |
| `SESSION_TIMEOUT_MINUTES` | `15` | How long a session waits for preferences |
| `DEFAULT_MONTHLY_BUDGET` | `15000` | Default team budget in ₹ |
| `DEFAULT_LAT` | `12.9716` | Restaurant search latitude (Bangalore) |
| `DEFAULT_LNG` | `77.5946` | Restaurant search longitude (Bangalore) |
| `LOG_LEVEL` | `INFO` | Logging verbosity: `DEBUG`, `INFO`, `WARNING`, `ERROR` |

---

## Slash Commands

| Command | Description |
|---|---|
| `/lunch start` | Open a new team lunch session |
| `/lunch go` | Trigger the agent immediately (skip the timeout) |
| `/lunch status` | See who has joined and how much time is left |
| `/lunch cancel` | Cancel the active session |
| `/lunch report` | Weekly spend summary |
| `/lunch report monthly` | Monthly spend summary |
| `/lunch budget set 15000` | Set the monthly team food budget (₹) |
| `/lunch insights` | AI-generated spend pattern analysis |

---

## Tech Stack

| Layer | Technology |
|---|---|
| Language | Python 3.12 |
| Package / Env Manager | [uv](https://docs.astral.sh/uv/) |
| API Framework | FastAPI + Uvicorn |
| Slack Integration | Slack Bolt for Python (Socket Mode) |
| MCP Auth | OAuth 2.1 + PKCE (Swiggy) |
| Agent Orchestration | LangGraph (ReAct) |
| LLM | `gpt-4o-mini` via [GitHub Models](https://github.com/marketplace/models) |
| MCP Servers | Swiggy Food MCP + Dineout MCP |
| Database | SQLite via aiosqlite + SQLAlchemy async ORM |
| Data Validation | Pydantic v2 |
| HTTP Client | httpx (async) |
| Retry | tenacity (exponential backoff) |
| Containerisation | Docker + Docker Compose (uv base image) |

---

## Project Structure

```
lunchleger/
├── main.py                           # FastAPI entrypoint + auth routes + Socket Mode startup
├── pyproject.toml                    # uv project manifest + all dependencies
├── .python-version                   # pins Python 3.12
├── Dockerfile                        # ghcr.io/astral-sh/uv base image
├── docker-compose.yml                # one-command run with SQLite volume + healthcheck
├── .env.example                      # all env vars with descriptions
├── app/
│   ├── logging_config.py             # configure_logging() — called once at startup
│   ├── auth/
│   │   └── swiggy_auth.py            # OAuth 2.1 + PKCE flow, token storage + lifecycle
│   ├── models/
│   │   └── schemas.py                # Pydantic v2 models: preferences, sessions, orders, spend
│   ├── core/
│   │   ├── session_manager.py        # In-memory sessions + per-channel Lock + DB write-through
│   │   └── preference_aggregator.py  # Constraint satisfaction + cuisine scoring
│   ├── db/
│   │   ├── database.py               # SQLAlchemy async engine + ORM table definitions
│   │   └── ledger.py                 # Repository: sessions, orders, spend summaries, budgets
│   ├── agent/
│   │   ├── swiggy_client.py          # Async MCP tool wrappers — reads token from swiggy_auth
│   │   ├── lunch_agent.py            # LangGraph ReAct agent + multi-MCP routing
│   │   └── insights.py               # gpt-4o-mini spend insight generator (GitHub Models)
│   └── bot/
│       ├── handlers.py               # All slash commands + Slack interaction handlers
│       └── blocks.py                 # Block Kit message and modal builders
├── tests/
│   ├── conftest.py                   # Shared fixtures (in-memory DB, sample preferences)
│   ├── test_preference_aggregator.py
│   ├── test_session_manager.py
│   ├── test_agent_parser.py
│   └── test_ledger.py
└── docs/
    ├── ARCHITECTURE.md               # System design, data flows, key decisions
    └── TECHNICAL.md                  # API reference, models, dev setup, tooling
```

---

## Built for Swiggy MCP Builders Club

This project was built as part of the [Swiggy MCP Builders Club](https://mcp.swiggy.com/builders/developers/).
It uses the **Food MCP** and **Dineout MCP** servers, chaining them through a single LangChain
ReAct agent that routes based on team preference voting — delivery or dine-out, decided democratically.

The financial layer — spend tracking, budget alerts, and AI-generated insights — is the
differentiating angle: treating team food spend as an operations problem, not just an ordering problem.