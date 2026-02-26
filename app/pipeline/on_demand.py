from __future__ import annotations

from dataclasses import dataclass

from app.db.models import SourceType
from app.pipeline.summarize import SummarizeService
from app.sources.collectors.naver_blog import parse_naver_post_url
from app.sources.collectors.youtube import extract_youtube_video_id
from app.sources.service import SourceCollectorService


@dataclass(frozen=True)
class OnDemandSummaryResult:
    source_type: SourceType
    source_title: str
    title: str
    url: str
    summary_text: str
    confidence: str
    limitations_note: str | None
    model_name: str


class OnDemandSummaryService:
    def __init__(self, collectors: SourceCollectorService, summarize: SummarizeService):
        self.collectors = collectors
        self.summarize = summarize

    async def summarize_url(self, raw_url: str) -> OnDemandSummaryResult:
        url = (raw_url or "").strip()
        if not url:
            raise ValueError("URL이 비어 있습니다.")

        source_type = self._detect_source_type(url)
        if source_type == SourceType.YOUTUBE:
            item = await self.collectors.youtube.fetch_item_by_url(url)
            source_title = str((item.meta_json or {}).get("channel_title") or "YouTube")
        elif source_type == SourceType.NAVERBLOG:
            item = await self.collectors.naver.fetch_item_by_url(url)
            source_title = str((item.meta_json or {}).get("blog_id") or "Naver Blog")
        else:
            raise ValueError("지원하지 않는 링크입니다.")

        summary_text, confidence, limitations, model_name = self.summarize.summarize(
            title=item.title,
            text=item.content_excerpt or item.content_text or item.title,
            source_type=source_type.value,
            meta=item.meta_json or {},
        )
        return OnDemandSummaryResult(
            source_type=source_type,
            source_title=source_title,
            title=item.title,
            url=item.url,
            summary_text=summary_text,
            confidence=confidence.value,
            limitations_note=limitations,
            model_name=model_name,
        )

    def _detect_source_type(self, url: str) -> SourceType:
        if extract_youtube_video_id(url):
            return SourceType.YOUTUBE
        try:
            parse_naver_post_url(url)
            return SourceType.NAVERBLOG
        except Exception:
            pass
        raise ValueError("지원 링크가 아닙니다. YouTube 개별 영상/네이버 블로그 개별 글 링크만 지원합니다.")
