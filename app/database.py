"""Database connection. The address comes from DATABASE_URL."""

from sqlmodel import Session, SQLModel, create_engine

from app.config import DATABASE_URL

# SQLite needs this flag because FastAPI may use the connection from another thread.
connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}

engine = create_engine(DATABASE_URL, connect_args=connect_args)


def create_db_and_tables() -> None:
    # Importing models registers the tables with SQLModel before we create them.
    from app import models  # noqa: F401

    SQLModel.metadata.create_all(engine)


def get_session():
    """FastAPI dependency: one database session per request, closed afterwards."""
    with Session(engine) as session:
        yield session
