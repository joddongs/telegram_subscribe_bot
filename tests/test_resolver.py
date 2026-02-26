import pytest

from app.db.models import SourceType
from app.sources.resolver import resolve_source


def test_resolve_youtube_channel_url():
    rs = resolve_source("https://www.youtube.com/channel/UC12345")
    assert rs.type == SourceType.YOUTUBE
    assert rs.identifier == "UC12345"

def test_resolve_youtube_channel_url_with_trailing_slash():
    rs = resolve_source("https://www.youtube.com/channel/UC12345/")
    assert rs.type == SourceType.YOUTUBE
    assert rs.identifier == "UC12345"

def test_resolve_youtube_without_scheme():
    rs = resolve_source("youtube.com/channel/UC12345")
    assert rs.type == SourceType.YOUTUBE
    assert rs.identifier == "UC12345"


def test_resolve_naver_blog():
    rs = resolve_source("https://blog.naver.com/myblog")
    assert rs.type == SourceType.NAVERBLOG
    assert rs.identifier == "myblog"


def test_resolve_telegram_variants():
    rs1 = resolve_source("https://t.me/s/mychannel")
    rs2 = resolve_source("mychannel")
    assert rs1.type == SourceType.TELEGRAM_CHANNEL
    assert rs2.type == SourceType.TELEGRAM_CHANNEL
    assert rs1.identifier == "mychannel"


def test_resolve_unsupported():
    with pytest.raises(ValueError):
        resolve_source("https://example.com")
