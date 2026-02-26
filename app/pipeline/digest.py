from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta

from telegram import Bot
from sqlalchemy import and_, desc, func, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.db.models import (
    Delivery,
    DeliveryStatus,
    DeliveryType,
    Digest,
    Item,
    Source,
    Subscription,
    Summary,
    User,
)
from app.pipeline.scoring import confidence_weight, recency_score
from app.pipeline.summarize import SummarizeService


@dataclass
class RankedItem:
    item: Item
    source_subscribers: int
    confidence: float
    score: float


def _period_window(period: str, now: datetime) -> tuple[datetime, datetime]:
    if period == "DAILY":
        return now - timedelta(days=1), now
    return now - timedelta(days=7), now


def pick_digest_items(
    user_items: list[RankedItem],
    global_items: list[RankedItem],
    period: str,
) -> list[RankedItem]:
    max_n = 3 if period == "DAILY" else 5
    max_per_source = 1 if period == "DAILY" else 2

    picked: list[RankedItem] = []
    source_count: dict[int, int] = defaultdict(int)

    def can_add(x: RankedItem) -> bool:
        return source_count[x.item.source_id] < max_per_source

    if user_items:
        for x in sorted(user_items, key=lambda z: z.score, reverse=True):
            if can_add(x):
                picked.append(x)
                source_count[x.item.source_id] += 1
                break

    if global_items:
        for x in sorted(global_items, key=lambda z: z.score, reverse=True):
            if can_add(x) and all(p.item.id != x.item.id for p in picked):
                picked.append(x)
                source_count[x.item.source_id] += 1
                break

    merged = sorted(user_items + global_items, key=lambda z: z.score, reverse=True)
    for x in merged:
        if len(picked) >= max_n:
            break
        if any(p.item.id == x.item.id for p in picked):
            continue
        if not can_add(x):
            continue
        picked.append(x)
        source_count[x.item.source_id] += 1

    return picked[:max_n]


class DigestService:
    def __init__(self, settings: Settings, summarize: SummarizeService):
        self.settings = settings
        self.summarize = summarize

    async def run_digest(self, session: Session, bot: Bot, period: str) -> int:
        now = datetime.utcnow()
        start, end = _period_window(period, now)

        users = session.scalars(select(User).where(User.digest_enabled.is_(True))).all()
        sent = 0
        for user in users:
            ranked_user = self._rank_user_items(session, user.id, start, end)
            ranked_global = self._rank_global_items(session, start, end)
            picked = pick_digest_items(ranked_user, ranked_global, period)
            if not picked:
                continue

            digest_text = self._compose_digest_text(period, picked)
            dg = Digest(
                user_id=user.id,
                period=period,
                period_start=start,
                period_end=end,
                picked_item_ids_json=[x.item.id for x in picked],
                digest_text=digest_text,
            )
            session.add(dg)
            session.flush()

            try:
                await bot.send_message(chat_id=user.telegram_chat_id, text=digest_text)
                dg.sent_at = datetime.utcnow()
                session.add(
                    Delivery(
                        user_id=user.id,
                        item_id=None,
                        delivery_type=DeliveryType.DAILY_DIGEST if period == "DAILY" else DeliveryType.WEEKLY_DIGEST,
                        status=DeliveryStatus.SENT,
                        sent_at=datetime.utcnow(),
                    )
                )
                sent += 1
            except Exception as exc:
                session.add(
                    Delivery(
                        user_id=user.id,
                        item_id=None,
                        delivery_type=DeliveryType.DAILY_DIGEST if period == "DAILY" else DeliveryType.WEEKLY_DIGEST,
                        status=DeliveryStatus.FAILED,
                        error_message=str(exc)[:500],
                        sent_at=datetime.utcnow(),
                    )
                )

        return sent

    def _rank_user_items(self, session: Session, user_id: int, start: datetime, end: datetime) -> list[RankedItem]:
        rows = session.execute(
            select(Item, func.count(Subscription.id), Summary.confidence)
            .join(Subscription, Subscription.source_id == Item.source_id)
            .join(Summary, Summary.item_id == Item.id)
            .where(
                Subscription.user_id == user_id,
                Subscription.is_active.is_(True),
                Item.published_at >= start,
                Item.published_at < end,
            )
            .group_by(Item.id, Summary.confidence)
        ).all()
        return self._rank_rows(rows)

    def _rank_global_items(self, session: Session, start: datetime, end: datetime) -> list[RankedItem]:
        top_sources = session.execute(
            select(Subscription.source_id, func.count(Subscription.id).label("cnt"))
            .where(Subscription.is_active.is_(True))
            .group_by(Subscription.source_id)
            .order_by(desc("cnt"))
            .limit(self.settings.global_top_sources_n)
        ).all()
        source_ids = [r[0] for r in top_sources]
        if not source_ids:
            return []

        rows = session.execute(
            select(Item, func.count(Subscription.id), Summary.confidence)
            .join(Subscription, Subscription.source_id == Item.source_id)
            .join(Summary, Summary.item_id == Item.id)
            .where(
                and_(
                    Item.source_id.in_(source_ids),
                    Item.published_at >= start,
                    Item.published_at < end,
                )
            )
            .group_by(Item.id, Summary.confidence)
        ).all()
        return self._rank_rows(rows)

    def _rank_rows(self, rows) -> list[RankedItem]:
        now = datetime.utcnow()
        out: list[RankedItem] = []
        for item, subscribers, conf in rows:
            c = confidence_weight(conf)
            r = recency_score(item.published_at, now)
            score = (
                self.settings.digest_w_popularity * float(subscribers)
                + self.settings.digest_w_confidence * c
                + self.settings.digest_w_recency * r
            )
            out.append(
                RankedItem(
                    item=item,
                    source_subscribers=int(subscribers),
                    confidence=c,
                    score=score,
                )
            )
        return out

    def _compose_digest_text(self, period: str, picked: list[RankedItem]) -> str:
        lines = [f"- {x.item.title} ({x.item.url})" for x in picked]
        seed = "\n".join(lines)
        text, _, _, _ = self.summarize.summarize(
            f"{period} Insight",
            "선정 콘텐츠 목록:\n" + seed,
        )
        return text
