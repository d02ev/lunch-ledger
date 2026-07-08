# Architecture

LunchLedger is a Slack bot that coordinates team lunch orders through Swiggy's Food and Dineout MCPs, backed by a LangGraph ReAct agent and a SQLite spend ledger.

---

## System Overview

```
┌─────────────────────────────────────────────────────────────────┐
│                          Slack Workspace                        │
│   /lunch start · /lunch go · button clicks · modal submissions │
└───────────────────────────┬─────────────────────────────────────┘
                            │ WebSocket (outbound, Socket Mode)
                            ▼
┌─────────────────────────────────────────────────────────────────┐
│                     FastAPI + Uvicorn                           │
│  /health  /auth/swiggy/start  /auth/swiggy/callback  /logout   │
│                                                                 │
│  Slack Bolt AsyncApp (Socket Mode handler)                      │
│  ┌─────────────────────┐   ┌──────────────────────────────┐    │
│  │   SessionManager    │   │      LedgerRepository        │    │
│  │   (in-memory +      │◄──►      (SQLite via             │    │
│  │    DB write-through)│   │       aiosqlite / SQLAlchemy) │    │
│  └─────────────────────┘   └──────────────────────────────┘    │
│                                        │                        │
│  ┌─────────────────────────────────────▼──────────────────┐    │
│  │              LangGraph ReAct Agent                      │    │
│  │   ┌──────────────┐   ┌──────────────┐                  │    │
│  │   │  Food MCP    │   │ Dineout MCP  │  GitHub Models   │    │
│  │   │ (delivery)   │   │ (dine-in)    │  gpt-4o-mini     │    │
│  │   └──────────────┘   └──────────────┘                  │    │
│  └─────────────────────────────────────────────────────────┘    │
└─────────────────────────────────────────────────────────────────┘
                            │
                            ▼
                  SQLite  (data/lunchleger.db)
                  ┌──────────────────────────┐
                  │ orders                   │
                  │ member_spend             │
                  │ team_budget              │
                  │ sessions                 │
                  │ session_preferences      │
                  └──────────────────────────┘
```

---

## Transport: Socket Mode (no public URL)

Slack communication uses **Socket Mode** — an outbound WebSocket from the server to Slack's infrastructure. No inbound HTTP endpoints, no redirect URIs, no `ngrok` required. The `AsyncSocketModeHandler` is started as a background `asyncio.Task` inside the FastAPI lifespan.

The `/slack/events` HTTP route exists as a fallback for testing but is never used in normal operation.

---

## Request Flow: `/lunch go`

The primary interaction path, step by step:

```
1. User types /lunch go in Slack
        │
2. Slack sends event over WebSocket to AsyncSocketModeHandler
        │
3. Bolt dispatches to handle_lunch_command() in handlers.py
        │
4. await ack()  ← must complete within 3 seconds (Slack requirement)
        │
5. asyncio.create_task(_process_session(...))  ← returns immediately
        │                                         ack window satisfied
        ▼
6. _process_session() acquires per-channel asyncio.Lock
        │  (prevents duplicate concurrent /lunch go runs)
        │
7. session_manager.mark_processing(session_id)
        │
8. preference_aggregator.aggregate(session.preferences)
        │  → AggregatedPreference: hard dietary constraints (union),
        │    cuisine scores (votes), budget ceiling (median), mode (majority)
        │
9. run_lunch_agent(agg, session_id, channel_id, team_members)
        │
        ├── Builds prompt with team constraints
        │
        ├── get_agent().ainvoke({"messages": [...]})  ← LangGraph ReAct
        │       │
        │       ├── Tool: search_delivery_restaurants / search_dineout_restaurants
        │       │         → swiggy_client._call("search_restaurants", ...)
        │       │
        │       ├── Tool: get_menu(restaurant_id)
        │       │         → swiggy_client._call("get_restaurant_menu", ...)
        │       │         → truncated to 3000 chars before returning to LLM
        │       │
        │       └── Tool: check_dineout_slots / build_delivery_cart
        │                 → swiggy_client._call(...)
        │
        ├── parse_agent_output(text)  ← extracts JSON block
        │       → AgentOutput(restaurant_name, restaurant_id, reasoning, estimated_total)
        │
        └── Returns PlacedOrder
        │
10. ledger.save_order(order)  → SQLite commit; returns budget_pct
        │
11. client.chat_postMessage(order_result block)
        │
12. If budget_pct ≥ 80%: post budget alert to channel
```

