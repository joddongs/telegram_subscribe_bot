from datetime import datetime

from telegram import Bot
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.quota import QuotaManager
from app.db.models import Item, Source, Summary, UsageEventType
from app.pipeline.deliver import DeliverService
from app.pipeline.summarize import PROMPT_VERSION, SummarizeService
from app.sources.collector_types import NewItem


class IngestService:
    def __init__(
        self,
        summarize_service: SummarizeService,
        deliver_service: DeliverService,
        quota: QuotaManager,
    ):
        self.summarize_service = summarize_service
        self.deliver_service = deliver_service
        self.quota = quota

    async def ingest_items(
        self,
        session: Session,
        bot: Bot,
        source: Source,
        new_items: list[NewItem],
    ) -> int:
        inserted = 0
        for n in new_items:
            existing = session.scalar(
                select(Item).where(Item.source_id == source.id, Item.external_id == n.external_id)
            )
            if existing:
                continue

            item = Item(
                source_id=source.id,
                external_id=n.external_id,
                url=n.url,
                title=n.title,
                published_at=n.published_at,
                fetched_at=datetime.utcnow(),
                content_text=n.content_text,
                content_excerpt=n.content_excerpt,
                meta_json=n.meta_json,
            )
            session.add(item)
            session.flush()
            inserted += 1

            # summarize quota is per user, so enforce on delivery phase only.
            summary_text, confidence, limitations, model_name = self.summarize_service.summarize(
                item.title,
                item.content_excerpt or item.content_text or item.title,
                source_type=source.type.value if source.type else "",
                meta=item.meta_json or {},
            )

            summary = Summary(
                item_id=item.id,
                summary_text=summary_text,
                confidence=confidence,
                limitations_note=limitations,
                model_name=model_name,
                prompt_version=PROMPT_VERSION,
            )
            session.add(summary)
            session.flush()

            # Track ingest usage for ownerless event with pseudo user 0 is avoided; event optional in MVP.
            await self.deliver_service.deliver_item(session, bot, item, summary)

        source.last_checked_at = datetime.utcnow()
        return inserted
