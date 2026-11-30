import os
from pathlib import Path
from dotenv import load_dotenv
from sqlalchemy.pool import NullPool

backend_dir = Path(__file__).resolve().parent.parent
# Load .env files without clobbering explicit runtime/OS environment variables
load_dotenv(backend_dir.parent / ".env", override=False)
load_dotenv(backend_dir / ".env", override=False)

_IS_SERVERLESS = bool(os.getenv("VERCEL"))


def _build_engine_options(database_url: str) -> dict:
    """Builds SQLAlchemy engine options suited for serverless vs persistent hosting."""
    if not database_url.startswith("postgresql"):
        return {}

    opts: dict = {}
    if _IS_SERVERLESS or ":6543" in database_url:
        # Supavisor transaction pooler / serverless functions should not hold idle pools
        opts["poolclass"] = NullPool
    else:
        opts.update({
            "pool_pre_ping": True,
            "pool_recycle": 300,
            "pool_size": 5,
            "max_overflow": 5,
        })

    if ("supabase.co" in database_url or "supabase.com" in database_url) and "sslmode=" not in database_url:
        opts["connect_args"] = {"sslmode": "require"}

    return opts


def _resolve_model(env_var: str, default: str) -> str:
    raw = os.getenv(env_var, "").strip()
    if not raw or raw in ("gemini-2.5-flash", "models/gemini-2.5-flash"):
        return default
    raw_lower = raw.lower()
    for legacy in ("llama", "groq", "qwen", "openai", "gpt"):
        if legacy in raw_lower:
            return default
    return raw


class Config:
    """Configuration loaded from environment variables."""

    # Flask & Security
    SECRET_KEY = os.getenv("SECRET_KEY", "dev-secret-key-change-in-production")
    ADMIN_TOKEN = os.getenv("ADMIN_TOKEN", "")
    ALLOW_INSECURE_WEBHOOKS = os.getenv("ALLOW_INSECURE_WEBHOOKS", "false").lower() in ("true", "1", "yes")
    FLASK_ENV = os.getenv("FLASK_ENV", "development")
    DEBUG = FLASK_ENV == "development"

    # CORS
    FRONTEND_ORIGIN = os.getenv("FRONTEND_ORIGIN", "http://localhost:5173")

    # Database
    _default_db = (
        "sqlite:////tmp/travel_planner.db"
        if _IS_SERVERLESS
        else f"sqlite:///{backend_dir / 'travel_planner.db'}"
    )
    DATABASE_URL = os.getenv("DATABASE_URL") or _default_db
    if DATABASE_URL.startswith("postgres://"):
        DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql+psycopg2://", 1)
    elif DATABASE_URL.startswith("postgresql://"):
        DATABASE_URL = DATABASE_URL.replace("postgresql://", "postgresql+psycopg2://", 1)
    SQLALCHEMY_DATABASE_URI = DATABASE_URL
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = _build_engine_options(DATABASE_URL)

    # Gemini Configuration (Official google-genai SDK)
    GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
    LLM_MODEL = _resolve_model("LLM_MODEL", "gemini-3-flash-preview")
    FALLBACK_MODEL = _resolve_model("FALLBACK_MODEL", "gemini-2.5-flash-lite")
    LLM_MAX_OUTPUT_TOKENS = int(os.getenv("LLM_MAX_OUTPUT_TOKENS", "8192"))

    AGENT_TIMEOUT_SECONDS = float(
        os.getenv("AGENT_TIMEOUT_SECONDS")
        or os.getenv("LLM_TIMEOUT_SECONDS")
        or "120.0"
    )
    LLM_TIMEOUT_SECONDS = AGENT_TIMEOUT_SECONDS

    # External APIs
    TAVILY_API_KEY = os.getenv("TAVILY_API_KEY", "")
    OPENTRIPMAP_API_KEY = os.getenv("OPENTRIPMAP_API_KEY", "")

    # Planning rules & limits
    ALLOW_LLM_ESTIMATES = os.getenv("ALLOW_LLM_ESTIMATES", "true").lower() in ("true", "1", "yes")
    MAX_STEPS = int(os.getenv("MAX_STEPS", "12"))
    MAX_REPLANS = int(os.getenv("MAX_REPLANS", "2"))
