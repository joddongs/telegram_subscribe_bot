from app.sources.collectors.naver_blog import parse_naver_post_url
from app.sources.collectors.youtube import extract_youtube_video_id


def test_extract_youtube_video_id_watch():
    vid = extract_youtube_video_id("https://www.youtube.com/watch?v=AbCdEf12345&si=xyz")
    assert vid == "AbCdEf12345"


def test_extract_youtube_video_id_youtu_be():
    vid = extract_youtube_video_id("https://youtu.be/AbCdEf12345?si=aaa")
    assert vid == "AbCdEf12345"


def test_extract_youtube_video_id_shorts_path():
    vid = extract_youtube_video_id("https://www.youtube.com/shorts/AbCdEf12345")
    assert vid == "AbCdEf12345"


def test_parse_naver_post_url_standard():
    blog_id, log_no, canonical = parse_naver_post_url("https://blog.naver.com/ranto28/223456789012")
    assert blog_id == "ranto28"
    assert log_no == "223456789012"
    assert canonical == "https://m.blog.naver.com/ranto28/223456789012"


def test_parse_naver_post_url_postview_query():
    blog_id, log_no, canonical = parse_naver_post_url(
        "https://m.blog.naver.com/PostView.naver?blogId=ranto28&logNo=223456789012"
    )
    assert blog_id == "ranto28"
    assert log_no == "223456789012"
    assert canonical == "https://m.blog.naver.com/ranto28/223456789012"


def test_parse_naver_post_url_rejects_home():
    try:
        parse_naver_post_url("https://blog.naver.com/ranto28")
    except ValueError as exc:
        assert "개별 글 링크" in str(exc)
    else:
        raise AssertionError("expected ValueError")

