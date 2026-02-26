from __future__ import annotations

import re
import time
from typing import Any

import httpx
from bs4 import BeautifulSoup
from openai import OpenAI

from app.db.models import Confidence

PROMPT_VERSION = "v6"
_QA_BANNED_TERMS = ("미쳤", "겁나", "ㅋㅋ", "ㅎㅎ", "였따", "쌉", "난리")
_QA_MAX_NEWLINES = 30
_QA_MAX_COPY_SPAN = 80


class SummarizeService:
    def __init__(self, provider: str, api_key: str, model: str):
        self.provider = provider
        self.api_key = api_key
        self.model = model
        self.client = OpenAI(api_key=api_key) if provider == "openai" and api_key else None

    def summarize(
        self,
        title: str,
        text: str,
        source_type: str = "",
        meta: dict[str, Any] | None = None,
    ) -> tuple[str, Confidence, str | None, str]:
        body = _source_preprocess(_sanitize_input_text(text), source_type)
        meta = meta or {}
        llm_error: str | None = None

        if not body:
            fallback = self._compose_text(
                "내용 본문을 확보하지 못했습니다.",
                ["제목 기반으로만 요약되었습니다."],
                "원문 링크 확인이 필요합니다.",
            )
            return fallback, Confidence.LOW, "본문 부족", "heuristic"

        if (self.provider == "openai" and self.client) or (self.provider == "gemini" and self.api_key):
            try:
                if self._should_use_chunk_pipeline(source_type, meta, body):
                    prompt = self._llm_chunk_pipeline_prompt(
                        title=title,
                        body=body,
                        source_type=source_type,
                        meta=meta,
                    )
                elif self._should_use_two_stage_rewrite(source_type, meta, body):
                    prompt = self._llm_two_stage_prompt(
                        title=title,
                        body=body,
                        source_type=source_type,
                        meta=meta,
                    )
                else:
                    prompt = self._llm_prompt(
                        title=title,
                        body=body[:12000],
                        source_type=source_type,
                        meta=meta,
                    )

                out = (self._generate_with_llm(prompt) or "").strip()
                if out:
                    core, points, conclusion = self._parse_sections(out)
                    core, points, conclusion = self._enforce_quality(core, points, conclusion)
                    composed = self._compose_text(core, points, conclusion)
                    composed = self._quality_gate_and_rewrite(
                        composed,
                        source_text=body,
                        title=title,
                        source_type=source_type,
                        meta=meta,
                    )
                    core, points, conclusion = self._parse_sections(composed)
                    core, points, conclusion = self._enforce_quality(core, points, conclusion)
                    return (
                        self._compose_text(core, points, conclusion),
                        self._confidence_from_signals(source_type, meta, body),
                        None,
                        self.model,
                    )
            except Exception as exc:
                llm_error = str(exc)[:220]

        core, points, conclusion = self._heuristic_summary(body)
        core, points, conclusion = self._enforce_quality(core, points, conclusion)
        composed = self._compose_text(core, points, conclusion)
        composed = self._quality_gate_and_rewrite(
            composed,
            source_text=body,
            title=title,
            source_type=source_type,
            meta=meta,
        )
        core, points, conclusion = self._parse_sections(composed)
        core, points, conclusion = self._enforce_quality(core, points, conclusion)
        limitation = "LLM 호출 실패 또는 미설정"
        if llm_error:
            limitation = f"LLM 호출 실패: {llm_error}"
        return (
            self._compose_text(core, points, conclusion),
            self._confidence_from_signals(source_type, meta, body, fallback_mode=True),
            limitation,
            "heuristic",
        )

    def _generate_with_llm(self, prompt: str) -> str | None:
        if self.provider == "openai" and self.client:
            resp = self.client.responses.create(model=self.model, input=prompt, temperature=0.2)
            return resp.output_text

        if self.provider == "gemini" and self.api_key:
            return self._generate_with_gemini(prompt)

        return None

    def _generate_with_gemini(self, prompt: str) -> str | None:
        model = self.model or "gemini-1.5-flash"
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        payload = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0.2},
        }

        last_error: str | None = None
        for attempt in range(3):
            try:
                resp = httpx.post(url, params={"key": self.api_key}, json=payload, timeout=45.0)
            except Exception as exc:
                last_error = f"gemini_network: {exc}"
                if attempt < 2:
                    time.sleep(1.0 * (attempt + 1))
                    continue
                raise RuntimeError(last_error)

            if resp.status_code in {429, 500, 502, 503, 504} and attempt < 2:
                time.sleep(1.2 * (attempt + 1))
                continue

            if resp.status_code >= 400:
                snippet = resp.text[:240].replace("\n", " ")
                raise RuntimeError(f"gemini_http_{resp.status_code}: {snippet}")

            data = resp.json()
            break
        else:
            raise RuntimeError(last_error or "gemini_unknown_error")

        texts: list[str] = []
        for cand in data.get("candidates", []):
            content = cand.get("content", {})
            for part in content.get("parts", []):
                t = str(part.get("text") or "").strip()
                if t:
                    texts.append(t)
        return "\n".join(texts).strip() or None

    def _llm_prompt(self, title: str, body: str, source_type: str, meta: dict[str, Any]) -> str:
        clean_body = _remove_timeline_noise(body)
        claim_lines = _extract_claim_candidates(clean_body, max_items=10)
        claim_block = "\n".join(f"- {c}" for c in claim_lines) if claim_lines else "- 추출 실패"
        st = (source_type or "").upper()
        transcript_present = bool(meta.get("transcript_present"))
        if st == "YOUTUBE":
            confidence_hint = "HIGH" if transcript_present else "LOW"
        else:
            confidence_hint = "MED"
        duration_seconds = int(meta.get("duration_seconds") or 0)
        duration_min = round(duration_seconds / 60, 1) if duration_seconds > 0 else "-"
        channel = str(meta.get("channel_title") or "-")
        if st == "YOUTUBE":
            content_label = "자막" if transcript_present else "설명문"
        elif st == "NAVERBLOG":
            content_label = "본문"
        else:
            content_label = "원문"
        extra_rule = (
            "중요: 이 콘텐츠는 설명문만 있으므로 추론하거나 지어내지 말 것."
            if st == "YOUTUBE" and not transcript_present
            else "중요: 원문에 없는 내용을 추론하거나 지어내지 말 것."
        )
        style_rule = (
            "- 블로그 원문의 구어체/반복어(ㅋㅋ, ...., 감탄사)는 정제된 문장으로 변환\n"
            if st == "NAVERBLOG"
            else ""
        )

        return (
            "당신은 유튜브/블로그 콘텐츠 요약 전문가다. 아래 내용을 한국어로 요약하라.\n"
            "[메타 정보]\n"
            f"- 소스타입: {st or '-'}\n"
            f"- 채널/작성자: {channel}\n"
            f"- 제목: {title}\n"
            f"- 길이(분): {duration_min}\n"
            f"- 자막 신뢰도: {confidence_hint}\n"
            f"- 입력 유형: {content_label}\n\n"
            "출력 형식(반드시 고정):\n"
            "핵심요약\n"
            "<한 문단, 3~5문장. 맥락→핵심 주장→근거 순서로 기사체 작성>\n\n"
            "주요포인트\n"
            "- <소제목> - <구체 사실/근거 1>\n"
            "- <소제목> - <구체 사실/근거 2>\n"
            "- ... (최대 10개)\n\n"
            "결론\n"
            "<핵심요약 반복 금지. 1~2문장으로 이 글의 결론 주제만 단정적으로 작성>\n\n"
            "제약:\n"
            "- 결론은 핵심요약과 동일 문구 반복 금지\n"
            "- 결론에서 행동 권유/추천/가치 판단(예: 읽어볼 만, 추천, 확인해보면)을 금지\n"
            "- 숫자/비교/변화가 있으면 우선 반영\n"
            "- 불확실한 내용은 '불확실'로 표기\n"
            "- 유튜브+자막 존재 시 자막 근거 우선\n"
            "- 자막 없으면 설명/지표 기반으로 과장 없이 정리\n"
            "- 타임라인(00:00, 01:23 형태) 나열 금지\n"
            "- 광고/홍보성 정보는 별도 1개 bullet로 최소화\n"
            "- 주장/근거/사례/숫자 중심으로 재작성할 것\n"
            "- 원문 문장을 그대로 나열하지 말고, 전문 기사처럼 재작성할 것\n"
            "- 원문 문장을 12단어 이상 연속 복사하지 말 것\n"
            "- 주요포인트 각 bullet은 반드시 '<소제목> - <설명>' 형식으로 작성할 것\n"
            "- 소제목은 4~14자 내외로 의미가 바로 보이게 작성할 것\n"
            "- 주요포인트 소제목은 서로 중복되지 않게 작성할 것\n"
            f"{style_rule}"
            f"- {extra_rule}\n\n"
            f"[사전 추출 포인트]\n{claim_block}\n\n"
            f"[{content_label}/원문]\n{clean_body}"
        )

    def _llm_chunk_pipeline_prompt(self, title: str, body: str, source_type: str, meta: dict[str, Any]) -> str:
        chunks = _split_text_chunks(_remove_timeline_noise(body), chunk_size=3200, overlap=300)
        chunk_summaries: list[str] = []

        for idx, chunk in enumerate(chunks, start=1):
            part_prompt = (
                "아래는 긴 영상 자막의 일부다. 핵심 사실만 3~5개 bullet로 요약하라. "
                "자막에 없는 추론은 금지한다.\n"
                f"[청크 {idx}/{len(chunks)}]\n{chunk}"
            )
            part_out = (self._generate_with_llm(part_prompt) or "").strip()
            if part_out:
                chunk_summaries.append(part_out[:1200])

        if not chunk_summaries:
            return self._llm_prompt(title=title, body=body[:12000], source_type=source_type, meta=meta)

        merged = "\n\n".join(f"[청크요약 {i}]\n{s}" for i, s in enumerate(chunk_summaries, start=1))
        return (
            "아래는 긴 콘텐츠를 청크별 요약한 중간 결과다. 중복을 제거하고 최종 요약을 작성하라.\n\n"
            + self._llm_prompt(title=title, body=merged[:18000], source_type=source_type, meta=meta)
        )

    def _llm_two_stage_prompt(self, title: str, body: str, source_type: str, meta: dict[str, Any]) -> str:
        st = (source_type or "").upper()
        stage1_prompt = (
            "이 글에서 인물, 사건, 숫자, 주장, 근거, 평가를 구조화해라.\n"
            "저자의 감탄사와 잡설은 제외하라.\n"
            "반드시 JSON으로 출력하라. JSON 외 텍스트 금지.\n"
            "스키마:\n"
            "{\n"
            '  "thesis": "...",\n'
            '  "catalyst": "...",\n'
            '  "market_moves": ["..."],\n'
            '  "sentiment": "...",\n'
            '  "quotes": ["..."],\n'
            '  "metaphors": [{"phrase":"...","meaning":"..."}],\n'
            '  "satire_targets": ["..."]\n'
            "}\n\n"
            f"[소스타입]\n{st or '-'}\n\n"
            f"[원문]\n{body[:12000]}"
        )
        extracted = (self._generate_with_llm(stage1_prompt) or "").strip()
        if not extracted:
            extracted = _fallback_structured_extraction(body)

        extracted = extracted[:3200]
        stage2_prompt = self._llm_prompt(
            title=title,
            body=f"[1단계 구조화]\n{extracted}\n\n[원문]\n{body[:8500]}",
            source_type=source_type,
            meta=meta,
        )
        return stage2_prompt

    def _should_use_chunk_pipeline(self, source_type: str, meta: dict[str, Any], body: str) -> bool:
        st = (source_type or "").upper()
        return st == "YOUTUBE" and bool(meta.get("transcript_present")) and len(body) > 5200

    def _should_use_two_stage_rewrite(self, source_type: str, meta: dict[str, Any], body: str) -> bool:
        st = (source_type or "").upper()
        if st == "NAVERBLOG":
            return len(body) > 500
        if st == "YOUTUBE":
            # For short/medium transcript cases, use two-stage rewrite for cleaner output.
            return bool(meta.get("transcript_present")) and 900 <= len(body) <= 5200
        return len(body) > 1200

    def _heuristic_summary(self, body: str) -> tuple[str, list[str], str]:
        body = _remove_timeline_noise(body)
        facts = _build_factsheet(body)

        core = _compose_heuristic_core(facts, body)
        points = _compose_heuristic_points(facts, body)
        conclusion = _compose_heuristic_conclusion(facts, body)
        return core, points, conclusion

    def _parse_sections(self, text: str) -> tuple[str, list[str], str]:
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        section = "core"
        core_lines: list[str] = []
        point_lines: list[str] = []
        conclusion_lines: list[str] = []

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

        core = " ".join(core_lines).strip() or text[:320]
        points = [_strip_bullet(x) for x in point_lines]
        points = [p for p in points if p]
        conclusion = " ".join(conclusion_lines).strip() or "핵심 쟁점을 먼저 검증하는 실행 순서로 정리하면 좋습니다."
        return core, points, conclusion

    def _enforce_quality(self, core: str, points: list[str], conclusion: str) -> tuple[str, list[str], str]:
        core = _clean_spaces(core)[:520]
        points = [_clean_spaces(_strip_bullet(p))[:220] for p in points if _clean_spaces(_strip_bullet(p))]
        points = [p for p in points if not _looks_like_timeline(p)]

        dedup_points: list[str] = []
        seen = set()
        for p in points:
            key = re.sub(r"\W+", "", p).lower()
            if not key or key in seen:
                continue
            seen.add(key)
            dedup_points.append(_to_titled_point(p))
        if not dedup_points:
            seed = _clean_spaces(core)[:120]
            dedup_points = [_to_titled_point(seed, fallback_heading="요약 핵심")] if seed else ["요약 핵심 - 핵심 내용을 간결히 정리했습니다."]
        points = _ensure_unique_point_labels(dedup_points[:10])

        conclusion = _clean_spaces(conclusion)[:260]
        if _too_similar(core, conclusion):
            if points and not points[0].startswith("핵심 포인트"):
                conclusion = f"요약하면 '{points[0][:70]}'이 핵심이며, 이를 기준으로 우선순위를 정해 실행하면 좋습니다."
            else:
                conclusion = "핵심 논지를 확인했으며, 작은 실행 단위로 옮겨 검증하는 접근이 적합합니다."

        return core, points, conclusion

    def _quality_gate_and_rewrite(
        self,
        summary_text: str,
        source_text: str,
        title: str,
        source_type: str,
        meta: dict[str, Any],
    ) -> str:
        issues = _detect_quality_issues(summary_text, source_text)
        if not issues:
            return summary_text

        can_llm = (self.provider == "openai" and self.client) or (self.provider == "gemini" and self.api_key)
        if can_llm:
            rewrite_prompt = (
                "다음 요약 초안을 품질 규칙에 맞게 다시 작성하라. 사실은 유지하고 문장만 개선하라.\n"
                f"[문제 목록]\n- " + "\n- ".join(issues) + "\n\n"
                "규칙:\n"
                "- 3단 구조(핵심요약/주요포인트/결론) 유지\n"
                "- 주요포인트는 반드시 '<소제목> - <설명>' 형식\n"
                "- 소제목 중복 금지\n"
                "- 구어체/비속어/인터넷체 제거\n"
                "- 원문 긴 구간 복사 금지\n\n"
                "- 결론은 1~2문장, 행동 유도/추천/가치 판단 금지\n\n"
                + self._llm_prompt(
                    title=title,
                    body=f"[원문]\n{source_text[:10000]}\n\n[초안]\n{summary_text}",
                    source_type=source_type,
                    meta=meta,
                )
            )
            try:
                rewritten = (self._generate_with_llm(rewrite_prompt) or "").strip()
                if rewritten:
                    second_issues = _detect_quality_issues(rewritten, source_text)
                    if not second_issues:
                        return rewritten
                    return _hard_sanitize_summary(rewritten)
            except Exception:
                pass

        return _hard_sanitize_summary(summary_text)

    def _compose_text(self, core: str, points: list[str], conclusion: str) -> str:
        point_block = "\n".join(f"- {p}" for p in points[:10])
        return (
            f"핵심요약\n{core}\n\n"
            f"주요포인트\n{point_block}\n\n"
            f"결론\n{conclusion}"
        )

    def _confidence_from_signals(
        self,
        source_type: str,
        meta: dict[str, Any],
        body: str,
        fallback_mode: bool = False,
    ) -> Confidence:
        st = (source_type or "").upper()
        if st == "YOUTUBE":
            if meta.get("transcript_present"):
                return Confidence.HIGH if not fallback_mode else Confidence.MED
            return Confidence.LOW

        return Confidence.MED if not fallback_mode else Confidence.LOW


