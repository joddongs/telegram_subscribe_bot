from __future__ import annotations

import re
from datetime import datetime
from urllib.parse import parse_qs, urlparse

import feedparser
import trafilatura
from bs4 import BeautifulSoup

from app.core.http import HttpClient
from app.db.models import Source
from app.sources.collector_types import NewItem
from app.sources.collectors.base import Collector
from app.sources.parser_utils import parse_datetime


class NaverBlogCollector(Collector):
    def __init__(self, http: HttpClient):
        self.http = http

    async def fetch_new_items(self, source: Source, since: datetime | None) -> list[NewItem]:
        parsed = feedparser.parse(source.canonical_url)
        items: list[NewItem] = []

        for entry in getattr(parsed, "entries", [])[:10]:
            link = (entry.get("link") or "").strip()
            if not link:
                continue
            ext_id = _extract_log_no(link) or link
            published = parse_datetime(entry.get("published") or entry.get("updated"))
            if since and published and published <= since:
                continue

            body = await self._extract_body(link)
            title = (entry.get("title") or "(no title)").strip()
            summary_html = entry.get("summary") or ""
            summary_text = BeautifulSoup(summary_html, "html.parser").get_text(" ", strip=True)
            text = _clean_blog_text(body or summary_text or title)
            items.append(
                NewItem(
                    external_id=str(ext_id),
                    url=link,
                    title=title,
                    published_at=published,
                    content_text=text,
                    content_excerpt=(text or "")[:9000],
                    meta_json={"source": "naver_blog"},
                )
            )
        return items

    async def fetch_item_by_url(self, url: str) -> NewItem:
        blog_id, log_no, canonical_url = parse_naver_post_url(url)
        html = await self.http.get_text(_to_mobile_url(canonical_url))
        body = _extract_naver_body_by_dom(html)
        if not body:
            extracted = trafilatura.extract(html, include_comments=False, include_tables=False) or ""
            body = extracted.strip()

        soup = BeautifulSoup(html, "lxml")
        title = (
            (soup.select_one('meta[property="og:title"]') or {}).get("content", "")
            if soup
            else ""
        )
        if not title:
            title = (soup.title.string if soup and soup.title and soup.title.string else "").strip()
        if not title:
            title = f"네이버 블로그 글 ({blog_id})"

        text = _clean_blog_text(body or title)
        return NewItem(
            external_id=log_no or canonical_url,
            url=canonical_url,
            title=title.strip(),
            published_at=None,
            content_text=text,
            content_excerpt=(text or "")[:9000],
            meta_json={"source": "naver_blog", "blog_id": blog_id},
        )

    async def _extract_body(self, url: str) -> str:
        try:
            candidates = [_to_mobile_url(url), url]
            for candidate in candidates:
                html = await self.http.get_text(candidate)
                by_dom = _extract_naver_body_by_dom(html)
                if by_dom:
                    return by_dom

                extracted = trafilatura.extract(html, include_comments=False, include_tables=False)
                if extracted:
                    return extracted.strip()
            return ""
        except Exception:
            return ""


def _extract_log_no(url: str) -> str | None:
    parts = [p for p in url.split("/") if p]
    if not parts:
        return None
    tail = parts[-1]
    return tail if tail.isdigit() else None


def _to_mobile_url(url: str) -> str:
    u = (url or "").strip()
    if "m.blog.naver.com/" in u:
        return u
    return u.replace("://blog.naver.com/", "://m.blog.naver.com/")


def _extract_naver_body_by_dom(html: str) -> str:
    soup = BeautifulSoup(html or "", "lxml")
    for selector in (
        "div.se-main-container",
        "div#postViewArea",
        "div.post_ct",
        "div#post-view",
        "div#viewTypeSelector",
    ):
        node = soup.select_one(selector)
        if not node:
            continue
        text = "\n".join(s.strip() for s in node.stripped_strings if s and s.strip())
        text = _clean_blog_text(text)
        if len(text) >= 80:
            return text
    return ""


def _clean_blog_text(text: str) -> str:
    x = (text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not x:
        return ""

    x = x.replace("\u00a0", " ")
    x = re.sub(r"[\u200b\ufeff]", " ", x)
    x = re.sub(r"<[^>]+>", " ", x)
    x = re.sub(r"https?://[^\s<>\"']+", " ", x, flags=re.IGNORECASE)
    x = re.sub(r"\b(img|src|href|alt)\s*=\s*[^\s<>\"']+", " ", x, flags=re.IGNORECASE)

    lines: list[str] = []
    for raw in x.split("\n"):
        ln = raw.strip()
        if not ln:
            continue
        if re.fullmatch(r"(?:#\S+\s*){1,}", ln):
            continue
        if re.search(r"(서이추|이웃추가|공감|댓글|문의|카톡|오픈채팅|링크는|태그)", ln, flags=re.IGNORECASE):
            continue
        ln = re.sub(r"(ㅋ|ㅎ){2,}", " ", ln)
        ln = re.sub(r"[.]{3,}", ". ", ln)
        for phrase in ("미쳤네", "겁나", "난리", "이 형님은", "쌉바르는"):
            ln = ln.replace(phrase, " ")
        ln = re.sub(r"\s{2,}", " ", ln).strip()
        if len(ln) < 8:
            continue
        lines.append(ln)

    out = "\n".join(lines)
    out = re.sub(r"[ \t]+", " ", out)
    out = re.sub(r"\n{3,}", "\n\n", out).strip()
    return out[:12000]


def parse_naver_post_url(url: str) -> tuple[str, str | None, str]:
    value = (url or "").strip()
    parsed = urlparse(value)
    host = parsed.netloc.lower()
    if "blog.naver.com" not in host:
        raise ValueError("네이버 블로그 링크가 아닙니다.")

    query = parse_qs(parsed.query or "")
    path = parsed.path.strip("/")
    parts = [p for p in path.split("/") if p]

    blog_id = ""
    log_no: str | None = None

    if parts and parts[0].lower() == "postview.naver":
        blog_id = (query.get("blogId", [""])[0] or "").strip()
        log_no = (query.get("logNo", [""])[0] or "").strip() or None
    elif len(parts) >= 2:
        blog_id = parts[0].strip()
        log_no = parts[1].strip()
    elif len(parts) == 1 and parts[0]:
        raise ValueError("개별 글 링크가 필요합니다. 블로그 홈 URL은 요약할 수 없습니다.")
    else:
        raise ValueError("유효한 네이버 블로그 글 링크가 아닙니다.")

    if not blog_id:
        raise ValueError("blogId를 확인할 수 없습니다.")

    canonical = f"https://m.blog.naver.com/{blog_id}"
    if log_no:
        canonical = f"{canonical}/{log_no}"
    return blog_id, log_no, canonical
