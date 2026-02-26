from __future__ import annotations

import logging
import re
from datetime import datetime
from typing import Any
from urllib.parse import parse_qs, urlparse

import feedparser
from youtube_transcript_api import YouTubeTranscriptApi

from app.core.http import HttpClient
from app.db.models import Source
from app.sources.collector_types import NewItem
from app.sources.collectors.base import Collector
from app.sources.parser_utils import parse_datetime

logger = logging.getLogger(__name__)


def parse_iso8601_duration_to_seconds(duration: str) -> int:
    m = re.fullmatch(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", duration or "")
    if not m:
        return 0
    h = int(m.group(1) or 0)
    mm = int(m.group(2) or 0)
    s = int(m.group(3) or 0)
    return h * 3600 + mm * 60 + s


def should_skip_video(live_status: str, duration_seconds: int) -> bool:
    if (live_status or "").lower() != "none":
        return True
    if duration_seconds <= 300:
        return True
    return False


_CHAPTER_RE = re.compile(r"^\s*(\d{1,2}:\d{2}(?::\d{2})?)\s+(.+?)\s*$")


def extract_chapters_from_description(description: str, max_items: int = 10) -> list[str]:
    out: list[str] = []
    for line in (description or "").splitlines():
        m = _CHAPTER_RE.match(line)
        if not m:
            continue
        ts, title = m.group(1), m.group(2)
        out.append(f"{ts} {title}")
        if len(out) >= max_items:
            break
    return out


def clean_transcript(raw: str) -> str:
    text = (raw or "").replace("\n", " ")
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return ""

    lines = re.split(r"(?<=[.!?。！？])\s+|\s{2,}", text)
    seen: set[str] = set()
    deduped: list[str] = []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        key = re.sub(r"\W+", "", line.lower())[:40]
        if key in seen:
            continue
        seen.add(key)
        deduped.append(line)
    joined = ". ".join(deduped)
    return re.sub(r"\s+", " ", joined).strip()[:12000]


def clean_description_text(raw: str) -> str:
    text = (raw or "").strip()
    if not text:
        return ""
    text = re.sub(r"https?://\S+", " ", text)
    text = re.sub(r"#[A-Za-z0-9_]+", " ", text)
    text = re.sub(r"(구매|제휴|협찬|광고|링크|레퍼럴|문의)\s*[:：].*", " ", text, flags=re.IGNORECASE)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:1200]


