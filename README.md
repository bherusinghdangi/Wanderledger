# WanderLedger

**WanderLedger** is an evidence-backed AI travel itinerary and budget planner. Instead of inventing prices or venues, the autonomous agent queries live attractions, weather forecasts, foreign-exchange rates, and web fare/hotel quotes, verifies every cited claim deterministically in Python, and computes totals using fixed-precision `Decimal` arithmetic.

---

## Key Capabilities

- **Verified Real Places**: Attractions and points of interest are sourced live from **OpenTripMap** with verified `xid` identifiers, names, and coordinates (`lat`, `lon`). Hallucinated or mismatched places are rejected automatically.
- **Evidence-Backed Pricing**: Live prices are researched via **Tavily Search**. Every `source="web"` item must cite an exact URL returned in the active session and a verbatim quote containing the matching whole numeric token, non-fee/discount context, and currency marker (for flights/lodging). Unverifiable items are surfaced transparently under **Unpriced Items** (or `llm_estimate` when explicitly allowed) and never silently guessed.
- **Implausibility Guards**: Configurable sanity limits (not price data) prevent bogus extractions such as small fees or discounts from passing as fares: flights are checked against `FLIGHT_MIN_USD_PER_KM × great_circle_distance_km` (using live geocoder coordinates and Frankfurter USD rates), and lodging is checked against `LODGING_MIN_USD_PER_NIGHT`. If coordinates or rates are unavailable, items are marked `unpriced` with `"plausibility not checked"` rather than guessed.
- **Source Trust Policy**: Flight and lodging prices are restricted to a configurable allowlist of registrable domains (`backend/app/config/trusted_sources.json`, overridable via `TRUSTED_FLIGHT_DOMAINS` and `TRUSTED_LODGING_DOMAINS`). Both Tavily's `include_domains` parameter and code-level host matching (`host == domain` or `host.endswith("." + domain)`) enforce the allowlist so lookalike domains and unverified aggregators cannot supply flight or lodging prices.
- **Deterministic FX & Budget Math**: Exchange rates are fetched from **Frankfurter** (`api.frankfurter.dev`), and all day subtotals, category totals, per-traveler multipliers, and remaining/over-budget checks run in pure Python `Decimal` logic (`app/budget/engine.py`).
- **Autonomous Replanning Loop**: If verified itinerary costs exceed the requested budget, the orchestrator triggers structured `replan` feedback (up to `MAX_REPLANS`) so the agent adjusts flights, lodging, or activities while preserving factual evidence.
- **Live SSE Streaming & Follow-Up Chat**: Real-time `tool_start`, `tool_end`, `replan`, `final`, and `error` events stream over Server-Sent Events (`@microsoft/fetch-event-source`), with conversation state and tool telemetry persisted for iterative refinements via `/api/chat`.
- **LLM Primary + Fallback Resilience**: Direct Gemini integration via the official `google-genai` SDK with full thought signature preservation, automatic run-level failover from primary model to fallback model on a fresh run, and exponential backoff on HTTP 429 / 5xx errors.

---

## Tech Stack

| Layer | Technologies |
| --- | --- |
| **Frontend** | React 18, Vite 6, Recharts, Lucide Icons, `@microsoft/fetch-event-source`, plain CSS design tokens |
| **Backend** | Python 3.11+, Flask 3, Pydantic v2, Flask-SQLAlchemy, Flask-CORS, Flask-Limiter, `google-genai` SDK, `httpx` |
| **Database** | PostgreSQL (Supabase + Supavisor pooler in production) / SQLite (local development) |
| **External APIs** | Gemini API, Tavily Search, OpenTripMap, Open-Meteo (weather), Frankfurter (FX rates) |
| **Deployment** | Vercel Services (Vite static SPA + Flask Python Function) |

---

## Repository Structure

