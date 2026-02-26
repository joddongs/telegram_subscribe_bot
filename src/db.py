import sqlite3
from contextlib import contextmanager
from typing import Iterator

from .models import Subscription


class Database:
    def __init__(self, path: str):
        self.path = path

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def init(self) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS subscriptions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source_type TEXT NOT NULL,
                    source_url TEXT NOT NULL UNIQUE,
                    title TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS seen_items (
                    source_url TEXT NOT NULL,
                    item_id TEXT NOT NULL,
                    seen_at TEXT DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (source_url, item_id)
                )
                """
            )

    def add_subscription(self, source_type: str, source_url: str, title: str) -> bool:
        try:
            with self.connect() as conn:
                conn.execute(
                    "INSERT INTO subscriptions (source_type, source_url, title) VALUES (?, ?, ?)",
                    (source_type, source_url, title),
                )
            return True
        except sqlite3.IntegrityError:
            return False

    def list_subscriptions(self) -> list[Subscription]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT id, source_type, source_url, title FROM subscriptions ORDER BY id"
            ).fetchall()
        return [
            Subscription(
                id=row["id"],
                source_type=row["source_type"],
                source_url=row["source_url"],
                title=row["title"],
            )
            for row in rows
        ]

    def remove_subscription(self, sub_id: int) -> bool:
        with self.connect() as conn:
            cur = conn.execute("DELETE FROM subscriptions WHERE id = ?", (sub_id,))
            return cur.rowcount > 0

    def is_seen(self, source_url: str, item_id: str) -> bool:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM seen_items WHERE source_url = ? AND item_id = ?",
                (source_url, item_id),
            ).fetchone()
            return row is not None

    def mark_seen(self, source_url: str, item_id: str) -> None:
        with self.connect() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO seen_items (source_url, item_id) VALUES (?, ?)",
                (source_url, item_id),
            )
