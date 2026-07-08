# Technical Reference

---

## Tech Stack

| Layer | Technology | Version |
|---|---|---|
| Language | Python | 3.12 |
| Package / Env manager | [uv](https://docs.astral.sh/uv/) | latest |
| API framework | FastAPI + Uvicorn | ≥0.136 / ≥0.48 |
| Slack integration | Slack Bolt for Python (Socket Mode) | ≥1.28 |
| Agent orchestration | LangGraph (ReAct) | ≥0.2 |
| LLM | gpt-4o-mini via GitHub Models | — |
| LLM client | langchain-openai + openai SDK | ≥1.2 / ≥2.38 |
| MCP transport | httpx (async JSON-RPC over HTTP) | ≥0.28 |
| Database | SQLite via aiosqlite + SQLAlchemy async ORM | ≥2.0 |
| Data validation | Pydantic v2 | ≥2.13 |
| Retry | tenacity | ≥8.0 |
| Containerisation | Docker + Docker Compose | — |
| Linting | ruff | ≥0.5 |
| Type checking | mypy | ≥1.0 |
| Testing | pytest + pytest-asyncio | ≥9.0 / ≥1.4 |

---

## Project Layout

```
lunch-ledger/
├── main.py                        # FastAPI entrypoint, lifespan, OAuth routes, /health
├── pyproject.toml                 # uv project manifest, all dependencies, tool config
├── Dockerfile                     # uv base image, Python 3.12
├── docker-compose.yml             # single-command run with SQLite volume + healthcheck
├── .env.example                   # template for all environment variables
├── .python-version                # pins Python 3.12 for local pyenv
│
├── app/
│   ├── logging_config.py          # configure_logging() — call once at startup
│   │
│   ├── auth/
│   │   ├── __init__.py            # exports: swiggy_auth, AuthRequiredError, SwiggyToken
│   │   └── swiggy_auth.py         # SwiggyAuthManager: OAuth 2.1 + PKCE flow + disk persistence
│   │
│   ├── models/
│   │   └── schemas.py             # all Pydantic models (see Models section)
│   │
│   ├── core/
│   │   ├── session_manager.py     # SessionManager: in-memory sessions + per-channel Lock
│   │   └── preference_aggregator.py  # aggregate() + format_for_agent()
│   │
│   ├── db/
│   │   ├── __init__.py            # exports: all ORM classes, init_db, ledger singleton
│   │   ├── database.py            # SQLAlchemy engine, ORM table definitions, init_db()
│   │   └── ledger.py              # LedgerRepository: all DB reads/writes
│   │
│   ├── agent/
│   │   ├── swiggy_client.py       # async HTTP wrappers for Swiggy Food + Dineout MCP tools
│   │   ├── lunch_agent.py         # LangGraph ReAct agent, tools, parse_agent_output()
│   │   └── insights.py            # generate_insight(): LLM spend analysis
│   │
│   └── bot/
│       ├── handlers.py            # all Slack command + action + view handlers
│       └── blocks.py              # Block Kit message and modal builders
│
├── tests/
│   ├── conftest.py                # shared fixtures: in-memory DB, sample prefs, fresh session manager
│   ├── test_preference_aggregator.py
│   ├── test_session_manager.py
│   ├── test_agent_parser.py
│   └── test_ledger.py
│
└── docs/
    ├── ARCHITECTURE.md
    └── TECHNICAL.md
```

---

## Environment Variables

### Required

| Variable | Description |
|---|---|
| `SLACK_BOT_TOKEN` | `xoxb-...` — Slack App → OAuth & Permissions → Bot User OAuth Token |
| `SLACK_APP_TOKEN` | `xapp-...` — Slack App → Basic Information → App-Level Tokens (needs `connections:write` scope) |
| `SWIGGY_CLIENT_ID` | OAuth client ID from Swiggy MCP Builders Club dashboard |
| `GITHUB_TOKEN` | Classic PAT from github.com/settings/tokens — no special scopes needed |

### Optional

| Variable | Default | Description |
|---|---|---|
| `SWIGGY_MCP_URL` | `https://mcp.swiggy.com` | Override if Swiggy changes the MCP base URL |
| `SWIGGY_REDIRECT_URI` | `http://localhost:8000/auth/swiggy/callback` | Must match the registered redirect URI in Swiggy dashboard |
| `SWIGGY_TOKEN_PATH` | `./data/swiggy_token.json` | Where the OAuth token is persisted to disk |
| `DATABASE_URL` | `sqlite+aiosqlite:///./data/lunchleger.db` | SQLAlchemy async URL |
| `SESSION_TIMEOUT_MINUTES` | `15` | How long a session waits before auto-expiry |
| `DEFAULT_MONTHLY_BUDGET` | `15000` | Default team budget in ₹ (used before `/lunch budget set`) |
| `DEFAULT_LAT` | `12.9716` | Latitude for restaurant search (default: Bangalore) |
| `DEFAULT_LNG` | `77.5946` | Longitude for restaurant search (default: Bangalore) |
| `LOG_LEVEL` | `INFO` | Python logging level: `DEBUG`, `INFO`, `WARNING`, `ERROR` |

---

## Slack Commands

| Command | Handler | Description |
|---|---|---|
| `/lunch start` | `handle_lunch_command → start` | Opens a new session; posts a "Join & Set Preferences" button to the channel |
| `/lunch go` | `handle_lunch_command → go` | Triggers the agent immediately; dispatched as a background task |
| `/lunch status` | `handle_lunch_command → status` | Shows who has joined and how many minutes remain |
| `/lunch cancel` | `handle_lunch_command → cancel` | Cancels the active session |
| `/lunch report [weekly\|monthly]` | `handle_lunch_command → report` | Posts a spend summary with AI insight |
| `/lunch budget set <amount>` | `handle_lunch_command → budget` | Sets the monthly budget (₹) for this channel |
| `/lunch insights` | `handle_lunch_command → insights` | Posts an AI-generated spend pattern analysis |

All commands route through a single `@app.command("/lunch")` handler dispatched by the first word of `command["text"]`.

### Slack Actions

| Action ID | Handler | Trigger |
|---|---|---|
| `join_session` | `handle_join` | "Join & Set Preferences" button click → opens preferences modal |
| `submit_preferences` | `handle_preference_submission` | Modal submit (view callback) |
| `confirm_order` | `handle_confirm_order` | "Confirm & Order" button click |
| `see_alternatives` | `handle_see_alternatives` | "See Alternatives" button click (stub, v2) |

### Required Slack App Scopes

`commands`, `chat:write`, `chat:write.public`, `im:write`, `channels:read`, `views:open`

---

## FastAPI Endpoints

| Method | Path | Description |
|---|---|---|
| `GET` | `/health` | Liveness + readiness check. Returns `{"status": "ok"\|"degraded", "db": bool, "slack_socket": bool, "swiggy_authenticated": bool, "swiggy_token_expires_in_seconds": int}`. HTTP 503 if degraded. |
| `GET` | `/auth/swiggy/start` | Step 1 of OAuth flow. Generates PKCE pair, redirects browser to Swiggy consent UI. |
| `GET` | `/auth/swiggy/callback` | Step 2 of OAuth flow. Exchanges code for token, persists to disk. Renders HTML confirmation. |
| `POST` | `/auth/swiggy/logout` | Revokes token server-side and clears local storage. |
| `POST` | `/slack/events` | HTTP fallback for Slack events (not used in Socket Mode). |

---

## Data Models

All defined in `app/models/schemas.py` using Pydantic v2.

### `MemberPreference`
```python
member_id:   str
member_name: str
dietary:     list[str]   # ["vegetarian", "vegan", "no_nuts", "halal", "gluten_free"]
cuisine:     list[str]   # ["indian", "chinese", "italian", "mexican", "continental"]
budget:      int         # ₹ per person, 100–2000
mode:        Literal["delivery", "dine_out", "no_preference"]
```

### `LunchSession`
```python
session_id:  str         # 8-char uppercase UUID prefix
channel_id:  str
created_by:  str         # Slack user ID
created_at:  datetime
expires_at:  datetime
preferences: dict[str, MemberPreference]   # keyed by member_id
status:      Literal["open", "processing", "completed", "cancelled"]
message_ts:  str | None  # Slack message timestamp for live updates
```

### `AggregatedPreference`
```python
mode:             Literal["delivery", "dine_out"]
hard_constraints: list[str]        # dietary union
cuisine_scores:   dict[str, int]   # cuisine → vote count
budget_ceiling:   int              # median of member budgets
member_count:     int
```

### `PlacedOrder`
```python
session_id:       str
channel_id:       str
restaurant_name:  str
restaurant_id:    str
mode:             Literal["delivery", "dine_out"]
total_amount:     int
per_member:       list[OrderItem]
placed_at:        datetime
order_ref:        str | None   # Swiggy order/booking ref (populated in future)
agent_reasoning:  str
```

### `SpendSummary`
```python
period:          str          # "weekly" | "monthly"
total_spend:     int
budget:          int
delivery_spend:  int
dineout_spend:   int
session_count:   int
top_restaurant:  str | None
per_member:      dict[str, int]   # member_name → total spend
insight:         str              # LLM-generated insight (populated after report)
```

---

## Agent Tools — Swiggy MCP Interface

`app/agent/swiggy_client.py` wraps each Swiggy MCP tool as an async function that posts a JSON-RPC 2.0 request to `{SWIGGY_MCP_URL}/mcp`.

All calls go through `_call(tool: str, params: dict)` which:
1. Fetches a fresh Bearer token from `swiggy_auth.get_bearer_token()`
2. POSTs the JSON-RPC payload with `Authorization: Bearer <token>`
3. On HTTP 401: invalidates the cached token and raises `AuthRequiredError`
4. On JSON-RPC `error` envelope: raises `RuntimeError` with the error message

### Food MCP

| Function | MCP Tool | Key Parameters |
|---|---|---|
| `search_restaurants` | `search_restaurants` | `query`, `latitude`, `longitude`, `dietary_filters` |
| `get_restaurant_menu` | `get_restaurant_menu` | `restaurant_id` |
| `update_food_cart` | `update_food_cart` | `restaurant_id`, `items: [{item_id, quantity}]` |
| `place_food_order` | `place_food_order` | `cart_id`, `delivery_address` |
| `track_food_order` | `track_food_order` | `order_id` |

### Dineout MCP

| Function | MCP Tool | Key Parameters |
|---|---|---|
| `search_dineout_restaurants` | `search_restaurants_dineout` | `query`, `latitude`, `longitude`, `dietary_filters` |
| `get_available_slots` | `get_available_slots` | `restaurant_id`, `date` (YYYY-MM-DD), `party_size` |
| `book_table` | `book_table` | `restaurant_id`, `slot_id`, `party_size`, `user_name` |

---

## LangGraph Agent Configuration

```python
# app/agent/lunch_agent.py

llm = ChatOpenAI(
    model      = "gpt-4o-mini",
    temperature = 0,
    base_url   = "https://models.inference.ai.azure.com",
    api_key    = GITHUB_TOKEN,
)

agent = create_react_agent(model=llm, tools=TOOLS)
```

The agent is a module-level singleton (`_agent`). It is built lazily on first `get_agent()` call and reused for all subsequent requests.

### Retry Policy

```python
@retry(
    wait=wait_exponential(multiplier=1, min=2, max=10),
    stop=stop_after_attempt(3),
)
async def _invoke_agent(task: str) -> str: ...
```

Applied to both `_invoke_agent` (in `lunch_agent.py`) and `generate_insight` (in `insights.py`).

### Output Contract

The agent prompt requests a JSON block in this exact shape:

```json
{
  "restaurant_name": "<string>",
  "restaurant_id": "<string>",
  "reasoning": "<2-3 sentences>",
  "cart_or_slot": "<id or null>",
  "estimated_total": <integer rupees>
}
```

`parse_agent_output(text)` extracts the block via regex, validates with `AgentOutput` (Pydantic), and falls back to safe defaults on any parse failure.

---

## Database Access Pattern

All DB access goes through `LedgerRepository` in `app/db/ledger.py`. The singleton instance is `ledger` (imported from `app.db`).

Each method opens and closes its own `AsyncSessionLocal()` context. There is no shared session across calls. This is intentional — operations are short-lived and SQLite handles concurrent readers safely.

### Key Methods

| Method | Description |
|---|---|
| `save_order(order)` | Inserts `OrderRecord` + `MemberSpend` rows; catches `IntegrityError` for duplicate session_id; returns `{"budget_pct", "monthly_spend", "budget"}` |
| `get_spend_summary(channel_id, period)` | Weekly (last 7 days) or monthly (calendar month start); returns `SpendSummary` |
| `save_session(session)` | Upserts `SessionRecord` |
| `save_preference(session_id, pref)` | Inserts `SessionPreferenceRecord`; updates on duplicate member_id |
| `update_session_status(session_id, status)` | Updates session status in DB |
| `load_active_sessions()` | Loads `open`/`processing` non-expired sessions with their preferences for startup hydration |
| `set_budget(channel_id, amount)` | Upserts `TeamBudget` |
| `get_budget(channel_id)` | Returns budget or 15000 default |

---

## Session Persistence and Hydration

Sessions are stored both in-memory and in SQLite. The in-memory store is the authoritative read path (fast, synchronous). The DB is the write-through persistence layer (async, called explicitly from handlers after each mutation).

**Startup hydration** (`main.py` lifespan):
```python
active_sessions = await ledger.load_active_sessions()
for s in active_sessions:
    session_manager._sessions[s.session_id] = s
```

**Write-through pattern** (handlers.py):
```python
session = session_manager.create(...)         # in-memory
await ledger.save_session(session)            # DB

session_manager.add_preference(session_id, pref)   # in-memory
await ledger.save_preference(session_id, pref)      # DB

session_manager.mark_processing(session_id)         # in-memory
await ledger.update_session_status(session_id, ...) # DB
```

---

## Logging

`app/logging_config.py` configures the root logger via `logging.basicConfig`. Call `configure_logging()` once at the top of `main.py`.

```
Format:  2025-01-15T12:34:56 INFO     app.bot.handlers  Session A1B2C3D4 created for channel C001
```

Noisy third-party loggers (`httpx`, `slack_bolt`, `slack_sdk`) are set to `WARNING`.

Log level is controlled by the `LOG_LEVEL` environment variable (default `INFO`).

Every application module obtains its logger with `logging.getLogger(__name__)`.

---

## Block Kit Components

`app/bot/blocks.py` contains four builder functions:

| Function | Returns | Used by |
|---|---|---|
| `session_open(session)` | `list[dict]` | Posted when session starts; updated on each member join |
| `preference_modal(session_id)` | `dict` | Opened when user clicks "Join & Set Preferences" |
| `order_result(order, agg)` | `list[dict]` | Posted after agent completes with Confirm + Alternatives buttons |
| `spend_report(summary)` | `list[dict]` | Posted by `/lunch report` |

`HELP_TEXT` is a plain string posted by the catch-all `else` branch of the command handler.

---

## Development Setup

```bash
# 1. Install uv (if not already installed)
curl -LsSf https://astral.sh/uv/install.sh | sh

# 2. Install dependencies
uv sync

# 3. Copy env template
cp .env.example .env
# Fill in SLACK_BOT_TOKEN, SLACK_APP_TOKEN, SWIGGY_CLIENT_ID, GITHUB_TOKEN

# 4. Run locally
uv run uvicorn main:api --reload

# 5. Or run with Docker
docker compose up --build
```

---

## Running Tests

```bash
# All tests
uv run pytest

# With verbose output
uv run pytest -v

# Single test file
uv run pytest tests/test_preference_aggregator.py

# Single test case
uv run pytest tests/test_session_manager.py::TestSessionLifecycle::test_create_and_get

# With coverage
uv run pytest --cov=app --cov-report=term-missing
```

Tests use `sqlite+aiosqlite:///:memory:` (set via `os.environ` in `conftest.py`) so they never touch the real `data/lunchleger.db`.

### Test Coverage by Module

| Test file | Module(s) covered | Type |
|---|---|---|
| `test_preference_aggregator.py` | `app/core/preference_aggregator.py` | Unit |
| `test_session_manager.py` | `app/core/session_manager.py` | Unit |
| `test_agent_parser.py` | `app/agent/lunch_agent.parse_agent_output` | Unit |
| `test_ledger.py` | `app/db/ledger.py` | Integration (in-memory SQLite) |

---

## Linting and Type Checking

```bash
# Lint with ruff
uv run ruff check app/

# Auto-fix ruff issues
uv run ruff check app/ --fix

# Type check with mypy
uv run mypy app/
```

`ruff` is configured in `pyproject.toml` under `[tool.ruff]`:
- Line length: 100
- Rules: `E` (pycodestyle), `F` (pyflakes), `I` (isort), `UP` (pyupgrade)

`mypy` is configured under `[tool.mypy]` with `ignore_missing_imports = true` to handle untyped third-party packages.

---

## Docker

### Build and run

```bash
docker compose up --build
```

### Image details

Base image: `ghcr.io/astral-sh/uv:python3.12-bookworm-slim`

Two-stage `uv sync` for layer caching:
1. `COPY pyproject.toml uv.lock ./` + `uv sync --frozen --no-dev --no-install-project` — installs dependencies only (cached unless deps change)
2. `COPY . .` + `uv sync --frozen --no-dev` — installs the project itself

### Volume

`./data:/app/data` — persists `lunchleger.db` and `swiggy_token.json` across container restarts.

### Health check

```yaml
healthcheck:
  test: ["CMD", "curl", "-f", "http://localhost:8000/health"]
  interval: 30s
  timeout: 10s
  retries: 3
  start_period: 15s
```

`/health` returns HTTP 503 if the DB is unreachable or the Slack Socket Mode task has crashed, allowing Docker to restart the container.