```text
Wanderledger/
├── backend/
│   ├── app/
│   │   ├── agent/          # ReAct orchestrator, prompts, tool schemas, quote/place verification
│   │   ├── api/            # Flask blueprints (health, /api/plan SSE, /api/chat SSE, /api/plan/:id)
│   │   ├── budget/         # Deterministic Decimal FX conversion & budget summary engine
│   │   ├── llm/            # Official google-genai SDK client with backoff retries and logging
│   │   ├── schemas/        # Pydantic v2 TripRequest and Itinerary/CostItem contracts
│   │   ├── services/       # In-memory TTL cache for research tools
│   │   ├── tools/          # Open-Meteo, OpenTripMap, Frankfurter, Tavily tool implementations
│   │   ├── config.py       # Env configuration + serverless NullPool / Supabase SSL setup
│   │   ├── extensions.py   # SQLAlchemy, Flask-Limiter, Flask-CORS instances
│   │   └── models.py       # Trip and ToolLog database models
│   ├── scripts/            # Live multi-provider agent smoke test
│   ├── tests/              # 73 unit & API tests (pytest)
│   ├── Dockerfile
│   ├── requirements.txt
│   └── wsgi.py             # WSGI entrypoint (exposes Flask `app`)
├── frontend/
│   ├── scripts/            # WCAG contrast audit (`npm run check:contrast`)
│   ├── src/
│   │   ├── components/     # TripForm, ToolProgress, BudgetSummary, BudgetChart, DayCard, ItemRow, DeveloperPage
│   │   ├── hooks/          # `usePlanStream.js` SSE client hook
│   │   └── App.jsx
│   ├── tests/              # Playwright visual capture & route-mocked fixtures
│   ├── Dockerfile
│   ├── package.json
│   └── vite.config.js      # Dev server with `/api` & `/health` proxy
├── vercel.json             # Vercel Services config (frontend + backend unified routing)
├── docker-compose.yml
├── render.yaml
└── README.md
```

---

## API Reference

| Method | Route | Rate Limit | Description |
| --- | --- | --- | --- |
| `GET` | `/` | None | Service metadata (`{"name": "WanderLedger API", "status": "running", ...}`) |
| `GET` | `/health` | None | Health check returning `{"status": "ok"}` |
| `POST` | `/api/plan` | `5/min` per IP | Validates `TripRequest` JSON and streams SSE planning events (`tool_start`, `tool_end`, `replan`, `final`, `error`) |
| `GET` | `/api/plan/<trip_id>` | None | Retrieves persisted `Trip` record, budget summary, and `tool_logs` telemetry by UUID |
| `POST` | `/api/chat` | `5/min` per IP | Accepts `{"trip_id", "message"}`, restores `RunContext`, and streams updated itinerary events via SSE |

### SSE Event Types

- `tool_start`: Tool name and input arguments before execution.
- `tool_end`: Tool name and sanitized output or validation/verification error.
- `replan`: Triggered when deterministic budget totals exceed user budget (`replan_count`, `over_by`, `instruction`).
- `final`: Verified `itinerary`, `summary` (category/day totals & priced/unpriced counts), `verdict`, `over_budget`, and `trip_id`.
- `error`: Readable failure details if step limits or provider failures occur.

---

## Environment Variables

Configure these in `.env` / `backend/.env` (for local development) and in Render / Vercel Environment Settings (for production):

| Variable | Required | Default | Description |
| --- | --- | --- | --- |
| `LLM_CHAIN` | No | `groq:openai/gpt-oss-120b,groq:openai/gpt-oss-20b,groq:qwen/qwen3.8-27b,gemini:gemini-3-flash-preview` | Comma-separated prioritized chain of `provider:model` entries |
| `GROQ_API_KEY` | Yes | — | Groq Cloud API key for ultra-fast LPU inference |
| `GEMINI_API_KEY` | Yes | — | Google Gemini API key (official `google-genai` SDK) |
| `LLM_MAX_OUTPUT_TOKENS` | No | `2500` | Maximum output tokens per generation call |
| `GROQ_MAX_INPUT_TOKENS` | No | `4000` | Maximum token budget for compact fact pack payload |
| `GROQ_TPM_LIMIT` | No | `8000` | Groq free-tier tokens-per-minute threshold for sliding window governor |
| `MAX_LLM_CALLS` | No | `3` | Maximum LLM calls per planning run (synthesis + repair/revision) |
| `SEARCH_CAP_BASE` | No | `5` | Maximum price search queries executed during initial research |
| `TAVILY_API_KEY` | Yes | — | Tavily web search key for live pricing quotes |
| `OPENTRIPMAP_API_KEY` | Yes | — | OpenTripMap key for venue lookup and `xid` verification |
| `DATABASE_URL` | Prod | SQLite local | PostgreSQL URI (Supabase Supavisor pooler URI `:6543` supported) |
| `ADMIN_TOKEN` | No | `""` | Admin secret token for protected operational tooling |
| `FRONTEND_ORIGIN` | No | `http://localhost:5173` | Comma-separated allowed CORS origins |
| `ALLOW_INSECURE_WEBHOOKS` | No | `false` | Rejects unverified webhooks when `false` |
| `SECRET_KEY` | Prod | dev fallback | Flask secret key |
| `ALLOW_LLM_ESTIMATES` | No | `true` | Permit unverified `llm_estimate` cost items (labeled clearly in UI) |
| `MAX_STEPS` | No | `8` | Maximum tool/reasoning iterations per planning request |
| `MAX_REPLANS` | No | `2` | Maximum automatic budget replanning iterations |
| `AGENT_TIMEOUT_SECONDS` | No | `120` | Request timeout (seconds) for LLM/agent calls (also accepts `LLM_TIMEOUT_SECONDS`) |
| `FLIGHT_MIN_USD_PER_KM` | No | `0.008` | Implausibility guard: minimum USD per km for flights (configurable sanity limit, not price data) |
| `LODGING_MIN_USD_PER_NIGHT` | No | `3` | Implausibility guard: minimum USD per night for lodging (configurable sanity limit, not price data) |
| `TRUSTED_FLIGHT_DOMAINS` | No | `trusted_sources.json` | Comma-separated registrable domain allowlist override for flights |
| `TRUSTED_LODGING_DOMAINS` | No | `trusted_sources.json` | Comma-separated registrable domain allowlist override for lodging |
| `VITE_API_URL` | No | `""` (relative) | Backend base URL for split-origin deploys (e.g. Render backend URL); leave unset for Vite proxy / Vercel Services |

