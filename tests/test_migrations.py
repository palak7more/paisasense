"""The migrations must build exactly the tables described in app/models.py."""

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import create_engine, inspect
from sqlmodel import SQLModel

from app import models  # noqa: F401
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
