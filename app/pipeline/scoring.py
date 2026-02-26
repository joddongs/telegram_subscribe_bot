from __future__ import annotations

from datetime import datetime

from app.db.models import Confidence


def confidence_weight(confidence: Confidence) -> float:
    if confidence == Confidence.HIGH:
        return 1.0
    if confidence == Confidence.MED:
        return 0.6
    return 0.3


def recency_score(published_at: datetime | None, now: datetime) -> float:
    if not published_at:
        return 0.0
    delta_h = max((now - published_at).total_seconds() / 3600, 0)
    return 1.0 / (1.0 + delta_h / 24.0)
