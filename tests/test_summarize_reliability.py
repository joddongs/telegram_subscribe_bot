from app.pipeline.summarize import SummarizeService


def test_heuristic_empty_sentences_does_not_emit_failure_placeholder():
    svc = SummarizeService(provider="none", api_key="", model="")
    text, _, _, model = svc.summarize(
        title="t",
        text="ㅋㅋㅋㅋ ....",
        source_type="NAVERBLOG",
        meta={},
    )
    assert model == "heuristic"
    assert "핵심 포인트를 추출하지 못했습니다" not in text
    assert "주요포인트" in text
