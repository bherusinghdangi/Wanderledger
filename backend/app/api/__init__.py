"""API blueprints package."""
from .health import health_bp
from .plan import plan_bp

__all__ = ["health_bp", "plan_bp"]
