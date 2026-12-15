"""Database connection. The address comes from DATABASE_URL."""

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlmodel import Session, create_engine

from app.config import DATABASE_URL

# SQLite needs this flag because FastAPI may use the connection from another thread.
connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}

engine = create_engine(DATABASE_URL, connect_args=connect_args)

PROJECT_ROOT = Path(__file__).parent.parent


def alembic_config(url: str | None = None) -> Config:
    """Alembic's settings, usable from any folder. url overrides DATABASE_URL (tests use this)."""
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(PROJECT_ROOT / "migrations"))
    if url:
        config.set_main_option("sqlalchemy.url", url.replace("%", "%%"))  # % is special in .ini files
    return config


def run_migrations(url: str | None = None) -> None:
    """Bring the database up to date by applying any migrations it has not had yet.

    The tables are created and changed only by migrations (in migrations/versions/),
    so every database goes through exactly the same steps.
    """
    command.upgrade(alembic_config(url), "head")


def get_session():
    """FastAPI dependency: one database session per request, closed afterwards."""
    with Session(engine) as session:
        yield session
