from datetime import datetime

from telegram import Bot
from telegram.constants import ParseMode
from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from app.bot.formatting import render_item_message
from app.core.quota import QuotaManager
from app.db.models import (
    Delivery,
    DeliveryStatus,
    DeliveryType,
    Item,
    Source,
    Subscription,
    Summary,
    UsageEventType,
    User,
)


class DeliverService:
    def __init__(self, quota: QuotaManager):
        self.quota = quota

    async def deliver_item(self, session: Session, bot: Bot, item: Item, summary: Summary) -> None:
        source = session.get(Source, item.source_id)
        if source is None:
            return

        users = session.scalars(
            select(User)
            .join(Subscription, Subscription.user_id == User.id)
            .where(
                and_(
                    Subscription.source_id == source.id,
                    Subscription.is_active.is_(True),
                )
            )
        ).all()

        for user in users:
            exists = session.scalar(
                select(Delivery.id).where(
                    Delivery.user_id == user.id,
                    Delivery.item_id == item.id,
                    Delivery.delivery_type == DeliveryType.ITEM,
                    Delivery.status == DeliveryStatus.SENT,
                )
            )
            if exists:
                continue

            decision = self.quota.check_and_record(session, user.id, UsageEventType.SEND)
            if not decision.allowed:
                session.add(
                    Delivery(
                        user_id=user.id,
                        item_id=item.id,
                        delivery_type=DeliveryType.ITEM,
                        status=DeliveryStatus.SKIPPED,
                        error_message=decision.reason,
                        sent_at=datetime.utcnow(),
                    )
                )
                continue

            try:
                await bot.send_message(
                    chat_id=user.telegram_chat_id,
                    text=render_item_message(source.title or source.identifier, item.title, item.url, summary.summary_text),
                    parse_mode=ParseMode.HTML,
                    disable_web_page_preview=False,
                )
                session.add(
                    Delivery(
                        user_id=user.id,
                        item_id=item.id,
                        delivery_type=DeliveryType.ITEM,
                        status=DeliveryStatus.SENT,
                        sent_at=datetime.utcnow(),
                    )
                )
            except Exception as exc:
                session.add(
                    Delivery(
                        user_id=user.id,
                        item_id=item.id,
                        delivery_type=DeliveryType.ITEM,
                        status=DeliveryStatus.FAILED,
                        error_message=str(exc)[:500],
                        sent_at=datetime.utcnow(),
                    )
                )
