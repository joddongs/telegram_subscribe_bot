from telegram import Update
from telegram.ext import ContextTypes

from .db import Database
from .feed import detect_source_title, fetch_latest_items, normalize_source_url
from .summary import Summarizer


class BotHandlers:
    def __init__(self, db: Database, summarizer: Summarizer, admin_chat_id: int):
        self.db = db
        self.summarizer = summarizer
        self.admin_chat_id = admin_chat_id

    async def start(self, update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
        if not update.message:
            return
        await update.message.reply_text(
            "사용법:\n"
            "/add <url> - RSS/YouTube 채널 추가\n"
            "/list - 구독 목록\n"
            "/remove <id> - 구독 삭제\n"
            "/check - 수동 업데이트 확인"
        )

    async def add(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not update.message:
            return
        if not context.args:
            await update.message.reply_text("예: /add https://example.com/rss.xml")
            return

        raw_url = context.args[0]
        try:
            source_type, source_url = normalize_source_url(raw_url)
            title = detect_source_title(source_url)
            ok = self.db.add_subscription(source_type, source_url, title)
            if ok:
                await update.message.reply_text(f"추가됨: {title}")
            else:
                await update.message.reply_text("이미 등록된 소스입니다.")
        except Exception as e:
            await update.message.reply_text(f"추가 실패: {e}")

    async def list_subs(self, update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
        if not update.message:
            return

        subs = self.db.list_subscriptions()
        if not subs:
            await update.message.reply_text("등록된 구독이 없습니다.")
            return

        lines = [f"{s.id}. [{s.source_type}] {s.title}\n{s.source_url}" for s in subs]
        await update.message.reply_text("\n\n".join(lines))

    async def remove(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not update.message:
            return
        if not context.args:
            await update.message.reply_text("예: /remove 1")
            return

        try:
            sub_id = int(context.args[0])
        except ValueError:
            await update.message.reply_text("숫자 ID를 입력하세요.")
            return

        ok = self.db.remove_subscription(sub_id)
        await update.message.reply_text("삭제 완료" if ok else "해당 ID 없음")

    async def check(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        await self._check_and_notify(context)
        if update.message:
            await update.message.reply_text("체크 완료")

    async def scheduled_check(self, context: ContextTypes.DEFAULT_TYPE) -> None:
        await self._check_and_notify(context)

    async def _check_and_notify(self, context: ContextTypes.DEFAULT_TYPE) -> None:
        subs = self.db.list_subscriptions()

        for sub in subs:
            try:
                items = fetch_latest_items(sub.source_url, limit=3)
                for item in reversed(items):
                    if self.db.is_seen(sub.source_url, item.item_id):
                        continue

                    summary = self.summarizer.summarize(item)
                    msg = (
                        f"[{item.source_title}]\\n"
                        f"제목: {item.title}\\n"
                        f"발행: {item.published or '-'}\\n"
                        f"링크: {item.link or '-'}\\n\\n"
                        f"{summary}"
                    )
                    await context.bot.send_message(chat_id=self.admin_chat_id, text=msg)
                    self.db.mark_seen(sub.source_url, item.item_id)
            except Exception as e:
                await context.bot.send_message(
                    chat_id=self.admin_chat_id,
                    text=f"소스 체크 실패: {sub.title}\\n{sub.source_url}\\n에러: {e}",
                )
