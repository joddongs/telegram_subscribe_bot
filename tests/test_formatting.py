from app.bot.formatting import render_item_message


def test_render_points_converts_markdown_bold_label_to_html_bold() -> None:
    summary_text = (
        "핵심요약\n"
        "핵심 내용입니다.\n\n"
        "주요포인트\n"
        "- **주요 기업 주가 상승** - 반도체 중심으로 급등했습니다.\n"
        "- 촉매 - 엔비디아 실적 발표가 계기였습니다.\n\n"
        "결론\n"
        "결론은 실적 촉매와 과열 심리의 결합입니다."
    )

    rendered = render_item_message("테스트 채널", "테스트 제목", "https://example.com", summary_text)

    assert "• <b>주요 기업 주가 상승</b> - 반도체 중심으로 급등했습니다." in rendered
    assert "• <b>촉매</b> - 엔비디아 실적 발표가 계기였습니다." in rendered
    assert "**주요 기업 주가 상승**" not in rendered


def test_render_points_escapes_html_in_body_text() -> None:
    summary_text = (
        "핵심요약\n"
        "핵심 내용입니다.\n\n"
        "주요포인트\n"
        "- **이미지 태그 제거** - <img src='x'> 같은 태그는 이스케이프되어야 합니다.\n\n"
        "결론\n"
        "결론은 본문의 핵심 주장 정리입니다."
    )

    rendered = render_item_message("테스트 채널", "테스트 제목", "https://example.com", summary_text)

    assert "<b>이미지 태그 제거</b>" in rendered
    assert "&lt;img src=&#x27;x&#x27;&gt;" in rendered
