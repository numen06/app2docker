from contextlib import closing
import json
import sqlite3
import stat

import pytest

from scripts.verify_upgrade_db import snapshot, verify


@pytest.fixture
def baseline(tmp_path):
    source = tmp_path / "existing.db"
    with closing(sqlite3.connect(source)) as db:
        db.executescript("""
            CREATE TABLE pipelines(id INTEGER PRIMARY KEY, config TEXT);
            CREATE TABLE deploy_configs(id INTEGER PRIMARY KEY);
            CREATE TABLE tasks(id INTEGER PRIMARY KEY, parent INTEGER REFERENCES pipelines);
            INSERT INTO pipelines VALUES (1, 'confidential');
            INSERT INTO tasks VALUES (10, 99);
        """)
    return source


def test_online_backup_captures_committed_wal_only(baseline, tmp_path):
    copy = tmp_path / "backup.db"
    with closing(sqlite3.connect(baseline)) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("INSERT INTO tasks VALUES (11, 1)")
        db.commit()
        db.execute("INSERT INTO tasks VALUES (12, 1)")
        snapshot(baseline, copy)
        assert verify(baseline, copy)["baseline_counts"]["tasks"] == 2
    assert stat.S_IMODE(copy.stat().st_mode) == 0o600
    with pytest.raises(FileExistsError):
        snapshot(baseline, copy)


def test_readonly_missing_source_is_not_created(tmp_path):
    path = tmp_path / "missing.db"
    with pytest.raises(sqlite3.OperationalError):
        snapshot(path, tmp_path / "backup.db")
    assert not path.exists()


def test_additive_schema_preserves_historical_violations(baseline, tmp_path):
    candidate = tmp_path / "v3.db"
    snapshot(baseline, candidate)
    with closing(sqlite3.connect(candidate)) as db:
        db.executescript("""
            ALTER TABLE pipelines ADD COLUMN source_type TEXT DEFAULT 'native';
            CREATE TABLE artifact_sets(id INTEGER PRIMARY KEY);
        """)
    report = verify(baseline, candidate)
    assert report["matched"] and report["baseline_fk_violations"] == 1
    assert report["added_tables"] == ["artifact_sets"]
    assert "confidential" not in json.dumps(report)


def test_equal_counts_cannot_hide_changed_data_or_new_violations(baseline, tmp_path):
    candidate = tmp_path / "v3.db"
    snapshot(baseline, candidate)
    with closing(sqlite3.connect(candidate)) as db:
        db.executescript("""
            UPDATE pipelines SET config = 'new-private-value';
            UPDATE tasks SET id = 11 WHERE id = 10;
        """)
    report = verify(baseline, candidate)
    assert not report["matched"]
    assert report["new_fk_violations"] == report["removed_fk_violations"] == 1
    assert report["changed_tables"]["pipelines"] == {"missing": 1, "added": 1}
    assert "private-value" not in json.dumps(report)


def test_loss_of_columns_is_reported(baseline, tmp_path):
    candidate = tmp_path / "v3.db"
    snapshot(baseline, candidate)
    with closing(sqlite3.connect(candidate)) as db:
        db.executescript("ALTER TABLE pipelines DROP COLUMN config;")
    report = verify(baseline, candidate)
    assert not report["matched"]
    assert "pipelines" in report["changed_tables"]
