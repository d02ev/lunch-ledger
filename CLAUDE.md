# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Commands

```bash
# Install dependencies and create venv
uv sync

# Run the app (local)
uv run uvicorn main:api --reload

# Run with Docker (recommended for demos)
docker compose up --build

# Run tests
uv run pytest

# Run a single test
uv run pytest tests/path/to/test_file.py::test_name

# Lint
uv run pyflakes app/
```

Health check: `GET http://localhost:8000/health`

## Environment Setup

Copy `.env.example` to `.env` and fill in four required variables:

| Variable | Description |
|---|---|
| `SLACK_BOT_TOKEN` | `xoxb-...` from Slack App → OAuth & Permissions |
| `SLACK_APP_TOKEN` | `xapp-...` from Slack App → Basic Information → App-Level Tokens |
| `SWIGGY_API_KEY` | From Swiggy MCP Builders Club dashboard |
| `GITHUB_TOKEN` | Classic PAT from github.com/settings/tokens (no special scopes needed) |

## Architecture

The app is a FastAPI server (`main.py`) that runs a Slack bot via **Socket Mode** (outbound WebSocket — no public URL or ngrok required). The lifespan handler initializes the SQLite DB and starts the Socket Mode connection in a background asyncio task.

**Request flow for `/lunch go`:**
1. `app/bot/handlers.py` receives the Slack slash command
2. `app/core/preference_aggregator.py` reduces `MemberPreference` list → `AggregatedPreference` (dietary union as hard constraint, cuisine plurality, median budget, majority vote for mode)
3. `app/agent/lunch_agent.py` builds a LangChain ReAct agent with 5 tools that call `app/agent/swiggy_client.py` (async HTTP to Swiggy Food + Dineout MCPs)
4. Agent output is parsed and wrapped in a `PlacedOrder`; handler posts a Block Kit confirmation message
5. On "Confirm" click, `app/db/ledger.py` persists the order to SQLite

**LLM usage:**
- Agent orchestration: `gpt-4o-mini` via GitHub Models (`https://models.inference.ai.azure.com`) using `GITHUB_TOKEN` as the API key
- Spend insights (`/lunch insights`, `/lunch report`): same model via `AsyncOpenAI` client in `app/agent/insights.py`

**State:**
- Sessions are **in-memory only** (`app/core/session_manager.py` — a plain dict, no Redis). They expire after `SESSION_TIMEOUT_MINUTES` (default 15). Restarting the app loses all active sessions.
- Orders and budgets are persisted to SQLite (`data/lunchleger.db`) via SQLAlchemy async ORM. Three tables: `orders`, `member_spend`, `team_budget`.

**Slack interaction pattern:**
- All slash commands route through a single `@app.command("/lunch")` handler in `handlers.py`, dispatched by subcommand string
- Modal submissions use `@app.view("submit_preferences")`
- Button clicks use `@app.action("join_session")`, `@app.action("confirm_order")`
- Block Kit builders are in `app/bot/blocks.py`; keep message construction there

## Key Design Constraints

- Dietary restrictions are a **hard constraint** (union of all members). Any restaurant violating any member's restriction is disqualified.
- Budget ceiling uses the **median** of member budgets to resist outliers.
- Delivery vs dine-out is decided by **majority vote**; the agent explains tiebreaks in its reasoning.
- The agent prompt (`lunch_agent.py:run_lunch_agent`) expects the LLM to return structured output with specific keys (`RESTAURANT_NAME:`, `RESTAURANT_ID:`, etc.) — the parser is fragile to format changes.