def _strip_bullet(line: str) -> str:
    x = line.strip()
    if x.startswith("- ") or x.startswith("* ") or x.startswith("• "):
        return x[2:].strip()
    return x


def _clean_spaces(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip())


def _split_sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?。！？])\s+|\n+|(?<=다)\s+(?=[가-힣])|(?<=요)\s+(?=[가-힣])", text)
    out = []
    for p in parts:
        p = _clean_spaces(p)
        if len(p) < 15:
            continue
        if _looks_like_timeline(p):
            continue
        out.append(p)
    return out


def _select_point_sentences(sentences: list[str], limit: int = 5) -> list[str]:
    selected: list[str] = []
    for s in sentences:
        if len(selected) >= limit:
            break
        if any(_too_similar(s, x) for x in selected):
            continue
        selected.append(s[:160])
    return selected


def _too_similar(a: str, b: str) -> bool:
    na = re.sub(r"\W+", "", (a or "").lower())
    nb = re.sub(r"\W+", "", (b or "").lower())
    if not na or not nb:
        return False
    if na in nb or nb in na:
        return True
    sa = set(_tokenize(na))
    sb = set(_tokenize(nb))
    if not sa or not sb:
        return False
    j = len(sa & sb) / max(1, len(sa | sb))
    return j >= 0.72


