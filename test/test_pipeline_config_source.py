"""Upgrade compatibility for the v2 pipeline table and native execution."""

from contextlib import closing
import sqlite3

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend import database, pipeline_manager
from backend.handlers import pipeline_to_task_config
from backend.models import Base, Pipeline
from backend.pipeline_manager import PipelineManager


@pytest.fixture
def old_db(tmp_path, monkeypatch):
    path = str(tmp_path / "v2.db")
    monkeypatch.setattr(database, "DB_FILE", path)
    with closing(sqlite3.connect(path)) as db:
        db.executescript("""
            CREATE TABLE pipelines (pipeline_id TEXT PRIMARY KEY, profile TEXT);
            INSERT INTO pipelines VALUES ('old', 'dev');
        """)
    return path


def test_migration_preserves_existing_and_explicit_configuration(old_db):
    database.migrate_pipeline_config_source()
    with closing(sqlite3.connect(old_db)) as db:
        assert db.execute("SELECT * FROM pipelines").fetchone() == (
            "old", "dev", "native", None
        )
        db.execute("INSERT INTO pipelines VALUES ('w',NULL,'github_actions','.github/workflows/test.yml')")
        db.commit()
        database.migrate_pipeline_config_source()
        assert db.execute("SELECT * FROM pipelines WHERE pipeline_id='w'").fetchone() == (
            "w", None, "github_actions", ".github/workflows/test.yml"
        )
        db.execute("INSERT INTO pipelines(pipeline_id) VALUES ('legacy-client')")
        assert db.execute(
            "SELECT config_source FROM pipelines WHERE pipeline_id='legacy-client'"
        ).fetchone() == ("native",)


def test_migration_rolls_back_both_columns_on_interruption(old_db, monkeypatch):
    add_column = database._add_column_if_missing

    def interrupt(cursor, table, column, ddl):
        if column == "workflow_path":
            raise RuntimeError("interrupted")
        add_column(cursor, table, column, ddl)

    monkeypatch.setattr(database, "_add_column_if_missing", interrupt)
    with pytest.raises(RuntimeError, match="interrupted"):
        database.migrate_pipeline_config_source()
    with closing(sqlite3.connect(old_db)) as db:
        assert [c[1] for c in db.execute("PRAGMA table_info(pipelines)")] == [
            "pipeline_id", "profile"
        ]


def test_new_database_and_pipeline_readers(tmp_path, monkeypatch):
    path = str(tmp_path / "new.db")
    engine = create_engine(f"sqlite:///{path}")
    session = sessionmaker(bind=engine)
    monkeypatch.setattr(database, "DB_FILE", path)
    monkeypatch.setattr(pipeline_manager, "get_db_session", session)
    manager = PipelineManager()
    try:
        Base.metadata.create_all(engine)
        with session() as db:
            p = Pipeline(name="sample", git_url="https://example.com/x", webhook_token="token")
            db.add(p)
            db.commit()
            assert manager._to_dict(p)["config_source"] == "native"
            p.config_source = "github_actions"
            p.workflow_path = ".github/workflows/test.yml"
            db.commit()
            pipeline_id = p.pipeline_id
        items, count = manager.list_pipelines()
        assert count == 1
        for item in (items[0], manager.get_pipeline(pipeline_id)):
            assert item["workflow_path"] == ".github/workflows/test.yml"
            assert item["config_source"] == "github_actions"
            with pytest.raises(ValueError, match="不能回退"):
                pipeline_to_task_config(item)
        with pytest.raises(ValueError, match="不能按原生配置复制"):
            manager.copy_pipeline(pipeline_id)
    finally:
        engine.dispose()


def test_upgrade_does_not_reassign_creators(tmp_path, monkeypatch):
    path = str(tmp_path / "existing.db")
    monkeypatch.setattr(database, "DB_FILE", path)
    with closing(sqlite3.connect(path)) as db:
        db.executescript("""
            CREATE TABLE tasks (id TEXT);
            CREATE TABLE export_tasks (id TEXT);
        """)
    assert database.migrate_add_team_id_to_misc_tables() is True
    assert database.migrate_add_team_id_to_misc_tables() is False
