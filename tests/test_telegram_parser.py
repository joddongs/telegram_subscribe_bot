from app.sources.collectors.telegram_channel import parse_telegram_channel_html


HTML = """
<div class='tgme_widget_message_wrap'>
  <a class='tgme_widget_message_date' href='https://t.me/sample/123'></a>
  <time datetime='2026-02-25T10:00:00+00:00'></time>
  <div class='tgme_widget_message_text'>hello world message</div>
</div>
"""


def test_parse_telegram_message():
    items = parse_telegram_channel_html(HTML, "sample")
    assert len(items) == 1
    item = items[0]
    assert item.external_id == "123"
    assert item.url == "https://t.me/sample/123"
    assert "hello world" in (item.content_text or "")
    assert item.published_at is not None
