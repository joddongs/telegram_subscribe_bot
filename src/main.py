from telegram.ext import Application, CommandHandler

from .bot import BotHandlers
from .config import get_settings
from .db import Database
from .summary import Summarizer


def run() -> None:
    settings = get_settings()

    db = Database(settings.database_path)
    db.init()

    summarizer = Summarizer(settings.openai_api_key, settings.openai_model)
    handlers = BotHandlers(db=db, summarizer=summarizer, admin_chat_id=settings.telegram_admin_chat_id)

    app = Application.builder().token(settings.telegram_bot_token).build()

    app.add_handler(CommandHandler("start", handlers.start))
    app.add_handler(CommandHandler("add", handlers.add))
    app.add_handler(CommandHandler("list", handlers.list_subs))
    app.add_handler(CommandHandler("remove", handlers.remove))
    app.add_handler(CommandHandler("check", handlers.check))

    app.job_queue.run_repeating(
        handlers.scheduled_check,
        interval=settings.poll_interval_minutes * 60,
        first=10,
    )

    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    run()
