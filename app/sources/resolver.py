from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import parse_qs, urlparse

from app.db.models import SourceType


@dataclass(frozen=True)
class ResolvedSource:
    type: SourceType
    identifier: str
    canonical_url: str
    title: str | None = None
    meta: dict | None = None


_YT_CHANNEL_RE = re.compile(r"^/channel/([A-Za-z0-9_-]+)/?$")
_YT_HANDLE_RE = re.compile(r"^/@([A-Za-z0-9_.-]+)/?$")
_NAVER_RE = re.compile(r"^/([A-Za-z0-9._-]+)(?:/\d+)?/?$")
_TG_RE = re.compile(r"^/?(?:s/)?([A-Za-z0-9_]{4,})/?$")


def resolve_source(input_url: str) -> ResolvedSource:
    raw = input_url.strip()
    if not raw:
        raise ValueError("empty input")

    if raw.startswith("www.youtube.com/") or raw.startswith("youtube.com/"):
        raw = "https://" + raw
    if re.fullmatch(r"[A-Za-z0-9_]{4,}", raw):
        return ResolvedSource(
            type=SourceType.TELEGRAM_CHANNEL,
            identifier=raw,
            canonical_url=f"https://t.me/s/{raw}",
        )

    if raw.startswith("blog.naver.com/"):
        raw = "https://" + raw
    if raw.startswith("t.me/"):
        raw = "https://" + raw

    parsed = urlparse(raw)
    host = parsed.netloc.lower()

    if "youtube.com" in host:
        if parsed.path == "/feeds/videos.xml":
            channel_id = parse_qs(parsed.query).get("channel_id", [""])[0]
            if channel_id:
                return ResolvedSource(
                    type=SourceType.YOUTUBE,
                    identifier=channel_id,
                    canonical_url=f"https://www.youtube.com/feeds/videos.xml?channel_id={channel_id}",
                )

        m = _YT_CHANNEL_RE.match(parsed.path)
        if m:
            channel_id = m.group(1)
            return ResolvedSource(
                type=SourceType.YOUTUBE,
                identifier=channel_id,
                canonical_url=f"https://www.youtube.com/feeds/videos.xml?channel_id={channel_id}",
            )

        hm = _YT_HANDLE_RE.match(parsed.path)
        if hm:
            handle = hm.group(1)
            raise ValueError(
                f"YouTube handle({handle}) 자동 변환 실패 가능. /channel/<id> 또는 feeds URL로 추가해주세요."
            )

    if "blog.naver.com" in host:
        m = _NAVER_RE.match(parsed.path)
        if m:
            blog_id = m.group(1)
            return ResolvedSource(
                type=SourceType.NAVERBLOG,
                identifier=blog_id,
                canonical_url=f"https://rss.blog.naver.com/{blog_id}.xml",
            )

    if host in {"t.me", "www.t.me", "telegram.me"}:
        m = _TG_RE.match(parsed.path)
        if m:
            username = m.group(1)
            return ResolvedSource(
                type=SourceType.TELEGRAM_CHANNEL,
                identifier=username,
                canonical_url=f"https://t.me/s/{username}",
            )

    raise ValueError("지원 소스 아님")
