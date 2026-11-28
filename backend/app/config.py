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

    # LLM Providers (Hard Rule 5)
    LLM_PROVIDER = os.getenv("LLM_PROVIDER", "gemini")
    LLM_MODEL = os.getenv("LLM_MODEL", "gemini-3.5-flash")
    FALLBACK_PROVIDER = os.getenv("FALLBACK_PROVIDER", "groq" if os.getenv("GROQ_API_KEY") else "nvidia").lower().strip()
    _default_fallback_model = (
        "llama-3.3-70b-versatile"
        if FALLBACK_PROVIDER == "groq"
        else "nvidia/nemotron-3.5-lightning-30b-a3b"
    )
    FALLBACK_MODEL = os.getenv("FALLBACK_MODEL", _default_fallback_model)
    AGENT_TIMEOUT_SECONDS = float(
        os.getenv("AGENT_TIMEOUT_SECONDS")
        or os.getenv("LLM_TIMEOUT_SECONDS")
        or "120"
    )
    LLM_TIMEOUT_SECONDS = float(
        os.getenv("LLM_TIMEOUT_SECONDS")
        or os.getenv("AGENT_TIMEOUT_SECONDS")
        or "120.0"
    )

    GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
    # NOTE: Verify GEMINI_BASE_URL against Google's current documentation:
    # https://ai.google.dev/gemini-api/docs/openai
    GEMINI_BASE_URL = os.getenv(
        "GEMINI_BASE_URL",
        "https://generativelanguage.googleapis.com/v1beta/openai/"
    )
    GEMINI_MODEL = os.getenv("GEMINI_MODEL", LLM_MODEL)

    NVIDIA_API_KEY = os.getenv("NVIDIA_API_KEY", "")
    NVIDIA_BASE_URL = os.getenv(
        "NVIDIA_BASE_URL",
        "https://integrate.api.nvidia.com/v1"
    )
    NVIDIA_MODEL = os.getenv("NVIDIA_MODEL", FALLBACK_MODEL)

    GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
    GROQ_BASE_URL = os.getenv("GROQ_BASE_URL", "https://api.groq.com/openai/v1")
    GROQ_MODEL = os.getenv(
        "GROQ_MODEL",
        FALLBACK_MODEL if FALLBACK_PROVIDER == "groq" else "llama-3.3-70b-versatile",
    )

    # External APIs
    TAVILY_API_KEY = os.getenv("TAVILY_API_KEY", "")
    OPENTRIPMAP_API_KEY = os.getenv("OPENTRIPMAP_API_KEY", "")

    # Planning rules & limits
    ALLOW_LLM_ESTIMATES = os.getenv("ALLOW_LLM_ESTIMATES", "true").lower() in ("true", "1", "yes")
    MAX_STEPS = int(os.getenv("MAX_STEPS", "12"))
    MAX_REPLANS = int(os.getenv("MAX_REPLANS", "2"))
