import re
from urllib.parse import urlparse

import feedparser

from .models import FeedItem


def normalize_source_url(raw: str) -> tuple[str, str]:
    url = raw.strip()
    if not url:
        raise ValueError("URL is required")

    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        raise ValueError("URL must start with http:// or https://")

    if "youtube.com" in parsed.netloc and "/channel/" in parsed.path:
        channel_id = parsed.path.split("/channel/")[-1].split("/")[0]
        if not channel_id:
            raise ValueError("Invalid YouTube channel URL")
        return "youtube", f"https://www.youtube.com/feeds/videos.xml?channel_id={channel_id}"

    if "youtube.com" in parsed.netloc and "/@" in parsed.path:
        raise ValueError("YouTube @handle URL is not supported yet. Use /channel/<id> URL")

    return "rss", url


def detect_source_title(source_url: str) -> str:
    feed = feedparser.parse(source_url)
    title = feed.feed.get("title", "") if hasattr(feed, "feed") else ""
    return title.strip() or source_url


def fetch_latest_items(source_url: str, limit: int = 3) -> list[FeedItem]:
    parsed = feedparser.parse(source_url)
    out: list[FeedItem] = []

    source_title = parsed.feed.get("title", source_url) if hasattr(parsed, "feed") else source_url
    entries = getattr(parsed, "entries", [])

    for entry in entries[:limit]:
        item_id = (
            entry.get("id")
            or entry.get("guid")
            or entry.get("link")
            or entry.get("title")
            or ""
        )
        item_id = re.sub(r"\s+", " ", item_id).strip()
        if not item_id:
            continue

        out.append(
            FeedItem(
                source_title=source_title,
                source_url=source_url,
                item_id=item_id,
                title=(entry.get("title") or "(no title)").strip(),
                link=(entry.get("link") or "").strip(),
                published=(entry.get("published") or entry.get("updated") or "").strip(),
                summary_html=(entry.get("summary") or entry.get("description") or "").strip(),
            )
        )

    return out
