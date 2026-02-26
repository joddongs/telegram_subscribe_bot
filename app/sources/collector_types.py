from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any


@dataclass(frozen=True)
class NewItem:
    external_id: str
    url: str
    title: str
    published_at: datetime | None
    content_text: str | None
    content_excerpt: str | None
    meta_json: dict[str, Any] | None