def _tokenize(s: str) -> list[str]:
    if len(s) < 8:
        return [s]
    return [s[i : i + 3] for i in range(0, len(s) - 2)]


def _looks_like_timeline(text: str) -> bool:
    t = (text or "").strip()
    if re.search(r"\b\d{1,2}:\d{2}(?::\d{2})?\b", t):
        return True
    if t.startswith("[지표]"):
        return True
    return False


def _remove_timeline_noise(text: str) -> str:
    lines = [ln.strip() for ln in (text or "").splitlines()]
    kept = []
    for ln in lines:
        if not ln:
            continue
        if _looks_like_timeline(ln):
            continue
        kept.append(ln)
    return "\n".join(kept)[:18000]


def _sanitize_input_text(text: str) -> str:
    raw = (text or "").strip()
    if not raw:
        return ""

    raw = raw.replace("\r\n", "\n").replace("\r", "\n")
    if "<" in raw and ">" in raw:
        soup = BeautifulSoup(raw, "html.parser")
        raw = soup.get_text("\n", strip=True)

    raw = re.sub(r"<[^>]+>", " ", raw)
    raw = re.sub(r"https?://[^\s<>\"']+", " ", raw)
    raw = re.sub(r"\b(img|src|href|alt)\s*=\s*[^\s<>\"']+", " ", raw, flags=re.IGNORECASE)
    raw = re.sub(r"\[[^\]]*지표[^\]]*\]", " ", raw)
    raw = re.sub(r"[ \t]+", " ", raw)
    raw = re.sub(r"\n{3,}", "\n\n", raw)
    raw = raw.strip()
    return raw


