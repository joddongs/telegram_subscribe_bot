from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import QuotaConfig
from app.db.models import UsageEvent, UsageEventType


@dataclass(frozen=True)
class QuotaDecision:
    allowed: bool
    reason: str = ""


class QuotaManager:
    def __init__(self, config: QuotaConfig):
        self.config = config

    def check_and_record(
        self,
        session: Session,
        user_id: int,
        event_type: UsageEventType,
        units: int = 1,
    ) -> QuotaDecision:
        limit = self._limit_for(event_type)
        if limit is None:
            self._record(session, user_id, event_type, units)
            return QuotaDecision(True)

        window_start = datetime.utcnow() - timedelta(days=1)
        used = session.scalar(
            select(func.coalesce(func.sum(UsageEvent.units), 0)).where(
                UsageEvent.user_id == user_id,
                UsageEvent.event_type == event_type,
                UsageEvent.created_at >= window_start,
            )
        )
        used = int(used or 0)

        if used + units > limit:
            return QuotaDecision(False, f"quota exceeded for {event_type.value}")

        self._record(session, user_id, event_type, units)
        return QuotaDecision(True)

    def _limit_for(self, event_type: UsageEventType) -> int | None:
        if event_type == UsageEventType.SUMMARIZE:
            return self.config.max_summaries_per_user_per_day
        if event_type == UsageEventType.SEND:
            return self.config.max_sends_per_user_per_day
        return None

    def _record(self, session: Session, user_id: int, event_type: UsageEventType, units: int) -> None:
        session.add(
            UsageEvent(user_id=user_id, event_type=event_type, units=units)
        )
