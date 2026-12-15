"""The migrations must build exactly the tables described in app/models.py."""

import os

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import create_engine, inspect, text
from sqlmodel import SQLModel

from app import models  # noqa: F401
from app.config import normalise_database_url
from app.database import alembic_config, run_migrations


def test_migrations_match_the_models(tmp_path):
    url = f"sqlite:///{tmp_path / 'test.db'}"
    run_migrations(url)

    engine = create_engine(url)
    with engine.connect() as connection:
        differences = compare_metadata(MigrationContext.configure(connection), SQLModel.metadata)
    engine.dispose()
    # If this fails, a model changed without a migration. Run:
    #   alembic revision --autogenerate -m "describe the change"
    assert differences == []


def test_migrations_can_be_undone_and_redone(tmp_path):
    url = f"sqlite:///{tmp_path / 'test.db'}"
    config = alembic_config(url)
    command.upgrade(config, "head")
    command.downgrade(config, "base")

    engine = create_engine(url)
    assert inspect(engine).get_table_names() == ["alembic_version"]
    engine.dispose()

    command.upgrade(config, "head")
    engine = create_engine(url)
    assert "spend" in inspect(engine).get_table_names()
    engine.dispose()


def test_running_migrations_twice_is_safe(tmp_path):
    url = f"sqlite:///{tmp_path / 'test.db'}"
    run_migrations(url)
    run_migrations(url)  # nothing new to apply, so nothing happens


@pytest.mark.skipif(not os.environ.get("TEST_DATABASE_URL"), reason="needs TEST_DATABASE_URL (PostgreSQL)")
def test_migrations_work_on_postgresql():
    # The online version uses PostgreSQL, so the migrations must work there too.
    url = normalise_database_url(os.environ["TEST_DATABASE_URL"])
    engine = create_engine(url)
    SQLModel.metadata.drop_all(engine)  # start empty
    engine.dispose()

    config = alembic_config(url)
    command.upgrade(config, "head")
    engine = create_engine(url)
    with engine.connect() as connection:
        assert compare_metadata(MigrationContext.configure(connection), SQLModel.metadata) == []
    engine.dispose()

    command.downgrade(config, "base")
    engine = create_engine(url)
    with engine.begin() as connection:
        connection.execute(text("DROP TABLE alembic_version"))  # leave it empty for the other tests
    engine.dispose()


def test_render_style_database_addresses_get_the_driver():
    assert normalise_database_url("postgres://u:p@host/db") == "postgresql+psycopg://u:p@host/db"
    assert normalise_database_url("postgresql://u:p@host/db") == "postgresql+psycopg://u:p@host/db"
    assert normalise_database_url("sqlite:///./paisasense.db") == "sqlite:///./paisasense.db"