def _split_text_chunks(text: str, chunk_size: int = 3200, overlap: int = 300) -> list[str]:
    clean = _clean_spaces(text)
    if len(clean) <= chunk_size:
        return [clean]

    chunks: list[str] = []
    start = 0
    step = max(1, chunk_size - overlap)
    while start < len(clean):
        end = min(len(clean), start + chunk_size)
        chunks.append(clean[start:end])
        if end >= len(clean):
            break
        start += step

    return chunks


def _source_preprocess(text: str, source_type: str) -> str:
    t = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    st = (source_type or "").upper()
    if not t:
        return t

    # Normalize large blank blocks and trim each line.
    t = re.sub(r"\n{3,}", "\n\n", t)
    raw_lines = [ln.strip() for ln in t.split("\n")]
    lines: list[str] = []
    for ln in raw_lines:
        if not ln:
            continue
        ln = re.sub(r"\s{2,}", " ", ln)
        ln = re.sub(r"(ㅋ|ㅎ){2,}", " ", ln)
        ln = re.sub(r"\.{3,}", ". ", ln)
        ln = re.sub(r"[!?]{2,}", " ", ln)
        ln = re.sub(r"[\u200b\ufeff]", " ", ln)
        if re.fullmatch(r"(?:#\S+\s*){1,}", ln):
            continue
        if re.search(r"(서이추|이웃추가|공감|댓글|문의|카톡|오픈채팅|링크는)", ln, flags=re.IGNORECASE):
            continue
        for phrase in _COLLOQUIAL_PHRASES:
            ln = ln.replace(phrase, " ")
        ln = re.sub(r"\s{2,}", " ", ln).strip()
        if len(ln) < 10:
            continue
        lines.append(ln)

    t = "\n".join(lines)

    if st == "YOUTUBE":
        # Remove common promo/link clutter frequently seen in description/transcript tails.
        t = re.sub(r"(구독|좋아요|알림\s*설정|멤버십|후원|레퍼럴|링크\s*[:：]).{0,180}", " ", t, flags=re.IGNORECASE)
        t = re.sub(r"#\w+", " ", t)
    elif st == "NAVERBLOG":
        t = re.sub(r"[ㅋㅎ]{2,}", " ", t)
        t = re.sub(r"(공감|댓글|이웃추가|서이추|광고|협찬|구독|좋아요|문의)\s*[0-9]*", " ", t, flags=re.IGNORECASE)
        t = re.sub(r"[.]{3,}", ". ", t)
        t = re.sub(r"(카톡|오픈채팅|링크는)\s*[^\n]{0,80}", " ", t, flags=re.IGNORECASE)

    t = re.sub(r"[ \t]+", " ", t)
    t = re.sub(r"\n{3,}", "\n\n", t).strip()
    return t[:18000]


