from flask import Blueprint, jsonify

health_bp = Blueprint("health", __name__)


@health_bp.route("/", methods=["GET"])
def index():
    """Root endpoint providing service information."""
    return jsonify({
        "name": "WanderLedger API",
        "status": "running",
        "health": "/health",
    }), 200


@health_bp.route("/health", methods=["GET"])
def health():
    """Health check endpoint returning application status."""
    return jsonify({"status": "ok"}), 200
