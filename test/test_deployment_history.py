"""Deployment history must survive retention without exposing other users' tasks."""
from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.deployment_history import deployment_history
from backend.models import Base, DeployConfig, OperationLog, Task


@pytest.fixture
def sessions():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)
    with session() as db:
        db.add(DeployConfig(config_id="cfg", team_id="team", created_by="alice",
                            app_name="test", config_content="{}", config_json={},
                            last_executed_at=datetime.now(), execution_count=6))
        db.flush()
        for tid, status, owner, team in (
            ("finished", "failed", "alice", "team"),
            ("active", "running", "bob", "team"),
            ("foreign", "completed", "alice", "other"),
        ):
            db.add(Task(task_id=tid, task_type="deploy", deploy_config_id="cfg",
                        status=status, created_by=owner, team_id=team,
                        created_at=datetime.now() - timedelta(days=90)))
        for tid, team in (("finished", None), ("active", None), ("legacy", None),
                          ("legacy", None), ("other", "other")):
            db.add(OperationLog(action="deploy_task_execute", username="alice", team_id=team,
                                details={"config_id": "cfg", "task_id": tid}))
        db.commit()
    yield session
    engine.dispose()


def test_trigger_evidence_and_pagination(sessions):
    with sessions() as db:
        config = db.query(DeployConfig).one()
        first = deployment_history(db, config, "alice", "owner", 1, 2)
        second = deployment_history(db, config, "alice", "admin", 2, 2)
        assert first["total"] == 3 and first["summary_only"] == 3
        assert len(first["tasks"]) == 2 and len(second["tasks"]) == 1
        assert {row["task_id"]: row["status"] for row in first["tasks"] + second["tasks"]} == {
            "legacy": "unknown", "active": "running", "finished": "failed"
        }
        mine = deployment_history(db, config, "alice", "member", 1, 10)
        assert mine["execution_count"] == 1 and mine["last_executed_at"] is None
        assert mine["tasks"][0]["task_id"] == "finished"


def test_retention_preserves_result_and_running_task(sessions, monkeypatch):
    from backend.handlers import BuildTaskManager

    monkeypatch.setattr("backend.database.get_db_session", sessions)
    BuildTaskManager.cleanup_expired_tasks(None)
    with sessions() as db:
        assert db.query(Task).one().task_id == "active"
        config = db.query(DeployConfig).one()
        mine = deployment_history(db, config, "alice", "member", 1, 10)
        assert mine["total"] == 1
        entry = mine["tasks"][0]
        assert (entry["task_id"], entry["source"], entry["status"]) == ("finished", "archive", "failed")
        assert deployment_history(db, config, "bob", "member", 1, 10)["total"] == 1
        assert deployment_history(db, config, "alice", "owner", 1, 10)["total"] == 3
