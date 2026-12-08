from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text

from app.models.archive import Base


def test_empty_database_migrates_to_head(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'migration.db'}")
    config = Config(Path(__file__).resolve().parents[1] / "alembic.ini")
    try:
        with engine.begin() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, "head")
            command.upgrade(config, "head")
            assert set(inspect(connection).get_table_names()) == {*Base.metadata.tables, "alembic_version"}
            assert connection.scalar(text("SELECT version_num FROM alembic_version")) == "0002"
            command.check(config)
    finally:
        engine.dispose()


def test_existing_baseline_can_be_stamped_without_recreating_tables():
    config = Config(Path(__file__).resolve().parents[1] / "alembic.ini")
    engine = create_engine("sqlite://")
    try:
        with engine.begin() as connection:
            Base.metadata.create_all(connection)
            Base.metadata.tables["personal_expense_requests"].drop(connection)
            config.attributes["connection"] = connection
            with pytest.raises(RuntimeError, match="Verify an existing schema"):
                command.upgrade(config, "head")
            command.stamp(config, "0001")
            command.upgrade(config, "head")
            command.check(config)
    finally:
        engine.dispose()
