from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from zoneinfo import ZoneInfo

from app.core.config import Settings


DOW_MAP = {
    "sun": "sun",
    "mon": "mon",
    "tue": "tue",
    "wed": "wed",
    "thu": "thu",
    "fri": "fri",
    "sat": "sat",
}


def build_scheduler(settings: Settings) -> AsyncIOScheduler:
    return AsyncIOScheduler(timezone=ZoneInfo("Asia/Seoul"))


def register_jobs(
    scheduler: AsyncIOScheduler,
    settings: Settings,
    poll_job,
    daily_job,
    weekly_job,
) -> None:
    scheduler.add_job(poll_job, "interval", seconds=settings.poll_interval_seconds, id="poll_sources")
    scheduler.add_job(
        daily_job,
        CronTrigger(
            hour=settings.digest_daily_time.hour,
            minute=settings.digest_daily_time.minute,
            timezone=ZoneInfo("Asia/Seoul"),
        ),
        id="daily_digest",
    )
    scheduler.add_job(
        weekly_job,
        CronTrigger(
            day_of_week=DOW_MAP.get(settings.digest_weekly_dow, "sun"),
            hour=settings.digest_weekly_time.hour,
            minute=settings.digest_weekly_time.minute,
            timezone=ZoneInfo("Asia/Seoul"),
        ),
        id="weekly_digest",
    )