---

## Session Lifecycle

Sessions are the unit of a single lunch coordination round.

```
        /lunch start
             │
             ▼
         ┌──────┐
         │ open │  ← team members join via modal, preferences collected
         └──┬───┘
            │  /lunch go (or timeout)
            ▼
      ┌────────────┐
      │ processing │  ← agent running, channel locked
      └─────┬──────┘
            │  agent completes
            ▼
       ┌──────────┐
       │ completed│  ← order saved, confirm button posted
       └──────────┘

  At any point:
  /lunch cancel ──► cancelled
  agent error   ──► cancelled (session is released)
  timeout       ──► cancelled (on next access)
```

**Persistence:** Session state is stored both in-memory (`SessionManager._sessions` dict) and in the `sessions` + `session_preferences` SQLite tables. On startup, `ledger.load_active_sessions()` hydrates the in-memory store so active sessions survive server restarts.

**Expiry:** The `expires_at` timestamp is checked on every `get()` call. Expired sessions are marked `cancelled` lazily — no background sweeper is needed.

---

## Preference Aggregation

`app/core/preference_aggregator.py` converts a dict of `MemberPreference` into a single `AggregatedPreference` using three rules:

| Field | Rule | Rationale |
|---|---|---|
| `hard_constraints` | **Union** of all dietary restrictions | Any violation disqualifies a restaurant for the whole team |
| `cuisine_scores` | **Vote count** per cuisine | Majority wins; agent uses top scorer as the search hint |
| `budget_ceiling` | **Median** of member budgets | Resistant to outliers pulling the ceiling too high or low |
| `mode` | **Majority vote** between `delivery` / `dine_out` | `no_preference` abstains; ties default to `delivery` |

---

## Agent Architecture

The LangGraph ReAct agent in `app/agent/lunch_agent.py` is a **singleton** built once on first use (`get_agent()`). It is backed by `gpt-4o-mini` via GitHub Models (OpenAI-compatible endpoint at `https://models.inference.ai.azure.com`), using `GITHUB_TOKEN` as the API key.

### Tools

| Tool | MCP call | Input schema |
|---|---|---|
| `search_delivery_restaurants` | `search_restaurants` | `query: str` |
| `search_dineout_restaurants` | `search_restaurants_dineout` | `query: str` |
| `get_menu` | `get_restaurant_menu` | `restaurant_id: str` |
| `check_dineout_slots` | `get_available_slots` | `CheckDineoutSlotsInput` (typed Pydantic) |
| `build_delivery_cart` | `update_food_cart` | `BuildDeliveryCartInput` (typed Pydantic) |

All tools are `async`. `get_menu` truncates responses to 3000 characters to protect against context-window overflow.

### Output Parsing

The agent is prompted to return a JSON block. `parse_agent_output()` extracts it with a regex search for ` ```json ... ``` `, falls back to bare `json.loads`, and falls back to safe defaults (`AgentOutput`) if all parsing fails. This replaces the previous fragile `line.split(":", 1)` parser.

### Retry

Both the agent invocation (`_invoke_agent`) and the insights call (`generate_insight`) use `tenacity` exponential backoff: up to 3 attempts, 2–10 second wait. This handles GitHub Models rate limits transparently.

---

## Swiggy Auth Flow (OAuth 2.1 + PKCE)

All Swiggy MCP calls require a Bearer token obtained via an OAuth 2.1 + PKCE browser flow. `SwiggyAuthManager` in `app/auth/swiggy_auth.py` manages the full lifecycle:

```
Admin opens browser
        │
        ▼
GET /auth/swiggy/start
  └── build_authorize_url()
      Generates PKCE verifier + challenge (S256)
      Stores verifier in memory
      Redirects browser to Swiggy consent UI
              │
              │  User logs in via phone + OTP
              ▼
GET /auth/swiggy/callback?code=...&state=...
  └── handle_callback(code, state)
      Validates state (CSRF protection)
      POSTs to Swiggy /auth/token with code + verifier
      Receives access_token + expires_in
      Persists token to data/swiggy_token.json
              │
              ▼
     SwiggyAuthManager._token populated
     All subsequent _call() reads get_bearer_token()
     Token auto-expires after 5 days (configurable)
     On 401 from Swiggy: token invalidated, AuthRequiredError raised
```

