from app.bot.handlers import BotHandlers, HandlerDeps


async def _noop():
    return None


def _handlers() -> BotHandlers:
    return BotHandlers(HandlerDeps(on_poll_now=_noop))


def test_extract_candidates_mixed_korean_and_urls():
    h = _handlers()
    text = "이 채널 등록해줘요 https://www.youtube.com/@chester_roh?si=abc 감사합니다"
    out = h._extract_candidates(text)
    assert out
    assert any("youtube.com/@chester_roh" in x for x in out)


def test_extract_candidates_no_scheme_url():
    h = _handlers()
    out = h._extract_candidates("추천: youtube.com/@chester_roh")
    assert any("youtube.com/@chester_roh" in x for x in out)


def test_normalize_add_naver_blog_button():
    h = _handlers()
    assert h._normalize_button_text("📝 Add Naver Blog") == "add blog"


def test_normalize_summarize_link_button():
    h = _handlers()
    assert h._normalize_button_text("🧠 링크 요약") == "summarize link"
