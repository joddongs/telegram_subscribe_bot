from app.sources.collectors.youtube import (
    clean_description_text,
    clean_transcript,
    extract_chapters_from_description,
    should_skip_video,
)


def test_skip_short_video():
    assert should_skip_video("none", 300) is True
    assert should_skip_video("none", 200) is True


def test_skip_live_video():
    assert should_skip_video("live", 3600) is True
    assert should_skip_video("upcoming", 3600) is True


def test_keep_normal_video():
    assert should_skip_video("none", 301) is False


def test_extract_chapters_from_description():
    desc = "00:00 인트로\n01:23 핵심 개념\n10:10 정리"
    chapters = extract_chapters_from_description(desc)
    assert chapters == ["00:00 인트로", "01:23 핵심 개념", "10:10 정리"]


def test_clean_transcript_dedupes_repeated_segments():
    raw = "안녕하세요 오늘은 AI 이야기. 안녕하세요 오늘은 AI 이야기. 핵심은 실전 적용입니다."
    cleaned = clean_transcript(raw)
    assert cleaned.count("안녕하세요 오늘은 AI 이야기") == 1
    assert "핵심은 실전 적용입니다" in cleaned


def test_clean_description_text_removes_links_and_referral_noise():
    raw = "레퍼럴 링크: https://example.com ABC #Replit 문의: test@test.com 협찬: 없음"
    out = clean_description_text(raw)
    assert "http" not in out
    assert "#Replit" not in out
