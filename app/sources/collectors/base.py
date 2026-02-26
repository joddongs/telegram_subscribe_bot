from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime

from app.db.models import Source
from app.sources.collector_types import NewItem


class Collector(ABC):
    @abstractmethod
    async def fetch_new_items(
        self, source: Source, since: datetime | None
    ) -> list[NewItem]:
        raise NotImplementedError