class YouTubeCollector(Collector):
    def __init__(self, http: HttpClient, youtube_api_key: str):
        self.http = http
        self.youtube_api_key = youtube_api_key

    async def fetch_new_items(self, source: Source, since: datetime | None) -> list[NewItem]:
        parsed = feedparser.parse(source.canonical_url)
        items: list[NewItem] = []
        for entry in getattr(parsed, "entries", [])[:8]:
            video_id = (entry.get("yt_videoid") or entry.get("id") or "").split(":")[-1]
            if not video_id:
                continue

            published = parse_datetime(entry.get("published"))
            if since and published and published <= since:
                continue

            if "/shorts/" in (entry.get("link") or ""):
                continue

            meta = await self._load_video_meta(video_id)
            live_status = str(meta.get("liveBroadcastContent", "none"))
            duration_seconds = int(meta.get("duration_seconds", 0))
            if should_skip_video(live_status, duration_seconds):
                continue

            description = str(meta.get("description") or entry.get("summary") or "")
            title = str(entry.get("title") or "(no title)")
            chapters = extract_chapters_from_description(description)
            transcript_text, transcript_lang, transcript_error = self._load_transcript(video_id)

            if transcript_text:
                text = self._build_transcript_seed(
                    title=title,
                    transcript_text=transcript_text,
                    description=description,
                    chapters=chapters,
                )
            else:
                text = self._build_metadata_seed(
                    title=title,
                    description=description,
                    chapters=chapters,
                    meta=meta,
                )

            excerpt_limit = 18000 if transcript_text else 9000
            excerpt = (text or title)[:excerpt_limit]
            items.append(
                NewItem(
                    external_id=video_id,
                    url=f"https://www.youtube.com/watch?v={video_id}",
                    title=title,
                    published_at=published,
                    content_text=text,
                    content_excerpt=excerpt,
                    meta_json={
                        "live": live_status,
                        "duration_seconds": duration_seconds,
                        "transcript_present": bool(transcript_text),
                        "transcript_lang": transcript_lang,
                        "transcript_error": transcript_error,
                        "chapters": chapters,
                        **meta,
                    },
                )
            )
        return items

    async def fetch_item_by_url(self, url: str) -> NewItem:
        video_id = extract_youtube_video_id(url)
        if not video_id:
            raise ValueError("유효한 YouTube 영상 링크가 아닙니다.")

        parsed = urlparse(url)
        if parsed.path.startswith("/shorts/"):
            raise ValueError("Shorts(5분 이하) 영상은 요약 대상에서 제외됩니다.")

        meta = await self._load_video_meta(video_id)
        live_status = str(meta.get("liveBroadcastContent", "none"))
        duration_seconds = int(meta.get("duration_seconds", 0))
        if should_skip_video(live_status, duration_seconds):
            raise ValueError("라이브 또는 5분 이하(Shorts) 영상은 요약 대상에서 제외됩니다.")

        description = str(meta.get("description") or "")
        title = str(meta.get("title") or f"YouTube Video ({video_id})")
        chapters = extract_chapters_from_description(description)
        transcript_text, transcript_lang, transcript_error = self._load_transcript(video_id)

        if transcript_text:
            text = self._build_transcript_seed(
                title=title,
                transcript_text=transcript_text,
                description=description,
                chapters=chapters,
            )
        else:
            text = self._build_metadata_seed(
                title=title,
                description=description,
                chapters=chapters,
                meta=meta,
            )

        excerpt_limit = 18000 if transcript_text else 9000
        return NewItem(
            external_id=video_id,
            url=f"https://www.youtube.com/watch?v={video_id}",
            title=title,
            published_at=parse_datetime(str(meta.get("published_at") or "")),
            content_text=text,
            content_excerpt=(text or title)[:excerpt_limit],
            meta_json={
                "live": live_status,
                "duration_seconds": duration_seconds,
                "transcript_present": bool(transcript_text),
                "transcript_lang": transcript_lang,
                "transcript_error": transcript_error,
                "chapters": chapters,
                **meta,
            },
        )

    async def _load_video_meta(self, video_id: str) -> dict[str, Any]:
        if not self.youtube_api_key:
            return {"liveBroadcastContent": "none", "duration_seconds": 9999}

        data = await self.http.get_json(
            "https://www.googleapis.com/youtube/v3/videos",
            params={
                "part": "snippet,contentDetails,statistics",
                "id": video_id,
                "key": self.youtube_api_key,
            },
        )
        rows = data.get("items", [])
        if not rows:
            return {"liveBroadcastContent": "none", "duration_seconds": 9999}

        row = rows[0]
        snippet = row.get("snippet", {})
        content = row.get("contentDetails", {})
        stats = row.get("statistics", {})
        return {
            "liveBroadcastContent": snippet.get("liveBroadcastContent", "none"),
            "duration_seconds": parse_iso8601_duration_to_seconds(content.get("duration", "")),
            "title": snippet.get("title", ""),
            "description": snippet.get("description", ""),
            "tags": snippet.get("tags", []),
            "channel_title": snippet.get("channelTitle", ""),
            "published_at": snippet.get("publishedAt", ""),
            "view_count": stats.get("viewCount"),
            "like_count": stats.get("likeCount"),
            "comment_count": stats.get("commentCount"),
        }

    def _load_transcript(self, video_id: str) -> tuple[str, str, str]:
        errors: list[str] = []

        # Fast path: explicit preferred languages.
        try:
            segments = YouTubeTranscriptApi.get_transcript(
                video_id,
                languages=["ko", "ko-KR", "en", "en-US"],
            )
            joined = self._segments_to_text(segments)
            if joined:
                return joined, "preferred", ""
        except Exception as exc:
            errors.append(f"preferred:{exc}")

        # Fallback: iterate transcript tracks (manual/generated/translated).
        try:
            tlist = YouTubeTranscriptApi.list_transcripts(video_id)
            # 1) prefer KO/EN tracks if directly available
            for code in ("ko", "ko-KR", "en", "en-US"):
                try:
                    tr = tlist.find_transcript([code])
                    joined = self._segments_to_text(tr.fetch())
                    if joined:
                        return joined, f"track:{code}", ""
                except Exception as exc:
                    errors.append(f"track:{code}:{exc}")

            # 2) try generated transcript and translate if possible
            for tr in tlist:
                try:
                    fetched = tr.fetch()
                    joined = self._segments_to_text(fetched)
                    if joined:
                        return joined, f"auto:{getattr(tr, 'language_code', 'unknown')}", ""
                except Exception as exc:
                    errors.append(f"any:{exc}")
                    continue
        except Exception as exc:
            errors.append(f"list:{exc}")

        err = "; ".join(errors)[:280]
        if err:
            logger.warning("youtube transcript unavailable video_id=%s err=%s", video_id, err)
        return "", "", err

    def _segments_to_text(self, segments: list[Any]) -> str:
        lines: list[str] = []
        for seg in segments:
            if isinstance(seg, dict):
                raw = seg.get("text", "")
            else:
                raw = getattr(seg, "text", "")
            txt = str(raw).replace("\n", " ").strip()
            if not txt:
                continue
            lines.append(txt)
        if not lines:
            return ""
        return clean_transcript(" ".join(lines))

    def _build_transcript_seed(
        self,
        title: str,
        transcript_text: str,
        description: str,
        chapters: list[str],
    ) -> str:
        desc = clean_description_text(description)
        # Timeline-style chapter text is excluded to improve content-centric summarization.
        return (
            f"[제목]\n{title}\n\n"
            f"[자막 원문]\n{transcript_text}\n\n"
            f"[설명]\n{desc}"
        )

    def _build_metadata_seed(
        self,
        title: str,
        description: str,
        chapters: list[str],
        meta: dict[str, Any],
    ) -> str:
        desc = clean_description_text(description)
        tags = meta.get("tags") or []
        tag_text = ", ".join(tags[:15]) if isinstance(tags, list) else ""
        return (
            f"[제목]\n{title}\n\n"
            f"[설명문(자막 미확보)]\n{desc or '설명문 텍스트 부족'}\n\n"
            f"[채널]\n{meta.get('channel_title') or '-'}\n"
            f"[지표] views={meta.get('view_count') or '-'} likes={meta.get('like_count') or '-'} "
            f"comments={meta.get('comment_count') or '-'}\n"
            f"[태그]\n{tag_text or '-'}"
        )


def extract_youtube_video_id(url: str) -> str | None:
    value = (url or "").strip()
    if not value:
        return None
    parsed = urlparse(value)
    host = parsed.netloc.lower()

    if host in {"youtu.be", "www.youtu.be"}:
        vid = parsed.path.strip("/").split("/", 1)[0]
        return vid or None

    if "youtube.com" not in host:
        return None

    if parsed.path == "/watch":
        vid = parse_qs(parsed.query).get("v", [""])[0]
        return vid or None

    m = re.match(r"^/(?:shorts|live|embed)/([A-Za-z0-9_-]{6,})", parsed.path or "")
    if m:
        return m.group(1)

    return None
