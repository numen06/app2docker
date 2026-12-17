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


def test_task_summary_precedes_pagination(monkeypatch):
    import asyncio
    import json
    from types import SimpleNamespace
    from backend import database, route_definitions as routes, team_scope

    builds = [dict(task_type="build_from_source", status="completed", task_id=str(i)) for i in range(11)]
    builds += [dict(task_type="build", status="failed", task_id="12")]
    def list_tasks(**kwargs):
        assert kwargs["team_id"] == "a" and kwargs["user_id"] == "alice"
        return [row.copy() for row in builds if not kwargs["task_type"] or row["task_type"] == kwargs["task_type"]]

    monkeypatch.setattr(routes, "require_auth", lambda _: "alice")
    monkeypatch.setattr(routes, "get_user_id_by_username", lambda *_: "alice")
    monkeypatch.setattr(database, "get_db_session", lambda: SimpleNamespace(close=lambda: None))
    monkeypatch.setattr(team_scope, "resolve_team_scope_from_request", lambda *_: "a")
    monkeypatch.setattr(routes, "BuildTaskManager", lambda: SimpleNamespace(list_tasks=list_tasks))
    for page, size in [(1, 10), (2, 2)]:
        response = asyncio.run(routes.get_all_tasks(None, None, "build", None, "a", page, 10))
        data = json.loads(response.body)
        assert len(data["tasks"]) == size
        assert data["total"] == 12
        assert data["summary"] == {"category": {"build": 12}, "status": {"completed": 11, "failed": 1}}
