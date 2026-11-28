# WanderLedger

**WanderLedger** is an evidence-backed AI travel itinerary and budget planner. Instead of inventing prices or venues, the autonomous agent queries live attractions, weather forecasts, foreign-exchange rates, and web fare/hotel quotes, verifies every cited claim deterministically in Python, and computes totals using fixed-precision `Decimal` arithmetic.

---

## Key Capabilities

- **Verified Real Places**: Attractions and points of interest are sourced live from **OpenTripMap** with verified `xid` identifiers, names, and coordinates (`lat`, `lon`). Hallucinated or mismatched places are rejected automatically.
- **Evidence-Backed Pricing**: Live prices are researched via **Tavily Search**. Every `source="web"` item must cite an exact URL returned in the active session and a verbatim quote containing the matching price digits. Unverifiable items are surfaced transparently under **Unpriced Items** (or `llm_estimate` when explicitly allowed) and never silently guessed.
- **Deterministic FX & Budget Math**: Exchange rates are fetched from **Frankfurter** (`api.frankfurter.dev`), and all day subtotals, category totals, per-traveler multipliers, and remaining/over-budget checks run in pure Python `Decimal` logic (`app/budget/engine.py`).
- **Autonomous Replanning Loop**: If verified itinerary costs exceed the requested budget, the orchestrator triggers structured `replan` feedback (up to `MAX_REPLANS`) so the agent adjusts flights, lodging, or activities while preserving factual evidence.
- **Live SSE Streaming & Follow-Up Chat**: Real-time `tool_start`, `tool_end`, `replan`, `final`, and `error` events stream over Server-Sent Events (`@microsoft/fetch-event-source`), with conversation state and tool telemetry persisted for iterative refinements via `/api/chat`.
- **LLM Primary + Fallback Resilience**: Synchronous OpenAI-compatible client swaps between **Gemini** (primary) and **NVIDIA NIM** (fallback) with exponential-backoff retries on HTTP 429 rate limits and configurable request timeouts (`LLM_TIMEOUT_SECONDS`).

---

## Tech Stack

| Layer | Technologies |
| --- | --- |
| **Frontend** | React 18, Vite 6, Recharts, Lucide Icons, `@microsoft/fetch-event-source`, plain CSS design tokens |
| **Backend** | Python 3.11+, Flask 3, Pydantic v2, Flask-SQLAlchemy, Flask-CORS, Flask-Limiter, `openai` SDK, `httpx` |
| **Database** | PostgreSQL (Supabase + Supavisor pooler in production) / SQLite (local development) |
| **External APIs** | Gemini API, NVIDIA NIM, Tavily Search, OpenTripMap, Open-Meteo (weather), Frankfurter (FX rates) |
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
│   │   ├── llm/            # Synchronous Gemini primary + NVIDIA NIM fallback client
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
| `GEMINI_API_KEY` | Yes | — | Google Gemini API key (OpenAI-compatible endpoint) |
| `LLM_MODEL` | No | `gemini-3.5-flash` | Primary model identifier |
| `FALLBACK_MODEL` | No | `nvidia/nemotron-3.5-lightning-30b-a3b` | Fallback model identifier |
| `NVIDIA_API_KEY` | Fallback | — | NVIDIA NIM API key for automatic fallback on rate limits/errors |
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
| `LLM_PROVIDER` | No | `gemini` | Primary LLM provider |
| `FALLBACK_PROVIDER` | No | `nvidia` | Fallback LLM provider |
| `VITE_API_URL` | No | `""` (relative) | Backend base URL for split-origin deploys (e.g. Render backend URL); leave unset for Vite proxy / Vercel Services |

*(Open-Meteo weather and Frankfurter currency APIs require no API keys.)*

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
   - Configure the environment variables (`GEMINI_API_KEY`, `NVIDIA_API_KEY`, `TAVILY_API_KEY`, `OPENTRIPMAP_API_KEY`, `DATABASE_URL`, `ADMIN_TOKEN`, `FRONTEND_ORIGIN`, `ALLOW_INSECURE_WEBHOOKS=false`, `MAX_STEPS=8`, `MAX_REPLANS=2`, `AGENT_TIMEOUT_SECONDS=120`).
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
