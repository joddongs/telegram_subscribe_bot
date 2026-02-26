from app.db.session import init_db


def run(database_url: str) -> None:
    init_db(database_url)
