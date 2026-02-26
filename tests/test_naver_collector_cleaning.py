from app.sources.collectors.naver_blog import _clean_blog_text, _to_mobile_url


def test_to_mobile_url_converts_pc_url():
    assert _to_mobile_url("https://blog.naver.com/abc/123") == "https://m.blog.naver.com/abc/123"


def test_clean_blog_text_removes_html_and_noise():
    raw = '문장 <img src="https://x.y/a.jpg"> 공감 12 댓글 3 ㅋㅋㅋㅋ https://x.y'
    out = _clean_blog_text(raw)
    low = out.lower()
    assert "img" not in low
    assert "https://" not in low
    assert "공감" not in out
    assert "댓글" not in out


def test_clean_blog_text_removes_zero_width_and_colloquial_terms():
    raw = "\u200b 미쳤네 \u200b 난리 \n오픈채팅 문의 주세요\n하이닉스 +2%대 상승"
    out = _clean_blog_text(raw)
    assert "\u200b" not in out
    assert "미쳤네" not in out
    assert "난리" not in out
    assert "오픈채팅" not in out
    assert "+2%" in out
