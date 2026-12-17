"""Regression coverage for team and user visibility on the dashboard."""
import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from backend.dashboard_cache import DashboardCacheManager
from backend.models import DeployConfig, ExportTask, Pipeline, Task, TeamMember
from backend.team_scope import export_task_visible_to_user, task_visible_to_user


def test_dashboard_matches_task_list(monkeypatch):
    engine = create_engine("sqlite://")
    for model in (Task, ExportTask, Pipeline, DeployConfig, TeamMember):
        model.__table__.create(engine)
    with Session(engine) as db:
        db.add_all([
            TeamMember(team_id="a", user_id="alice", role="owner"),
            TeamMember(team_id="a", user_id="bob", role="member"),
            Pipeline(pipeline_id="p", name="demo", git_url="https://example.invalid/demo",
                     webhook_token="test", team_id="a"),
            DeployConfig(config_id="d", app_name="demo", config_content="", team_id="a"),
            Task(task_type="build", team_id="a", created_by="bob", status="running"),
            Task(task_type="build", pipeline_id="p", status="completed"),
            Task(task_type="deploy", deploy_config_id="d", status="failed"),
            Task(task_type="build", task_config={"team_id": "a"}, status="completed"),
            Task(task_type="build", team_id="b", pipeline_id="p", created_by="bob"),
            ExportTask(team_id="a", created_by="bob", status="completed"),
            ExportTask(team_id="b", created_by="bob"),
        ])
        db.commit()
        cache = DashboardCacheManager()
        for user, expected in [("alice", 5), ("bob", 2)]:
            visible = [t for t in db.query(Task) if task_visible_to_user(db, user, t, "a")]
            visible.extend(t for t in db.query(ExportTask) if export_task_visible_to_user(db, user, t, "a"))
            assert len(visible) == expected
            assert cache._task_stats(db, "a", user) == {
                "totalTasks": expected,
                "runningTasks": sum(t.status == "running" for t in visible),
                "completedTasks": sum(t.status == "completed" for t in visible),
            }
        with pytest.raises(HTTPException) as exc:
            cache._task_stats(db, "a", "stranger")
        assert exc.value.status_code == 403

        # Cached inventory must not hide a newly submitted direct build.
        monkeypatch.setattr("backend.database.get_db_session", lambda: Session(engine))
        inventory = {"stats": {"pipelines": 1}}
        monkeypatch.setattr(cache, "_resource_stats", lambda *_: inventory)
        assert cache.get_stats("a", "bob")["stats"]["totalTasks"] == 2
        db.add(Task(task_type="build", team_id="a", created_by="bob"))
        db.commit()
        assert cache.get_stats("a", "bob")["stats"]["totalTasks"] == 3
        assert inventory == {"stats": {"pipelines": 1}}
