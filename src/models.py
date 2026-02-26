from dataclasses import dataclass


@dataclass(frozen=True)
class Subscription:
    id: int
    source_type: str
    source_url: str
    title: str


@dataclass(frozen=True)
class FeedItem:
    source_title: str
    source_url: str
    item_id: str
    title: str
    link: str
    published: str
    summary_html: str
