from datetime import datetime

from app.pipeline.digest import RankedItem, pick_digest_items


class DummyItem:
    def __init__(self, item_id: int, source_id: int):
        self.id = item_id
        self.source_id = source_id
        self.title = f"t{item_id}"
        self.url = f"https://x/{item_id}"
        self.published_at = datetime.utcnow()


def _r(item_id: int, source_id: int, score: float) -> RankedItem:
    return RankedItem(item=DummyItem(item_id, source_id), source_subscribers=1, confidence=1.0, score=score)


def test_daily_pick_includes_a_and_b_and_limit_3():
    a = [_r(1, 10, 10.0), _r(2, 11, 8.0)]
    b = [_r(3, 20, 9.0), _r(4, 21, 7.0)]
    out = pick_digest_items(a, b, "DAILY")
    ids = {x.item.id for x in out}
    assert len(out) <= 3
    assert ids & {1, 2}
    assert ids & {3, 4}


def test_weekly_limit_5_and_source_diversity():
    a = [_r(1, 10, 10), _r(2, 10, 9), _r(3, 10, 8)]
    b = [_r(4, 20, 7), _r(5, 21, 6), _r(6, 22, 5)]
    out = pick_digest_items(a, b, "WEEKLY")
    assert len(out) <= 5
    source10 = [x for x in out if x.item.source_id == 10]
    assert len(source10) <= 2
