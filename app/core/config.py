import os
from dataclasses import dataclass
from datetime import time
from typing import Optional

from dotenv import load_dotenv


load_dotenv()


@dataclass(frozen=True)
class QuotaConfig:
    max_summaries_per_user_per_day: Optional[int]
    max_sends_per_user_per_day: Optional[int]


@dataclass(frozen=True)
class Settings:
    telegram_bot_token: str
    database_url: str
    youtube_api_key: str
    llm_provider: str
    llm_api_key: str
    llm_model: str
    poll_interval_seconds: int
    digest_daily_time: time
    digest_weekly_dow: str
    digest_weekly_time: time
    quota: QuotaConfig
    global_top_sources_n: int
    digest_w_popularity: float
    digest_w_confidence: float
    digest_w_recency: float


def _parse_optional_int(key: str) -> Optional[int]:
    raw = os.getenv(key, "").strip()
    if not raw:
        return None
    return int(raw)


def _parse_time(value: str) -> time:
    hh, mm = value.split(":", 1)
    return time(hour=int(hh), minute=int(mm))


def get_settings() -> Settings:
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        raise ValueError("TELEGRAM_BOT_TOKEN is required")

    return Settings(
        telegram_bot_token=token,
        database_url=os.getenv("DATABASE_URL", "sqlite:///data/app.db"),
        youtube_api_key=os.getenv("YOUTUBE_API_KEY", "").strip(),
        llm_provider=os.getenv("LLM_PROVIDER", "openai").strip() or "openai",
        llm_api_key=os.getenv("LLM_API_KEY", "").strip(),
        llm_model=os.getenv("LLM_MODEL", "gpt-4o-mini").strip() or "gpt-4o-mini",
        poll_interval_seconds=int(os.getenv("POLL_INTERVAL_SECONDS", "180")),
        digest_daily_time=_parse_time(os.getenv("DIGEST_DAILY_TIME", "21:00")),
        digest_weekly_dow=os.getenv("DIGEST_WEEKLY_DOW", "sun").strip().lower(),
        digest_weekly_time=_parse_time(os.getenv("DIGEST_WEEKLY_TIME", "21:00")),
        quota=QuotaConfig(
            max_summaries_per_user_per_day=_parse_optional_int(
                "QUOTA_MAX_SUMMARIES_PER_USER_PER_DAY"
            ),
            max_sends_per_user_per_day=_parse_optional_int(
                "QUOTA_MAX_SENDS_PER_USER_PER_DAY"
            ),
        ),
        global_top_sources_n=int(os.getenv("GLOBAL_TOP_SOURCES_N", "20")),
        digest_w_popularity=float(os.getenv("DIGEST_W_POPULARITY", "1.0")),
        digest_w_confidence=float(os.getenv("DIGEST_W_CONFIDENCE", "1.5")),
        digest_w_recency=float(os.getenv("DIGEST_W_RECENCY", "1.0")),
    )