*(Open-Meteo weather and Frankfurter currency APIs require no API keys.)*

---

## Source Trust Policy

Flight and lodging prices are restricted to a configurable allowlist of registrable domains in [`backend/app/config/trusted_sources.json`](backend/app/config/trusted_sources.json), with optional comma-separated environment overrides (`TRUSTED_FLIGHT_DOMAINS` and `TRUSTED_LODGING_DOMAINS`).

- **Host matching**: A source host is trusted only when the normalized hostname (lowercase, port and leading `www.` stripped) equals an allowlisted domain or ends with `.<domain>` (so subdomains like `us.trip.com` are accepted, while lookalikes such as `makemytrip.com.evil.net` or `trrip.com` are rejected).
- **Search + Fact Pack + Verification**: Flight and lodging queries pass the allowlist to Tavily's `include_domains` parameter (chunked up to 300 domains per request) and filter all returned results in Python using the shared helper. Untrusted flight/lodging items are excluded from the Fact Pack and rejected in verification with `"source host not on the trusted list"`.

---

## Local Development

### 1. Backend (Flask)

```powershell
cd backend
pip install -r requirements.txt
$env:PYTHONPATH = $PWD
python -m flask run --port 5000
```

### 2. Frontend (React + Vite)

```powershell
cd frontend
npm install
npm run dev
```

Open `http://localhost:5173`. Vite proxies `/api/*` directly to `http://localhost:5000` during local development.

### 3. Docker Compose

```bash
docker compose up --build
```

---

## Deployment

### Option A: Render Backend + Supabase + Split Frontend

1. **Database (Supabase)**:
   - Provision a Supabase PostgreSQL project (tables `trips` and `tool_logs` are created automatically on startup).
   - Copy the **Shared Pooler (Supavisor) — Transaction Mode** (`:6543`, IPv4-compatible) connection string into `DATABASE_URL`. `backend/app/config.py` automatically configures SQLAlchemy `NullPool` and `sslmode=require`.
2. **Backend (Render via `render.yaml`)**:
   - Create a **New Blueprint** or **Web Service** on Render connected to this repository (`render.yaml` builds `./backend/Dockerfile` with Gunicorn `--worker-class gthread --workers 1 --threads 8 --timeout 300` and `/health` health check).
   - Configure the environment variables (`GEMINI_API_KEY`, `LLM_MODEL`, `FALLBACK_MODEL`, `TAVILY_API_KEY`, `OPENTRIPMAP_API_KEY`, `DATABASE_URL`, `ADMIN_TOKEN`, `FRONTEND_ORIGIN`, `ALLOW_INSECURE_WEBHOOKS=false`, `MAX_STEPS=8`, `MAX_REPLANS=2`, `AGENT_TIMEOUT_SECONDS=120`).
   - Update `FRONTEND_ORIGIN` to include your deployed frontend origin (comma-separated, e.g. `https://wanderledger.vercel.app,http://localhost:5173`), and set `VITE_API_URL=https://<your-render-service>.onrender.com` on your frontend.

### Option B: Vercel Services + Supabase

1. Root `vercel.json` defines two Vercel Services in one deployment: `frontend` (`frontend/`, Vite) and `backend` (`backend/`, Flask via `wsgi:app` with `maxDuration: 300`).
2. All `/api/*` and `/health` traffic routes directly to the Flask backend on the same origin as the React SPA.

---

## Testing & Quality Checks

```powershell
# Backend unit & API tests (73 tests)
cd backend
$env:PYTHONPATH = $PWD
python -m pytest -v tests/

# Frontend production build & WCAG contrast check
cd ..\frontend
npm run build
npm run check:contrast

# Visual Playwright screenshots across desktop (1440px) & mobile (390px)
node tests/capture_visuals.mjs
```
