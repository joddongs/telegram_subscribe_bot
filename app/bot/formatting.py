from __future__ import annotations

import html
import re


def render_item_message(source_title: str, title: str, url: str, summary_text: str) -> str:
    core, points, conclusion = _split_summary_sections(summary_text)
    points = _normalize_bullets(points)
    points_html = _render_points_html(points)
    return (
        f"<b>{html.escape(source_title or 'Source')}</b>\n"
        f"<a href=\"{html.escape(url)}\"><b>{html.escape(title)}</b></a>\n"
        "━━━━━━━━━━━━━━━━━━\n\n"
        "<b>📌 핵심 요약</b>\n"
        f"{html.escape(core)}\n\n"
        "<b>📍 주요 포인트</b>\n"
        f"{points_html}\n\n"
        "<b>✅ 결론</b>\n"
        f"{html.escape(conclusion)}"
    )


def _split_summary_sections(summary_text: str) -> tuple[str, str, str]:
    text = (summary_text or "").strip()
    if not text:
        return (
            "요약 텍스트가 없어 원문 확인이 필요합니다.",
            "• 핵심 포인트를 추출하지 못했습니다.",
            "원문 링크로 상세 내용을 확인해주세요.",
        )

    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    core_lines: list[str] = []
    point_lines: list[str] = []
    conclusion_lines: list[str] = []
    section = "core"
    for ln in lines:
        key = ln.replace(" ", "")
        if key.startswith("핵심요약"):
            section = "core"
            continue
        if key.startswith("주요포인트"):
            section = "points"
            continue
        if key.startswith("결론"):
            section = "conclusion"
            continue
        if section == "core":
            core_lines.append(ln)
        elif section == "points":
            point_lines.append(ln)
        else:
            conclusion_lines.append(ln)

    core = " ".join(core_lines).strip() or text[:280]
    points = "\n".join(point_lines).strip() or "• 본문 기반 포인트 추출 실패"
    conclusion = " ".join(conclusion_lines).strip() or "원문 확인이 필요합니다."
    return core, points, conclusion


def _normalize_bullets(text: str) -> str:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    out = []
    for ln in lines:
        if ln.startswith("- "):
            out.append("• " + ln[2:])
        elif ln.startswith("* "):
            out.append("• " + ln[2:])
        elif ln.startswith("• "):
            out.append(ln)
        else:
            out.append("• " + ln)
    return "\n".join(out)


def _render_points_html(points: str) -> str:
    lines = [ln.strip() for ln in points.splitlines() if ln.strip()]
    rendered: list[str] = []
    for ln in lines:
        content = _strip_bullet_prefix(ln)
        label, body = _split_point_label_body(content)
        if label:
            line = f"• <b>{html.escape(label)}</b>"
            if body:
                line += f" - {html.escape(body)}"
            rendered.append(line)
            continue
        rendered.append(f"• {html.escape(_strip_markdown_bold(content))}")
    return "\n".join(rendered) or "• 본문 기반 포인트 추출 실패"


def _strip_bullet_prefix(line: str) -> str:
    if line.startswith("• "):
        return line[2:].strip()
    if line.startswith("- "):
        return line[2:].strip()
    if line.startswith("* "):
        return line[2:].strip()
    return line.strip()


def _split_point_label_body(content: str) -> tuple[str, str]:
    text = _strip_markdown_bold(content)
    if " - " not in text:
        return "", text
    label, body = text.split(" - ", 1)
    label = _strip_markdown_bold(label).strip()
    body = _strip_markdown_bold(body).strip()
    return label, body


def _strip_markdown_bold(text: str) -> str:
    return re.sub(r"\*\*(.*?)\*\*", r"\1", text or "")
