from app.pipeline.summarize import SummarizeService


def test_conclusion_not_same_as_core_in_heuristic():
    svc = SummarizeService(provider="none", api_key="", model="")
    text, _, _, _ = svc.summarize(
        title="t",
        text=("컨텍스트가 과하면 에이전트 성능이 떨어진다. " * 30),
        source_type="YOUTUBE",
        meta={"transcript_present": False},
    )
    assert "핵심요약" in text and "결론" in text
    core = text.split("핵심요약", 1)[1].split("주요포인트", 1)[0].strip()
    conclusion = text.split("결론", 1)[1].strip()
    points_block = text.split("주요포인트", 1)[1].split("결론", 1)[0].strip()
    point_lines = [ln.strip() for ln in points_block.splitlines() if ln.strip()]
    assert core != conclusion
    assert "세부 맥락은 원문에서 확인하는 것이 안전합니다" not in conclusion
    assert "읽어볼" not in conclusion
    assert "추천" not in conclusion
    assert "핵심 포인트를 추출하지 못했습니다" not in text
    assert all(" - " in ln for ln in point_lines if ln.startswith("- "))


def test_heuristic_market_article_tone_labels():
    svc = SummarizeService(provider="none", api_key="", model="")
    text, _, _, model = svc.summarize(
        title="이제는 코스피 제로 영역",
        text=(
            "하이닉스 +2%대, 삼성전자 4~5%대 상승\n"
            "사유: 엔비디아 실적이 잘나옴\n"
            "증권사 객장 짤 계속 이어지고 있고 지금와서 산다는 말이 나옴\n"
            "코스피는 제로영역에 들어간듯\n"
            "차도 태워주고 비행기도 태워주는 재용리"
        ),
        source_type="NAVERBLOG",
        meta={},
    )
    assert model == "heuristic"
    assert "주요포인트" in text
    assert "- 촉매 -" in text or "- 가격 반응 -" in text
    assert "- 현장 심리 -" in text or "- 비유의 의미 -" in text
