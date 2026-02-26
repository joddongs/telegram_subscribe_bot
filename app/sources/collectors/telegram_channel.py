from __future__ import annotations

from datetime import datetime, timezone

from bs4 import BeautifulSoup

from app.core.http import HttpClient
from app.db.models import Source
from app.sources.collector_types import NewItem
from app.sources.collectors.base import Collector


def parse_telegram_channel_html(html: str, username: str) -> list[NewItem]:
    soup = BeautifulSoup(html, "lxml")
    blocks = soup.select("div.tgme_widget_message_wrap")
    out: list[NewItem] = []

    for block in blocks:
        msg_link = block.select_one("a.tgme_widget_message_date")
        if not msg_link:
            continue
        href = msg_link.get("href", "").strip()
        if not href:
            continue

        msg_id = href.rstrip("/").split("/")[-1]
        if not msg_id.isdigit():
            continue

        body_node = block.select_one("div.tgme_widget_message_text")
        text = body_node.get_text(" ", strip=True) if body_node else ""
        time_node = block.select_one("time")
        dt = None
        if time_node and time_node.get("datetime"):
            iso = time_node.get("datetime")
            try:
                parsed = datetime.fromisoformat(iso.replace("Z", "+00:00"))
                if parsed.tzinfo is not None:
                    dt = parsed.astimezone(timezone.utc).replace(tzinfo=None)
                else:
                    dt = parsed
            except ValueError:
                dt = None

        title = (text[:60] + "...") if len(text) > 60 else (text or f"telegram/{username}#{msg_id}")
        out.append(
            NewItem(
                external_id=msg_id,
                url=f"https://t.me/{username}/{msg_id}",
                title=title,
                published_at=dt,
                content_text=text or title,
                content_excerpt=(text or title)[:5000],
                meta_json={"username": username},
            )
        )

    return out


class TelegramChannelCollector(Collector):
    def __init__(self, http: HttpClient):
        self.http = http

    async def fetch_new_items(self, source: Source, since: datetime | None) -> list[NewItem]:
        html = await self.http.get_text(source.canonical_url)
        parsed = parse_telegram_channel_html(html, source.identifier)
        items: list[NewItem] = []
        for item in parsed:
            if since and item.published_at and item.published_at <= since:
                continue
            items.append(item)
        return items