_COLLOQUIAL_PHRASES = (
    "ㅋㅋ",
    "ㅎㅎ",
    "...",
    "…",
    "이 형님은",
    "그냥",
    "거대하네",
    "쌉바르는",
    "미쳤네",
    "겁나",
    "난리",
)
_CONCLUSION_BANNED_PATTERNS = (
    r"읽어볼",
    r"볼 만",
    r"가치가 있",
    r"추천",
    r"확인해보",
    r"시청해",
    r"정독",
)


def _fallback_structured_extraction(text: str) -> str:
    claims = _extract_claim_candidates(text, max_items=8)
    if not claims:
        claims = [_clean_spaces(text)[:140]] if _clean_spaces(text) else []
    blocks = []
    labels = ["인물", "사건", "숫자", "주장", "근거", "평가"]
    for idx, c in enumerate(claims):
        label = labels[min(idx, len(labels) - 1)]
        blocks.append(f"- {label}: {c}")
    return "\n".join(blocks) or "- 주장: 원문에서 구조화 포인트를 충분히 확보하지 못함"


def _parse_sections_text(text: str) -> tuple[str, list[str], str]:
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    section = "core"
    core_lines: list[str] = []
    point_lines: list[str] = []
    conclusion_lines: list[str] = []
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
    core = " ".join(core_lines).strip() or (text or "")[:320]
    points = [_strip_bullet(x) for x in point_lines if _strip_bullet(x)]
    conclusion = " ".join(conclusion_lines).strip() or "핵심 쟁점을 먼저 검증하는 실행 순서로 정리하면 좋습니다."
    return core, points, conclusion


def _detect_quality_issues(summary_text: str, source_text: str) -> list[str]:
    issues: list[str] = []
    s = summary_text or ""
    source = source_text or ""
    low = s.lower()

    if any(term in low for term in _QA_BANNED_TERMS):
        issues.append("금칙어/구어체 포함")

    _, points, conclusion = _parse_sections_text(s)
    # fallback-free direct check for templated endings
    conclusion_norm = _clean_spaces(conclusion)
    if conclusion_norm.startswith("핵심은 '") or conclusion_norm.startswith('핵심은 "'):
        issues.append("결론 템플릿 문구 사용")
    if _contains_banned_conclusion_phrase(conclusion_norm):
        issues.append("결론에 추천/가치판단 문구 포함")

    labels = []
    for p in points:
        line = _clean_spaces(_strip_bullet(p))
        if " - " in line:
            labels.append(line.split(" - ", 1)[0].strip().lower())
    if len(labels) != len(set(labels)):
        issues.append("주요포인트 라벨 중복")

    if s.count("\n") > _QA_MAX_NEWLINES:
        issues.append("줄바꿈 과다")

    if _has_long_overlap(s, source, min_len=_QA_MAX_COPY_SPAN):
        issues.append("원문 복사 흔적 과다")

    return issues


