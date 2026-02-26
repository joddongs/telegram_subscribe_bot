from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Awaitable, Callable
from urllib.parse import urlparse

import feedparser
import httpx
from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, ReplyKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from app.bot.formatting import render_item_message
from app.db.models import Delivery, Source, SourceType, Subscription, User
from app.db.session import get_session
from app.pipeline.on_demand import OnDemandSummaryResult
from app.sources.resolver import ResolvedSource, resolve_source

PENDING_KEY = "pending_mode"

MODE_YOUTUBE = "youtube"
MODE_BLOG = "blog"
MODE_SUMMARIZE = "summarize"

BTN_ADD_YOUTUBE = "▶️ Add YouTube"
BTN_ADD_BLOG = "📝 Add Naver Blog"
BTN_MY_SUBS = "📋 My Subscriptions"
BTN_SUMMARIZE = "🧠 링크 요약"
BTN_CANCEL = "❌ Cancel"
CB_REMOVE_PREFIX = "sub:rm:"


@dataclass
class HandlerDeps:
    on_poll_now: Callable[[], Awaitable[None]]
    on_demand_summarize: Callable[[str], Awaitable[OnDemandSummaryResult]] | None = None


class BotHandlers:
    def __init__(self, deps: HandlerDeps):
        self.deps = deps

    async def start(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not update.effective_chat or not update.message:
            return
        chat_id = int(update.effective_chat.id)
        with get_session() as session:
            _ensure_user(session, chat_id)
            session.commit()

        self._clear_ui_state(context)
        await update.message.reply_text("무엇을 할까요?", reply_markup=self._home_keyboard())

    async def add(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not update.effective_chat or not update.message:
            return
        if not context.args:
            await update.message.reply_text("예: /add https://www.youtube.com/channel/<id>", reply_markup=self._home_keyboard())
            return

        chat_id = int(update.effective_chat.id)
        await self._add_source_from_input(chat_id, context.args[0], update, context)

    async def summarize_link(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not update.effective_chat or not update.message:
            return
        raw = " ".join(context.args).strip() if context.args else ""
        if not raw:
            context.user_data[PENDING_KEY] = MODE_SUMMARIZE
            await update.message.reply_text(
                "요약할 링크를 입력해주세요.\n"
                "- YouTube 개별 영상 링크\n"
                "- 네이버 블로그 개별 글 링크\n\n"
                "예: /summarize https://www.youtube.com/watch?v=xxxx",
                reply_markup=self._cancel_keyboard(),
            )
            return
        await self._summarize_url_from_input(raw, update, context)

    async def list_subs(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not update.effective_chat or not update.message:
            return
        chat_id = int(update.effective_chat.id)
        with get_session() as session:
            user = session.scalar(select(User).where(User.telegram_chat_id == chat_id))
            if user is None:
                await update.message.reply_text("먼저 /start 를 실행하세요")
                return
            text, inline_kb = self._build_subscription_panel(session, user.id)
        await update.message.reply_text(text, reply_markup=inline_kb)

    async def cancel(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not update.message:
            return
        self._clear_ui_state(context)
        await update.message.reply_text("취소했어요.", reply_markup=self._home_keyboard())

    async def remove(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        await self._set_active(update, context, active=False, hard_remove=True)

    async def pause(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        await self._set_active(update, context, active=False, hard_remove=False)

    async def resume(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        await self._set_active(update, context, active=True, hard_remove=False)

    async def status(self, update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
        if not update.effective_chat or not update.message:
            return
        chat_id = int(update.effective_chat.id)
        with get_session() as session:
            user = session.scalar(select(User).where(User.telegram_chat_id == chat_id))
            if user is None:
                await update.message.reply_text("먼저 /start")
                return

            active_count = session.scalar(
                select(func.count(Subscription.id)).where(
                    Subscription.user_id == user.id,
                    Subscription.is_active.is_(True),
                )
            )
            recent_delivery = session.scalar(
                select(Delivery.sent_at)
                .where(Delivery.user_id == user.id)
                .order_by(desc(Delivery.id))
                .limit(1)
            )
            recent_source_checked = session.scalar(
                select(func.max(Source.last_checked_at))
                .join(Subscription, Subscription.source_id == Source.id)
                .where(Subscription.user_id == user.id)
            )

            await update.message.reply_text(
                f"active_subscriptions={active_count or 0}\n"
                f"recent_source_checked={recent_source_checked}\n"
                f"recent_delivery={recent_delivery}",
                reply_markup=self._home_keyboard(),
            )

    async def check_now(self, update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
        await self.deps.on_poll_now()
        if update.message:
            await update.message.reply_text("poll 완료", reply_markup=self._home_keyboard())

    async def on_text_input(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not update.effective_chat or not update.message:
            return

        chat_id = int(update.effective_chat.id)
        text = (update.message.text or "").strip()
        if not text:
            return

        if text in {"/cancel", BTN_CANCEL}:
            self._clear_ui_state(context)
            await update.message.reply_text("취소했어요.", reply_markup=self._home_keyboard())
            return

        pending = context.user_data.get(PENDING_KEY)

        if pending is None:
            normalized = self._normalize_button_text(text)

            if normalized == "add youtube":
                context.user_data[PENDING_KEY] = MODE_YOUTUBE
                await update.message.reply_text(
                    "유튜브 채널 URL 또는 핸들을 입력해주세요.\n"
                    "예: https://www.youtube.com/@channelname 또는 @channelname\n\n/cancel to cancel",
                    reply_markup=self._cancel_keyboard(),
                )
                return

            if normalized == "add blog":
                context.user_data[PENDING_KEY] = MODE_BLOG
                await update.message.reply_text(
                    "네이버 블로그 ID 또는 URL을 입력해주세요.\n예: blogid 또는 https://blog.naver.com/blogid\n\n/cancel to cancel",
                    reply_markup=self._cancel_keyboard(),
                )
                return

            if normalized == "my subscriptions":
                await self.list_subs(update, context)
                return

            if normalized == "summarize link":
                context.user_data[PENDING_KEY] = MODE_SUMMARIZE
                await update.message.reply_text(
                    "요약할 링크를 입력해주세요.\n"
                    "- YouTube 개별 영상 링크\n"
                    "- 네이버 블로그 개별 글 링크\n\n/cancel to cancel",
                    reply_markup=self._cancel_keyboard(),
                )
                return

            return

        expected_type = None
        if pending == MODE_BLOG:
            expected_type = SourceType.NAVERBLOG
        elif pending == MODE_YOUTUBE:
            expected_type = SourceType.YOUTUBE

        if pending == MODE_SUMMARIZE:
            await self._summarize_url_from_input(text, update, context)
            return

        await self._add_source_from_input(chat_id, text, update, context, expected_type=expected_type)

    async def on_callback(self, update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
        if not update.callback_query or not update.effective_chat:
            return
        query = update.callback_query
        await query.answer()
        data = query.data or ""
        if not data.startswith(CB_REMOVE_PREFIX):
            return

        try:
            sub_id = int(data.replace(CB_REMOVE_PREFIX, "", 1))
        except ValueError:
            return

        chat_id = int(update.effective_chat.id)
        with get_session() as session:
            user = session.scalar(select(User).where(User.telegram_chat_id == chat_id))
            if user is None:
                return
            sub = session.scalar(
                select(Subscription).where(
                    Subscription.id == sub_id,
                    Subscription.user_id == user.id,
                )
            )
            if sub is not None:
                session.delete(sub)
                session.commit()
            text_out, inline_kb = self._build_subscription_panel(session, user.id)
        await query.edit_message_text(text_out, reply_markup=inline_kb)

    async def _add_source_from_input(
        self,
        chat_id: int,
        raw: str,
        update: Update,
        context: ContextTypes.DEFAULT_TYPE,
        expected_type: SourceType | None = None,
    ) -> None:
        last_exc: Exception | None = None
        resolved: ResolvedSource | None = None
        for candidate in self._extract_candidates(raw):
            try:
                resolved = await self._resolve_source_with_fallback(candidate, expected_type)
                break
            except Exception as exc:
                last_exc = exc
                continue

        if resolved is None:
            exc = last_exc or ValueError("지원 소스 아님")
            await update.message.reply_text(f"지원 소스 아님: {exc}", reply_markup=self._cancel_keyboard())
            return

        if expected_type is not None and resolved.type != expected_type:
            await update.message.reply_text(
                f"선택한 유형과 다릅니다. ({expected_type.value} 필요)",
                reply_markup=self._cancel_keyboard(),
            )
            return
        if resolved.type == SourceType.TELEGRAM_CHANNEL:
            await update.message.reply_text(
                "텔레그램 채널 구독은 현재 지원하지 않습니다. 유튜브/네이버 블로그만 지원합니다.",
                reply_markup=self._home_keyboard(),
            )
            return

        with get_session() as session:
            user = _ensure_user(session, chat_id)
            source = session.scalar(
                select(Source).where(Source.type == resolved.type, Source.identifier == resolved.identifier)
            )
            if source is None:
                source_title = self._guess_source_title(
                    source_type=resolved.type,
                    canonical_url=resolved.canonical_url,
                    identifier=resolved.identifier,
                )
                source = Source(
                    type=resolved.type,
                    identifier=resolved.identifier,
                    canonical_url=resolved.canonical_url,
                    title=source_title,
                    is_active=True,
                )
                session.add(source)
                session.flush()
            elif not source.title:
                source.title = self._guess_source_title(
                    source_type=resolved.type,
                    canonical_url=resolved.canonical_url,
                    identifier=resolved.identifier,
                )

            sub = session.scalar(
                select(Subscription).where(
                    Subscription.user_id == user.id,
                    Subscription.source_id == source.id,
                )
            )
            if sub is None:
                session.add(Subscription(user_id=user.id, source_id=source.id, is_active=True))
            else:
                sub.is_active = True
            session.commit()

        self._clear_ui_state(context)
        await update.message.reply_text(
            f"추가됨: {resolved.type.value} {self._display_name(source.title, resolved.identifier)}",
            reply_markup=self._home_keyboard(),
        )

    def _build_subscription_panel(
        self,
        session: Session,
        user_id: int,
    ) -> tuple[str, InlineKeyboardMarkup]:
        rows = session.execute(
            select(Subscription, Source)
            .join(Source, Source.id == Subscription.source_id)
            .where(Subscription.user_id == user_id)
            .order_by(Subscription.id)
        ).all()

        if not rows:
            return ("등록된 구독이 없습니다.", InlineKeyboardMarkup([]))

        yt_lines: list[str] = []
        blog_lines: list[str] = []
        delete_rows: list[list[InlineKeyboardButton]] = []

        for idx, (sub, src) in enumerate(rows, start=1):
            name = self._display_name(src.title, src.identifier)
            line = f"{idx}. {name}"
            if src.type == SourceType.YOUTUBE:
                yt_lines.append(line)
                icon = "▶️"
            elif src.type == SourceType.NAVERBLOG:
                blog_lines.append(line)
                icon = "📝"
            else:
                # Legacy telegram subscriptions can be removed via inline button.
                icon = "✈️"

            delete_rows.append(
                [
                    InlineKeyboardButton(
                        text=f"❌ {icon} {name}"[:64],
                        callback_data=f"{CB_REMOVE_PREFIX}{sub.id}",
                    )
                ]
            )

        parts = ["📋 My Subscriptions"]
        if yt_lines:
            parts.append("\n▶️ YouTube\n" + "\n".join(yt_lines))
        if blog_lines:
            parts.append("\n📝 Naver Blog\n" + "\n".join(blog_lines))

        return ("\n".join(parts), InlineKeyboardMarkup(delete_rows))

    def _home_keyboard(self) -> ReplyKeyboardMarkup:
        return self._reply_keyboard(
            [
                [BTN_ADD_YOUTUBE, BTN_ADD_BLOG],
                [BTN_MY_SUBS, BTN_SUMMARIZE],
            ]
        )

    def _cancel_keyboard(self) -> ReplyKeyboardMarkup:
        return self._reply_keyboard([[BTN_CANCEL]])

    def _reply_keyboard(self, rows: list[list[str]]) -> ReplyKeyboardMarkup:
        return ReplyKeyboardMarkup(rows, resize_keyboard=True, is_persistent=True)

    def _clear_ui_state(self, context: ContextTypes.DEFAULT_TYPE) -> None:
        context.user_data.pop(PENDING_KEY, None)

    async def _resolve_source_with_fallback(
        self,
        raw: str,
        expected_type: SourceType | None,
    ) -> ResolvedSource:
        text = raw.strip()
        try:
            return resolve_source(text)
        except Exception:
            pass

        should_try_youtube = expected_type == SourceType.YOUTUBE or _looks_like_youtube_handle_input(text)
        if should_try_youtube:
            resolved = await self._resolve_youtube_handle(text)
            if resolved is not None:
                return resolved

        raise ValueError("지원 소스 아님 또는 유튜브 채널 식별 실패")

    async def _resolve_youtube_handle(self, raw: str) -> ResolvedSource | None:
        value = raw.strip()
        if not value:
            return None

        if not value.startswith("http://") and not value.startswith("https://"):
            handle = value.lstrip("@")
            if not handle:
                return None
            value = f"https://www.youtube.com/@{handle}"

        parsed = urlparse(value)
        host = parsed.netloc.lower()
        if "youtube.com" not in host:
            return None

        m = re.match(r"^/@([A-Za-z0-9_.-]+)/?$", parsed.path or "")
        if not m:
            return None

        handle = m.group(1)
        channel_url = f"https://www.youtube.com/@{handle}"
        try:
            async with httpx.AsyncClient(timeout=12.0, follow_redirects=True) as client:
                resp = await client.get(channel_url)
                resp.raise_for_status()
                html = resp.text
        except Exception:
            return None

        channel_id_match = (
            re.search(r'"channelId":"(UC[a-zA-Z0-9_-]{20,})"', html)
            or re.search(r'"externalId":"(UC[a-zA-Z0-9_-]{20,})"', html)
            or re.search(r'"browseId":"(UC[a-zA-Z0-9_-]{20,})"', html)
            or re.search(r"channel_id=([A-Za-z0-9_-]+)", html)
            or re.search(r"feeds/videos\\.xml\\?channel_id=([A-Za-z0-9_-]+)", html)
        )
        if not channel_id_match:
            return None

        channel_id = channel_id_match.group(1)
        title_match = re.search(r'<meta property="og:title" content="([^"]+)"', html)
        title = title_match.group(1).strip() if title_match else None
        return ResolvedSource(
            type=SourceType.YOUTUBE,
            identifier=channel_id,
            canonical_url=f"https://www.youtube.com/feeds/videos.xml?channel_id={channel_id}",
            title=title,
        )

    def _guess_source_title(self, source_type: SourceType, canonical_url: str, identifier: str) -> str:
        if source_type in {SourceType.YOUTUBE, SourceType.NAVERBLOG}:
            try:
                parsed = feedparser.parse(canonical_url)
                title = (parsed.feed.get("title") or "").strip()
                if title:
                    return title
            except Exception:
                pass
        if source_type == SourceType.TELEGRAM_CHANNEL:
            return f"@{identifier}"
        return identifier

    def _display_name(self, title: str | None, identifier: str) -> str:
        return (title or identifier or "(no title)").strip()

    def _normalize_button_text(self, text: str) -> str:
        t = text.strip().lower()
        if "my subscriptions" in t:
            return "my subscriptions"
        if "구독" in text and "목록" in text:
            return "my subscriptions"
        if "summarize" in t and "link" in t:
            return "summarize link"
        if "요약" in text and ("링크" in text or "link" in t):
            return "summarize link"
        if "add" in t and "youtube" in t:
            return "add youtube"
        if ("add" in t and "blog" in t) or "naver blog" in t or ("네이버" in text and "블로그" in text):
            return "add blog"
        return t

    def _extract_candidates(self, raw: str) -> list[str]:
        text = (raw or "").strip()
        if not text:
            return []

        patterns = [
            r"https?://[^\s]+",
            r"(?:www\.)?youtube\.com/[^\s]+",
            r"(?:www\.)?m\.youtube\.com/[^\s]+",
            r"(?:www\.)?t\.me/[^\s]+",
            r"(?:www\.)?blog\.naver\.com/[^\s]+",
            r"@[A-Za-z0-9_.-]{3,}",
        ]
        found: list[str] = []
        for p in patterns:
            found.extend(re.findall(p, text, flags=re.IGNORECASE))

        cleaned = [self._clean_candidate(x) for x in found]
        cleaned = [x for x in cleaned if x]

        if not cleaned:
            cleaned = [self._clean_candidate(text)]

        dedup: list[str] = []
        seen = set()
        for c in cleaned:
            key = c.lower()
            if key in seen:
                continue
            seen.add(key)
            dedup.append(c)
        return dedup

    def _clean_candidate(self, value: str) -> str:
        v = (value or "").strip()
        v = v.strip("()[]{}<>\"'`.,!?;:|")
        while v.endswith((").", "),", "].", "],")):
            v = v[:-2]
        return v

    async def _set_active(
        self,
        update: Update,
        context: ContextTypes.DEFAULT_TYPE,
        active: bool,
        hard_remove: bool,
    ) -> None:
        if not update.effective_chat or not update.message:
            return
        if not context.args:
            await update.message.reply_text("예: /pause 1 또는 /pause all")
            return

        chat_id = int(update.effective_chat.id)
        target = context.args[0].strip()
        with get_session() as session:
            user = session.scalar(select(User).where(User.telegram_chat_id == chat_id))
            if user is None:
                await update.message.reply_text("먼저 /start")
                return

            rows = session.execute(
                select(Subscription, Source)
                .join(Source, Source.id == Subscription.source_id)
                .where(Subscription.user_id == user.id)
                .order_by(Subscription.id)
            ).all()

            changed = 0
            if target == "all":
                for sub, _ in rows:
                    if hard_remove:
                        session.delete(sub)
                    else:
                        sub.is_active = active
                    changed += 1
            else:
                if target.startswith("http://") or target.startswith("https://"):
                    for sub, src in rows:
                        if src.canonical_url == target:
                            if hard_remove:
                                session.delete(sub)
                            else:
                                sub.is_active = active
                            changed += 1
                else:
                    try:
                        idx = int(target) - 1
                    except ValueError:
                        await update.message.reply_text("index 숫자 또는 url을 입력하세요")
                        return
                    if idx < 0 or idx >= len(rows):
                        await update.message.reply_text("index 없음")
                        return
                    sub, _ = rows[idx]
                    if hard_remove:
                        session.delete(sub)
                    else:
                        sub.is_active = active
                    changed = 1

                if changed == 0:
                    await update.message.reply_text("대상 구독을 찾지 못했습니다.")
                    return

            session.commit()

        await update.message.reply_text(f"변경 완료: {changed}")

    async def _summarize_url_from_input(
        self,
        raw: str,
        update: Update,
        context: ContextTypes.DEFAULT_TYPE,
    ) -> None:
        if not update.message:
            return
        if self.deps.on_demand_summarize is None:
            await update.message.reply_text("링크 요약 기능이 아직 활성화되지 않았습니다.", reply_markup=self._home_keyboard())
            return

        candidates = [self._normalize_link_candidate(c) for c in self._extract_candidates(raw)]
        candidates = [c for c in candidates if c.startswith("http://") or c.startswith("https://")]
        if not candidates:
            await update.message.reply_text(
                "유효한 링크를 찾지 못했습니다.\n"
                "YouTube 개별 영상 또는 네이버 블로그 개별 글 링크를 보내주세요.",
                reply_markup=self._cancel_keyboard(),
            )
            return

        await update.message.reply_text("링크를 분석하고 요약 중입니다...", reply_markup=self._cancel_keyboard())
        last_exc: Exception | None = None
        for candidate in candidates:
            try:
                result = await self.deps.on_demand_summarize(candidate)
                self._clear_ui_state(context)
                await update.message.reply_text(
                    render_item_message(result.source_title, result.title, result.url, result.summary_text),
                    parse_mode=ParseMode.HTML,
                    disable_web_page_preview=False,
                    reply_markup=self._home_keyboard(),
                )
                return
            except Exception as exc:
                last_exc = exc
                continue

        await update.message.reply_text(
            f"요약 실패: {last_exc or '지원 링크가 아닙니다.'}",
            reply_markup=self._home_keyboard(),
        )

    def _normalize_link_candidate(self, value: str) -> str:
        v = (value or "").strip()
        if not v:
            return ""
        if v.startswith("www.youtube.com/") or v.startswith("youtube.com/"):
            return "https://" + v
        if v.startswith("m.youtube.com/") or v.startswith("youtu.be/"):
            return "https://" + v
        if v.startswith("blog.naver.com/") or v.startswith("m.blog.naver.com/"):
            return "https://" + v
        return v


def _ensure_user(session: Session, chat_id: int) -> User:
    user = session.scalar(select(User).where(User.telegram_chat_id == chat_id))
    if user is None:
        user = User(telegram_chat_id=chat_id, timezone="Asia/Seoul", mode="both", digest_enabled=True)
        session.add(user)
        session.flush()
    return user


def _looks_like_youtube_handle_input(text: str) -> bool:
    t = (text or "").strip().lower()
    return t.startswith("@") or "youtube.com/@" in t or "www.youtube.com/@" in t or "m.youtube.com/@" in t
