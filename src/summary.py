from bs4 import BeautifulSoup
from openai import OpenAI

from .models import FeedItem


class Summarizer:
    def __init__(self, api_key: str, model: str):
        self.client = OpenAI(api_key=api_key)
        self.model = model

    @staticmethod
    def _plain_text(html: str) -> str:
        if not html:
            return ""
        soup = BeautifulSoup(html, "html.parser")
        text = soup.get_text(" ", strip=True)
        return text[:4000]

    def summarize(self, item: FeedItem) -> str:
        body = self._plain_text(item.summary_html)
        if not body:
            return "요약할 본문이 부족합니다. 링크에서 원문을 확인해주세요."

        prompt = (
            "아래 콘텐츠를 한국어로 짧게 요약해줘.\\n"
            "형식:\\n"
            "- 한줄요약: ...\\n"
            "- 핵심포인트: 3개\\n"
            "- 추천행동: 1개\\n\\n"
            f"제목: {item.title}\\n"
            f"본문: {body}"
        )

        try:
            resp = self.client.responses.create(
                model=self.model,
                input=prompt,
                temperature=0.2,
            )
            text = (resp.output_text or "").strip()
            return text or "요약 생성 실패"
        except Exception:
            # Fallback keeps the pipeline alive when API errors occur.
            preview = body[:280]
            return f"한줄요약: {preview}..."
