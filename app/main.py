import asyncio
import logging

from telegram.ext import Application, CallbackQueryHandler, CommandHandler, MessageHandler, filters

from app.bot.handlers import BotHandlers, HandlerDeps
from app.core.config import get_settings
from app.core.http import HttpClient
from app.core.logging import setup_logging
from app.core.quota import QuotaManager
from app.core.scheduler import build_scheduler, register_jobs
from app.db.session import init_db, get_session
from app.pipeline.deliver import DeliverService
from app.pipeline.digest import DigestService
from app.pipeline.ingest import IngestService
from app.pipeline.on_demand import OnDemandSummaryService
from app.pipeline.poller import PollerService
from app.pipeline.summarize import SummarizeService
from app.sources.service import SourceCollectorService


logger = logging.getLogger(__name__)


async def _run() -> None:
    setup_logging()
    settings = get_settings()
    init_db(settings.database_url)

    http = HttpClient()
    quota = QuotaManager(settings.quota)
    summarize = SummarizeService(settings.llm_provider, settings.llm_api_key, settings.llm_model)
    deliver = DeliverService(quota)
    ingest = IngestService(summarize, deliver, quota)
    collectors = SourceCollectorService(http, settings.youtube_api_key)
    poller = PollerService(collectors, ingest)
    digest = DigestService(settings, summarize)
    on_demand = OnDemandSummaryService(collectors, summarize)

    application = Application.builder().token(settings.telegram_bot_token).build()

    async def poll_now() -> None:
        await poller.poll_sources_job(application.bot)
    handlers = BotHandlers(HandlerDeps(on_poll_now=poll_now, on_demand_summarize=on_demand.summarize_url))
    application.add_handler(CommandHandler("start", handlers.start))
    application.add_handler(CommandHandler("add", handlers.add))
    application.add_handler(CommandHandler("summarize", handlers.summarize_link))
    application.add_handler(CommandHandler("list", handlers.list_subs))
    application.add_handler(CommandHandler("remove", handlers.remove))
    application.add_handler(CommandHandler("pause", handlers.pause))
    application.add_handler(CommandHandler("resume", handlers.resume))
    application.add_handler(CommandHandler("cancel", handlers.cancel))
    application.add_handler(CommandHandler("status", handlers.status))
    application.add_handler(CommandHandler("check", handlers.check_now))
    application.add_handler(CallbackQueryHandler(handlers.on_callback, pattern=r"^sub:rm:"))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handlers.on_text_input))

    scheduler = build_scheduler(settings)

    async def daily_job() -> None:
        with get_session() as session:
            await digest.run_digest(session, application.bot, "DAILY")
            session.commit()

    async def weekly_job() -> None:
        with get_session() as session:
            await digest.run_digest(session, application.bot, "WEEKLY")
            session.commit()

    register_jobs(scheduler, settings, poll_now, daily_job, weekly_job)

    await application.initialize()
    await application.start()
    await application.updater.start_polling(drop_pending_updates=True)
    scheduler.start()
    logger.info("app started")

    try:
        while True:
            await asyncio.sleep(3600)
    finally:
        scheduler.shutdown(wait=False)
        await application.updater.stop()
        await application.stop()
        await application.shutdown()
        await http.close()


def run() -> None:
    asyncio.run(_run())


if __name__ == "__main__":
    run()
