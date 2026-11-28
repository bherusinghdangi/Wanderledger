from datetime import datetime, timezone
import uuid
from .extensions import db


class Trip(db.Model):
    """Database model representing a travel planning trip request and result."""

    __tablename__ = "trips"

    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    request = db.Column(db.JSON, nullable=False)
    itinerary = db.Column(db.JSON, nullable=True)
    summary = db.Column(db.JSON, nullable=True)
    messages = db.Column(db.JSON, nullable=False, default=list)
    over_budget = db.Column(db.Boolean, nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)

    # One-to-many relationship with ToolLog
    tool_logs = db.relationship(
        "ToolLog",
        backref="trip",
        lazy=True,
        cascade="all, delete-orphan",
    )

    def to_dict(self):
        return {
            "id": self.id,
            "request": self.request,
            "itinerary": self.itinerary,
            "summary": self.summary,
            "messages": self.messages,
            "over_budget": self.over_budget,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "tool_logs": [log.to_dict() for log in self.tool_logs],
        }


class ToolLog(db.Model):
    """Database model recording execution telemetry for a tool call during trip planning."""

    __tablename__ = "tool_logs"

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    trip_id = db.Column(db.String(36), db.ForeignKey("trips.id", ondelete="CASCADE"), nullable=False, index=True)
    step = db.Column(db.Integer, nullable=False)
    tool = db.Column(db.String(64), nullable=False)
    latency_ms = db.Column(db.Integer, nullable=False, default=0)
    prompt_tokens = db.Column(db.Integer, nullable=False, default=0)
    completion_tokens = db.Column(db.Integer, nullable=False, default=0)

    def to_dict(self):
        return {
            "id": self.id,
            "trip_id": self.trip_id,
            "step": self.step,
            "tool": self.tool,
            "latency_ms": self.latency_ms,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
        }