`AuthRequiredError` is caught in `_process_session` and surfaced to the Slack channel with a link to `/auth/swiggy/start`.

---

## Database Schema

Five tables in SQLite (`data/lunchleger.db`):

```
orders
  session_id      PK
  channel_id      idx
  restaurant_name
  restaurant_id
  mode            CHECK IN ('delivery', 'dine_out')
  total_amount
  agent_reasoning TEXT
  agent_steps     TEXT  (nullable — intermediate tool call log)
  order_ref       TEXT  (nullable — Swiggy order/booking ref)
  placed_at       DATETIME

member_spend
  id              PK autoincrement
  session_id      idx
  channel_id      )
  member_name     ) composite idx (channel_id, placed_at)
  amount
  placed_at       DATETIME
  UNIQUE (session_id, member_name)

team_budget
  channel_id      PK
  monthly_budget  INT default 15000
  updated_at      DATETIME

sessions
  session_id      PK
  channel_id      idx
  created_by
  created_at      DATETIME
  expires_at      DATETIME
  status          TEXT  (open | processing | completed | cancelled)
  message_ts      TEXT  (Slack message timestamp for live updates)

session_preferences
  id              PK autoincrement
  session_id      idx
  member_id
  member_name
  dietary         TEXT  (JSON array)
  cuisine         TEXT  (JSON array)
  budget          INT
  mode            TEXT
  UNIQUE (session_id, member_id)
```

Schema is managed via `Base.metadata.create_all` on startup (idempotent). The `agent_steps` column is added via a guarded `ALTER TABLE` for databases that predate it.

---

## Concurrency Model

The application is single-process, single-event-loop (uvicorn + asyncio). Concurrency risks are:

| Risk | Mitigation |
|---|---|
| Two users clicking `/lunch go` simultaneously | Per-channel `asyncio.Lock` in `SessionManager.get_channel_lock()`. Second caller sees `status != "open"` inside the lock and returns early. |
| Two users clicking "Confirm" simultaneously | `handle_confirm_order` checks `session.status == "completed"` before acting. `save_order` catches `IntegrityError` on the DB PK. |
| Modal submitted after session expires | `add_preference` returns `False`; handler calls `ack(response_action="errors")` to show user an error in the modal. |

---

## Deployment

```
docker compose up --build
```

The Docker image (`ghcr.io/astral-sh/uv:python3.12-bookworm-slim`) installs dependencies via `uv sync --frozen` for reproducible builds. The `./data` directory is volume-mounted to persist the SQLite database and OAuth token across container restarts.

A `healthcheck` polls `GET /health` every 30 seconds. The endpoint verifies DB connectivity (`SELECT 1`) and Slack Socket Mode task liveness before returning 200.

---

## Key Design Decisions

| Decision | Rationale |
|---|---|
| Socket Mode (no ngrok) | Outbound WebSocket — zero infrastructure overhead, no public URL |
| SQLite + aiosqlite | No DB server needed; persists across restarts via Docker volume |
| uv | Fast, deterministic installs; single tool for env + package management |
| GitHub Models (free tier) | Single `GITHUB_TOKEN` covers all LLM calls — agent + insights |
| `gpt-4o-mini` | Best tool-calling support on GitHub Models; within free-tier limits |
| LangGraph ReAct | Modern async-native agent framework; matches `ainvoke({"messages": ...})` interface |
| Singleton agent | LLM client created once; avoids cold-start overhead on every `/lunch go` |
| JSON block output | Structured, parseable agent output vs fragile `key: value` text splitting |
| Dietary = hard constraint (union) | Any member's restriction must be honoured for the whole team |
| Budget = median | Resists outliers pulling the ceiling too high or too low |
| Mode = majority vote | Democratic; ties default to delivery |
| Sessions persisted to DB | Survive server restarts; in-memory dict is a write-through cache |
| Per-channel asyncio.Lock | Prevents duplicate concurrent agent runs without external coordination |
