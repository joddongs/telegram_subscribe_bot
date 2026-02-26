from app.db.models import Confidence
from app.pipeline.summarize import (
    _contains_banned_conclusion_phrase,
    SummarizeService,
    _detect_quality_issues,
    _ensure_unique_point_labels,
    _extract_claim_candidates,
    _fallback_structured_extraction,
    _hard_sanitize_summary,
    _to_titled_point,
    _source_preprocess,
)


def test_youtube_with_transcript_confidence_high():
    svc = SummarizeService(provider="none", api_key="", model="")
    text, conf, _, _ = svc.summarize(
        title="t",
        text="충분한 본문 내용 " * 100,
        source_type="YOUTUBE",
        meta={"transcript_present": True},
    )
    assert text
    assert conf in {Confidence.HIGH, Confidence.MED}


def test_youtube_without_transcript_always_low():
    svc = SummarizeService(provider="none", api_key="", model="")
    _, conf, _, _ = svc.summarize(
        title="t",
        text="설명 텍스트 " * 120,
        source_type="YOUTUBE",
        meta={"transcript_present": False, "chapters": ["00:00 intro"], "view_count": "1000"},
    )
    assert conf == Confidence.LOW


def test_sanitize_removes_img_src_and_urls():
    svc = SummarizeService(provider="none", api_key="", model="")
    text, _, _, _ = svc.summarize(
        title="t",
        text='본문 <img src="https://example.com/a.png"> https://example.com 링크 설명',
        source_type="NAVERBLOG",
        meta={},
    )
    low = text.lower()
    assert "img src" not in low
    assert "https://" not in low


def test_source_preprocess_naver_removes_laughter_noise():
    out = _source_preprocess("오늘 시장이 급등 ㅋㅋㅋㅋ 공감 12 댓글 3", "NAVERBLOG")
    assert "ㅋㅋ" not in out
    assert "공감" not in out
    assert "댓글" not in out


def test_extract_claim_candidates_prefers_numeric_and_claim_sentences():
    text = "오늘은 잡담입니다. 매출이 20% 증가했습니다. 핵심은 원가 절감입니다. 감사합니다."
    out = _extract_claim_candidates(text, max_items=5)
    joined = " ".join(out)
    assert "20%" in joined or "20" in joined
    assert "핵심" in joined


def test_source_preprocess_removes_short_lines_and_colloquial_phrases():
    raw = "짧음\n이 형님은 그냥 거대하네 쌉바르는 전개\n정상 길이 문장은 남겨야 합니다."
    out = _source_preprocess(raw, "NAVERBLOG")
    assert "짧음" not in out
    assert "이 형님은" not in out
    assert "그냥" not in out
    assert "거대하네" not in out
    assert "쌉바르는" not in out
    assert "정상 길이 문장" in out


def test_fallback_structured_extraction_has_labels():
    out = _fallback_structured_extraction("매출이 20% 증가했다. 핵심은 비용 절감이다.")
    assert "인물" in out or "사건" in out or "주장" in out


def test_to_titled_point_formats_heading_and_body():
    out = _to_titled_point("현대차 본주는 +11% 급등했고 우선주도 6% 상승했다")
    assert " - " in out
    left, right = out.split(" - ", 1)
    assert len(left) >= 2
    assert len(right) >= 5


def test_source_preprocess_removes_hashtag_and_ui_lines():
    raw = "#투자 #주식 #급등\n공감 12 댓글 3\n문의는 카톡으로\n현대차 본주가 11% 상승했다."
    out = _source_preprocess(raw, "NAVERBLOG")
    assert "#투자" not in out
    assert "공감" not in out
    assert "문의" not in out
    assert "11%" in out


def test_quality_gate_detects_template_conclusion_and_duplicate_labels():
    summary = (
        "핵심요약\n테스트 본문입니다.\n\n"
        "주요포인트\n"
        "- 수치와 흐름 - 첫 번째 포인트\n"
        "- 수치와 흐름 - 두 번째 포인트\n\n"
        "결론\n핵심은 '테스트'이며 다음을 보면 됩니다."
    )
    issues = _detect_quality_issues(summary, "테스트 원문")
    assert any("라벨" in x for x in issues)
    assert any("결론" in x for x in issues)


def test_hard_sanitize_summary_removes_template_conclusion():
    summary = (
        "핵심요약\n미쳤네 시장이 난리다.\n\n"
        "주요포인트\n- 수치와 흐름 - ㅋㅋ 상승\n\n"
        "결론\n핵심은 '상승'이며 대응하면 됩니다."
    )
    out = _hard_sanitize_summary(summary)
    assert "미쳤네" not in out
    assert "ㅋㅋ" not in out
    assert "결론\n핵심은 '" not in out


def test_ensure_unique_point_labels_adds_suffix():
    out = _ensure_unique_point_labels(
        ["수치와 흐름 - 첫째", "수치와 흐름 - 둘째", "배경과 근거 - 셋째"]
    )
    labels = [x.split(" - ", 1)[0] for x in out]
    assert len(labels) == len(set(labels))


def test_contains_banned_conclusion_phrase_detects_recommendation_words():
    assert _contains_banned_conclusion_phrase("읽어볼 만한 가치가 있습니다.") is True
    assert _contains_banned_conclusion_phrase("결론적으로 시장 과열 심리가 핵심이다.") is False
