import os
from dataclasses import dataclass

from dotenv import load_dotenv


load_dotenv()


@dataclass(frozen=True)
class Settings:
    telegram_bot_token: str
    telegram_admin_chat_id: int
    openai_api_key: str
    openai_model: str
    poll_interval_minutes: int
    database_path: str


def get_settings() -> Settings:
    bot_token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    admin_chat_id = os.getenv("TELEGRAM_ADMIN_CHAT_ID", "").strip()
    openai_api_key = os.getenv("OPENAI_API_KEY", "").strip()

    if not bot_token:
        raise ValueError("TELEGRAM_BOT_TOKEN is required")
    if not admin_chat_id:
        raise ValueError("TELEGRAM_ADMIN_CHAT_ID is required")
    if not openai_api_key:
        raise ValueError("OPENAI_API_KEY is required")

    return Settings(
        telegram_bot_token=bot_token,
        telegram_admin_chat_id=int(admin_chat_id),
        openai_api_key=openai_api_key,
        openai_model=os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
        poll_interval_minutes=int(os.getenv("POLL_INTERVAL_MINUTES", "30")),
        database_path=os.getenv("DATABASE_PATH", "./data.sqlite3"),
    )
