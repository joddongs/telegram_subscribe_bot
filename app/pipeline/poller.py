import logging

from sqlalchemy import select

from app.db.models import Source, SourceType
from app.db.session import get_session
from app.pipeline.ingest import IngestService
from app.sources.service import SourceCollectorService


logger = logging.getLogger(__name__)


class PollerService:
    def __init__(self, collectors: SourceCollectorService, ingest: IngestService):
        self.collectors = collectors
        self.ingest = ingest

    async def poll_sources_job(self, bot) -> None:
        with get_session() as session:
            sources = session.scalars(
                select(Source).where(
                    Source.is_active.is_(True),
                    Source.type.in_([SourceType.YOUTUBE, SourceType.NAVERBLOG]),
                )
            ).all()
            for source in sources:
                try:
                    collector = self.collectors.get(source.type)
                    new_items = await collector.fetch_new_items(source, source.last_checked_at)
                    await self.ingest.ingest_items(session, bot, source, new_items)
                    session.commit()
                except Exception as exc:
                    logger.warning(
                        "poll failed source_id=%s source_type=%s identifier=%s err=%s",
                        source.id,
                        source.type,
                        source.identifier,
                        exc,
                    )
                    session.rollback()