def _has_long_overlap(summary_text: str, source_text: str, min_len: int = 80) -> bool:
    a = _normalize_for_overlap(summary_text)
    b = _normalize_for_overlap(source_text)
    if len(a) < min_len or len(b) < min_len:
        return False
    for i in range(0, max(1, len(a) - min_len + 1), 5):
        seg = a[i : i + min_len]
        if len(seg) < min_len:
            break
        if seg in b:
            return True
    return False


def _normalize_for_overlap(text: str) -> str:
    x = _clean_spaces(text).lower()
    x = re.sub(r"[^0-9a-z가-힣% ]+", " ", x)
    x = re.sub(r"\s+", " ", x).strip()
    return x


def _hard_sanitize_summary(summary_text: str) -> str:
    core, points, conclusion = _parse_sections_text(summary_text)
    core = _clean_spaces(core)
    for term in _QA_BANNED_TERMS:
        core = core.replace(term, " ")
    core = _clean_spaces(core)

    fixed_points: list[str] = []
    for p in points:
        line = _clean_spaces(_strip_bullet(p))
        for term in _QA_BANNED_TERMS:
            line = line.replace(term, " ")
        line = _clean_spaces(line)
        if not line:
            continue
        fixed_points.append(_to_titled_point(line))
    fixed_points = _ensure_unique_point_labels(fixed_points[:10]) or ["핵심 포인트 - 핵심 내용을 간결히 정리했습니다."]

    conclusion = _clean_spaces(conclusion)
    for term in _QA_BANNED_TERMS:
        conclusion = conclusion.replace(term, " ")
    conclusion = _clean_spaces(conclusion)
    if conclusion.startswith("핵심은 '") or conclusion.startswith('핵심은 "') or _contains_banned_conclusion_phrase(conclusion):
        conclusion = _neutral_conclusion_from_core(core)

    point_block = "\n".join(f"- {p}" for p in fixed_points)
    return f"핵심요약\n{core}\n\n주요포인트\n{point_block}\n\n결론\n{conclusion}"


def _ensure_unique_point_labels(points: list[str]) -> list[str]:
    out: list[str] = []
    seen: dict[str, int] = {}
    for raw in points:
        p = _clean_spaces(_strip_bullet(raw))
        if not p:
            continue
        if " - " in p:
            label, body = p.split(" - ", 1)
        else:
            label, body = _infer_heading_from_text(p), p
        base = _clean_spaces(label)
        key = base.lower()
        seen[key] = seen.get(key, 0) + 1
        if seen[key] > 1:
            base = f"{base} {seen[key]}"
        out.append(f"{base} - {_clean_spaces(body)}")
    return out


def _build_factsheet(text: str) -> dict[str, Any]:
    buckets: dict[str, list[str]] = {
        "catalyst": [],
        "market_moves": [],
        "sentiment": [],
        "metaphors": [],
        "satire_targets": [],
        "general": [],
    }

    lines: list[str] = []
    for ln in (text or "").splitlines():
        c = _clean_fact_line(ln)
        if not c:
            continue
        if len(c) < 8:
            continue
        lines.append(c)
    if not lines:
        lines = [_clean_fact_line(s) for s in _split_sentences(text) if _clean_fact_line(s)]

    for ln in lines:
        category = _classify_fact_line(ln)
        buckets[category].append(ln)

    for key in buckets:
        buckets[key] = _dedupe_texts(buckets[key])[:6]

    thesis_source = (
        buckets["catalyst"]
        + buckets["market_moves"]
        + buckets["sentiment"]
        + buckets["general"]
    )
    thesis = thesis_source[0] if thesis_source else ""

    return {
        "thesis": thesis,
        **buckets,
    }


def _clean_fact_line(text: str) -> str:
    x = _clean_spaces(text)
    if not x:
        return ""
    x = x.replace('"', "")
    x = x.replace("'", "")
    x = x.replace("/", " ")
    x = x.replace("(", " ").replace(")", " ")
    for phrase in _COLLOQUIAL_PHRASES:
        x = x.replace(phrase, " ")
    x = re.sub(r"\s{2,}", " ", x)
    x = re.sub(r"[!?]{2,}", " ", x)
    x = re.sub(r"\s야$", "", x)
    x = _clean_spaces(x).strip(" ,.;:")
    return x


