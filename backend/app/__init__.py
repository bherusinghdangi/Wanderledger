import os
from flask import Flask, jsonify
from werkzeug.middleware.proxy_fix import ProxyFix
from .config import Config
from .extensions import cors, db, limiter
from .api.health import health_bp
from .api.plan import plan_bp
from . import models  # Ensure models are discovered by SQLAlchemy


def create_app(config_class=Config) -> Flask:
    """Application factory for the WanderLedger backend."""
    app = Flask(__name__)
    app.config.from_object(config_class)

    # Clear Postgres-specific engine options if tests override URI to SQLite
    db_uri = str(app.config.get("SQLALCHEMY_DATABASE_URI", ""))
    if db_uri.startswith("sqlite"):
        app.config["SQLALCHEMY_ENGINE_OPTIONS"] = {}

    if not app.config.get("TESTING", False):
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    # Initialize extensions
    db.init_app(app)
    limiter.init_app(app)

    @app.errorhandler(429)
    def handle_rate_limit(exc):
        return jsonify({
            "error": "Rate limit exceeded (5 requests per minute). Please wait a moment and try again.",
        }), 429

    # Restrict CORS to FRONTEND_ORIGIN, Vercel domains, Render hosts & local dev ports
    import re
    frontend_origin = app.config.get("FRONTEND_ORIGIN", "http://localhost:5173")
    origins = []
    for o in str(frontend_origin).split(","):
        cleaned = o.strip().rstrip("/")
        if cleaned and cleaned not in origins:
            origins.append(cleaned)

    # Automatically allow all Vercel deployments (production, branch, preview)
    origins.append(re.compile(r"^https:\/\/.*\.vercel\.app$"))

    # Also include Render host and known Vercel domains
    for default_origin in (
        "https://wanderledger-two.vercel.app",
        "https://wanderledger.onrender.com",
    ):
        if default_origin not in origins:
            origins.append(default_origin)

    for host_env in (
        "RENDER_EXTERNAL_URL",
        "VERCEL_URL",
        "VERCEL_BRANCH_URL",
        "VERCEL_PROJECT_PRODUCTION_URL",
    ):
        host_val = os.getenv(host_env, "").strip()
        if host_val:
            origin_url = host_val if host_val.startswith(("http://", "https://")) else f"https://{host_val}"
            origin_url = origin_url.rstrip("/")
            if origin_url not in origins:
                origins.append(origin_url)
    if app.config.get("DEBUG", False):
        for dev_origin in (
            "http://localhost:5173",
            "http://127.0.0.1:5173",
            "http://localhost:5174",
            "http://127.0.0.1:5174",
        ):
            if dev_origin not in origins:
                origins.append(dev_origin)
    cors.init_app(
        app,
        resources={r"/*": {"origins": origins}},
        supports_credentials=True,
    )

    # Register blueprints
    app.register_blueprint(health_bp)
    app.register_blueprint(plan_bp)

    # Create database tables on startup
    with app.app_context():
        db.create_all()

    return app