def _classify_fact_line(line: str) -> str:
    ln = _clean_spaces(line)
    if re.search(r"(제로영역|비유|애니|사이버포뮬라|은유)", ln, flags=re.IGNORECASE):
        return "metaphors"
    if re.search(r"(풍자|조롱|재용리|밈|요양원|희대의 명언|할아버지)", ln, flags=re.IGNORECASE):
        return "satire_targets"
    if re.search(r"(사유|원인|촉매|실적|발표|호재|악재|배경|계기)", ln, flags=re.IGNORECASE):
        return "catalyst"
    if re.search(r"(객장|심리|추격|fomo|지금와서|군중|본능|불안)", ln, flags=re.IGNORECASE):
        return "sentiment"
    if re.search(
        r"(코스피|코스닥|주가|상승|하락|급등|급락|돌파|%|하이닉스|삼성전자|엔비디아|\d+[,.]?\d*)",
        ln,
        flags=re.IGNORECASE,
    ):
        return "market_moves"
    return "general"


def _dedupe_texts(items: list[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for item in items:
        key = re.sub(r"\W+", "", _clean_spaces(item).lower())
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(_clean_spaces(item))
    return out


def _compose_heuristic_core(facts: dict[str, Any], body: str) -> str:
    catalyst = _first_or_empty(facts.get("catalyst", []))
    market = _first_or_empty(facts.get("market_moves", []))
    sentiment = _first_or_empty(facts.get("sentiment", []))
    metaphor = _first_or_empty(facts.get("metaphors", []))
    thesis = _clean_spaces(str(facts.get("thesis") or ""))

    lines: list[str] = []
    if catalyst and market:
        lines.append(
            f"{_trim_clause(catalyst, 70)}{_object_particle(catalyst)} 촉매로 {_trim_clause(market, 72)} 흐름이 나타났다."
        )
    elif market:
        lines.append(f"{_trim_clause(market, 75)} 흐름이 핵심 장면으로 제시된다.")
    elif catalyst:
        lines.append(f"{_trim_clause(catalyst, 75)}를 배경으로 반응이 확대되는 맥락이 제시된다.")
    elif thesis:
        lines.append(f"{_trim_clause(thesis, 78)}라는 메시지가 중심이다.")

    if sentiment:
        lines.append(f"현장에서는 {_trim_clause(sentiment, 70)} 등 추격 심리가 강조된다.")

    if metaphor:
        lines.append(
            f"작성자는 '{_trim_clause(metaphor, 22)}' 비유를 통해 {_infer_metaphor_meaning(metaphor)}를 강조한다."
        )

    if not lines:
        sents = _split_sentences(body)
        if sents:
            lines.append(f"{_trim_clause(sents[0], 90)}라는 맥락이 중심이다.")
        else:
            lines.append("핵심 주장과 근거가 짧게 제시된 글로, 시장 반응과 심리 묘사가 함께 등장한다.")

    return _clean_spaces(" ".join(lines))[:520]


def _compose_heuristic_points(facts: dict[str, Any], body: str) -> list[str]:
    points: list[str] = []
    catalyst = _join_lines(facts.get("catalyst", []), 2, 120)
    market = _join_lines(facts.get("market_moves", []), 2, 130)
    sentiment = _join_lines(facts.get("sentiment", []), 2, 120)
    metaphor = _first_or_empty(facts.get("metaphors", []))
    satire = _join_lines(facts.get("satire_targets", []), 2, 120)
    general = facts.get("general", []) or []

    if catalyst:
        points.append(f"촉매 - {catalyst}")
    if market:
        points.append(f"가격 반응 - {market}")
    if sentiment:
        points.append(f"현장 심리 - {sentiment}")
    if metaphor:
        meaning = _infer_metaphor_meaning(metaphor)
        points.append(f"비유의 의미 - '{_trim_clause(metaphor, 24)}'는 {meaning}를 뜻한다.")
    if satire:
        points.append(f"풍자 장치 - {satire}")

    for g in general[:2]:
        points.append(f"추가 맥락 - {_trim_clause(g, 130)}")

    if not points:
        sents = _split_sentences(body)
        if sents:
            points = [_to_titled_point(sents[0], fallback_heading="핵심 포인트")]
        else:
            points = ["핵심 포인트 - 본문 정보가 짧아 핵심 맥락 중심으로 정리했습니다."]
    return _ensure_unique_point_labels(points[:10])


def _compose_heuristic_conclusion(facts: dict[str, Any], body: str) -> str:
    has_market = bool(facts.get("market_moves"))
    has_sentiment = bool(facts.get("sentiment"))
    has_catalyst = bool(facts.get("catalyst"))
    has_metaphor = bool(facts.get("metaphors"))

    if has_market and has_sentiment:
        return "결론적으로 이 글의 주제는 실적 촉매로 촉발된 단기 급등 국면에서 투자 심리 과열이 함께 확대된다는 점이다."
    if has_catalyst and has_market:
        return "이 글의 결론은 촉매성 이슈가 가격 반응을 빠르게 키우며 시장 해석의 기준을 바꾼다는 데 있다."
    if has_metaphor:
        return "결론적으로 비유는 과열된 장세에서 판단보다 속도가 앞서는 시장 상태를 설명하는 핵심 장치로 쓰인다."

    sents = _split_sentences(body)
    if sents:
        return "결론은 글이 제시한 핵심 주장과 근거가 같은 방향의 메시지로 수렴한다는 점이다."
    return "결론적으로 핵심 정보가 제한적이지만, 글의 주제는 시장 반응과 심리의 연결을 강조하는 데 있다."


def _trim_clause(text: str, max_len: int) -> str:
    x = _clean_fact_line(text)
    if len(x) <= max_len:
        return x
    return x[:max_len].rstrip(" ,.;:")


def _join_lines(lines: list[str], max_items: int, max_len: int) -> str:
    picked = [_trim_clause(x, 75) for x in _dedupe_texts(lines)[:max_items]]
    joined = "; ".join([p for p in picked if p])
    return _trim_clause(joined, max_len)


def _first_or_empty(lines: list[str]) -> str:
    if not lines:
        return ""
    return _clean_spaces(lines[0])


def _infer_metaphor_meaning(text: str) -> str:
    t = _clean_spaces(text)
    if "제로영역" in t:
        return "가격 상승 속도가 판단 속도를 앞지르는 과열 구간"
    if "본능" in t:
        return "합리적 판단보다 감정이 앞서는 시장 상황"
    return "복잡한 시장 분위기를 직관적으로 설명하는 장치"


def _contains_banned_conclusion_phrase(text: str) -> bool:
    t = _clean_spaces(text)
    if not t:
        return False
    for p in _CONCLUSION_BANNED_PATTERNS:
        if re.search(p, t, flags=re.IGNORECASE):
            return True
    return False


def _neutral_conclusion_from_core(core: str) -> str:
    c = _clean_spaces(core)
    if not c:
        return "결론적으로 이 글의 주제는 핵심 주장과 근거가 동일한 방향으로 수렴한다는 점이다."
    c = re.sub(r"[\"'`]", "", c)
    c = c[:120].rstrip(" ,.;:")
    return f"결론적으로 이 글의 주제는 {c}라는 점이다."


def _object_particle(text: str) -> str:
    t = _clean_spaces(text)
    if not t:
        return "를"
    last = t[-1]
    code = ord(last)
    if 0xAC00 <= code <= 0xD7A3:
        has_batchim = (code - 0xAC00) % 28 != 0
        return "을" if has_batchim else "를"
    return "를"


def _extract_claim_candidates(text: str, max_items: int = 10) -> list[str]:
    raw_parts = re.split(r"(?<=[.!?。！？])\s+|\n+", text or "")
    sentences: list[str] = []
    for p in raw_parts:
        p = _clean_spaces(p)
        if not p:
            continue
        if len(p) < 8:
            continue
        if _looks_like_timeline(p):
            continue
        sentences.append(p)
    if not sentences:
        return []
    picked: list[str] = []
    for s in sentences:
        if len(picked) >= max_items:
            break
        has_number = bool(re.search(r"\d", s))
        has_claim_word = any(k in s for k in ("핵심", "결론", "의미", "이유", "증가", "감소", "영향", "전망", "근거", "따라서"))
        if not (has_number or has_claim_word):
            continue
        if any(_too_similar(s, p) for p in picked):
            continue
        picked.append(s[:170])

    if not picked:
        return [s[:170] for s in sentences[:max_items]]
    return picked


def _to_titled_point(text: str, fallback_heading: str = "핵심 포인트") -> str:
    p = _clean_spaces(_strip_bullet(text))
    if not p:
        return f"{fallback_heading} - 내용 없음"

    if " - " in p:
        left, right = p.split(" - ", 1)
        left = _clean_spaces(left)[:18]
        right = _clean_spaces(right)
        if left and right:
            return f"{left} - {right}"

    heading = _infer_heading_from_text(p, fallback_heading=fallback_heading)
    return f"{heading} - {p}"


def _infer_heading_from_text(text: str, fallback_heading: str = "핵심 포인트") -> str:
    t = _clean_spaces(text)
    if not t:
        return fallback_heading

    rule_map = [
        ("손흥민|인물|대표|CEO|저자|작성자|회장", "인물 이슈"),
        ("주가|상승|하락|급등|급락|코스피|수익|매출|이익|퍼센트|%", "수치와 흐름"),
        ("원인|배경|이유|근거|때문|영향", "배경과 근거"),
        ("전망|계획|전략|방향|포인트", "전망과 전략"),
        ("결론|요약|정리|핵심", "핵심 정리"),
        ("경고|리스크|주의|위험|빚투", "리스크 경고"),
        ("정책|규제|법|제도", "정책 변화"),
    ]
    for pattern, label in rule_map:
        if re.search(pattern, t, flags=re.IGNORECASE):
            return label

    head = re.split(r"[,.:;()\[\]{}]", t)[0]
    head = _clean_spaces(head)
    if len(head) > 14:
        head = head[:14].rstrip()
    if len(head) < 4:
        return fallback_heading
    return head
