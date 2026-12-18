import asyncio
import json
from unittest.mock import Mock, AsyncMock
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend import pipeline_flow as flow, database, pipeline_manager
from backend.models import Base, Pipeline, DeployConfig, Task
from backend.deploy_task_manager import DeployTaskManager


@pytest.fixture
def sessions(monkeypatch, tmp_path):
    path = str(tmp_path / "flow.db")
    engine = create_engine("sqlite:///" + path)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)
    monkeypatch.setattr(database, "DB_FILE", path)
    monkeypatch.setattr(flow, "get_db_session", session)
    monkeypatch.setattr(pipeline_manager, "get_db_session", session)
    monkeypatch.setattr(flow, "get_effective_permission", lambda db, user, kind, ref: user == "owner")
    with session.begin() as db:
        for pid in ("a", "b"):
            db.add(Pipeline(pipeline_id=pid, team_id="t", name=pid, webhook_token="token-" + pid,
                            git_url="https://example.org/" + pid))
        db.add(DeployConfig(config_id="stack", team_id="t", app_name="demo", config_content="",
                            config_json={"targets":[{"name":"alpha"},{"name":"beta"}]}, webhook_token="private"))
        db.add(Task(task_id="build", team_id="t", task_type="build_from_source", pipeline_id="a"))
        db.add(Task(task_id="deploy", team_id="t", task_type="deploy", deploy_config_id="stack",
                    trigger_source="webhook"))
    yield session
    engine.dispose()


def test_roundtrip_existing_pipeline_and_freeze(sessions):
    manager = pipeline_manager.PipelineManager()
    p = manager.get_pipeline("a")
    assert not p["flow"]
    data = {"deploy":[{"ref":"stack","artifacts":{"api":"service","web":"frontend"},"mode":"manual"}],
            "downstream":[{"ref":"b", "artifact":"dist.zip"}]}
    flow.validate_update(p, data, "owner")
    with pytest.raises(ValueError):
        flow.validate_update(p, data, "guest")
    assert manager.update_pipeline("a", flow=data)
    assert manager.get_pipeline("a")["flow"] == data
    with pytest.raises(ValueError, match="循环"):
        flow.validate_update(manager.get_pipeline("b"), {"downstream":[{"ref":"a","artifact":"lib.jar"}]}, "owner")
    with sessions.begin() as db:
        flow.snapshot(db, db.get(Task, "build"))
    assert manager.update_pipeline("a", flow={})
    with sessions() as db:
        assert db.query(Pipeline).count() == 2
        assert flow.events(db, "t", "build")["plan"]["flow"] == data
        assert not flow.events(db, "other", "build")


def test_deploy_response_and_one_to_many(sessions, monkeypatch):
    monkeypatch.setattr("backend.team_scope.task_visible_to_user", lambda db, user, task, team: user == "owner")
    hook = {"url":"https://local.example/api/webhook/deploy/private", "headers":{"token":"secret"}}
    result = dict(success=True, status_code=200)
    flow.observe_hook("build", 0, hook, "notified", dict(result,response_text='{"ignored":true}'))
    flow.observe_hook("build", 1, hook, "notified", dict(result,response_text=json.dumps(
        dict(status="started",deploy_config_id="stack",task_id="deploy"))))
    flow.observe_hook("build", 2, hook, "notified", dict(result,response_text='{"task_id":"deploy"}'))
    manager = DeployTaskManager()
    monkeypatch.setattr(manager, "_execute_target_with_executor", AsyncMock(
        side_effect=[dict(success=True, checked=True),dict(success=False, checked=True)]))
    tasks = Mock()
    asyncio.run(manager.execute_task_with_manager("deploy","",dict(deploy={},
        targets=[dict(name="alpha"),dict(name="beta")]),task_manager=tasks))
    tasks.update_task_status.assert_called_once_with("deploy","failed",error="部分目标部署失败")
    with sessions() as db:
        events = flow.events(db, "t", "build")
        assert "secret" not in str(events) and "private" not in str(events)
        assert events["hook:0"]["status"] == "ignored"
        assert "deploy_task_id" not in events["hook:2"]
        info = flow.describe_hook(db,"t",{"deploy":{"stack":{}}}, events["hook:1"],"owner")
        assert info["deploy_task_id"] == "deploy"
        assert flow.describe_hook(db,"t",{"deploy":{"stack":{}}},events["hook:1"],"viewer") == {"status":"restricted"}
        assert [x["health"] for x in info["results"]] == ["healthy","failed"]
        assert all(x["duration_ms"] >= 0 for x in info["results"])
        assert flow.describe_hook(db,"t",{"deploy":{}},events["hook:1"],"owner") == {"status":"restricted"}


def test_digest_and_repository(sessions, tmp_path):
    with sessions.begin() as db:
        db.get(Pipeline,"a").flow={"source":"repository"}
    with sessions.begin() as db:
        flow.snapshot(db,db.get(Task,"build"))
    with pytest.raises(ValueError):
        flow.observe_checkout("build",tmp_path)
    (tmp_path/".app2docker.yaml").write_text("downstream:\n  - ref: b\n    artifact: lib.jar\n")
    flow.observe_checkout("build",tmp_path)
    for chunk in ({"status":"digest: sha256:"+"a"*64},{"aux":{"Digest":"sha256:"+"a"*64}}):
        flow.observe_image("build","image","acr/demo","dev",chunk)
    with sessions() as db:
        rows = flow.events(db,"t","build")
        assert len([k for k in rows if k.startswith("image:")]) == 1
        assert rows["repository"]["flow"]["downstream"][0]["artifact"] == "lib.jar"


@pytest.mark.parametrize("bad", [
    {"publish":[{"ref":"android-test","artifact":"file.zip"}]},
    {"deploy":[{"ref":"stack","artifact":"../a"}]},
    {"deploy":[{"ref":"stack","artifacts":{}}]},
    {"downstream":[{"ref":"b","artifact":"lib.jar","mode":"now"}]},
    {"source":"repository","deploy":[{"ref":"stack","artifact":"api"}]},
    {"deploy":[{"ref":"stack","artifact":"api","token":"abc"}]},
])
def test_reject_invalid(bad):
    with pytest.raises(ValueError):
        flow.validate(bad)


def test_materialize_only_frozen_outputs():
    run = {"plan":{"flow":{"deploy":[{"ref":"stack","artifacts":{"api":"api","web":"web"}}],
           "publish":[{"ref":"android-test","artifact":"apk"}],
           "downstream":[{"ref":"package","artifact":"dist.zip"}]}},
           "images":[dict(name="api",repository="acr/demo",digest="sha256:"+"f"*64)],
           "artifacts":[dict(files={"app.apk":{"sha256":"1"*64}}),
                        dict(name="dist.zip",files={"dist.zip.tar":{"sha256":"2"*64}})]}
    assert flow.resolve_outputs(run) == {"api":"acr/demo@sha256:"+"f"*64,"web":None,
                                         "apk":"sha256:"+"1"*64,"dist.zip":"sha256:"+"2"*64}
    run["artifacts"].append(dict(files={"second.apk":{"sha256":"3"*64}}))
    assert flow.resolve_outputs(run)["apk"] is None


def test_init_reentrant(monkeypatch):
    nested = Mock(side_effect=database.init_db)
    monkeypatch.setattr(database, "_init_db_done", False)
    monkeypatch.setattr(database, "_run_init_db_migrations", nested)
    database.init_db()
    nested.assert_called_once()


def test_channel_evidence_requires_readback():
    jobs = [dict(name="Android QA · DEBUG",steps=[dict(name="固定证书签名", status="success")])]
    assert flow.publication_evidence("feige-android",jobs)[0]["status"] == "unverified"
    jobs[0]["steps"].append(dict(name="发布 DEBUG 并回读清单",status="success"))
    assert flow.publication_evidence("feige-android",jobs)[0]["status"] == "success"
    assert not flow.publication_evidence("github_actions",jobs)


def test_backlink_access(sessions):
    with sessions.begin() as db:
        db.get(Pipeline, "a").flow={"deploy":[{"ref":"stack","artifact":"image"}]}
    with sessions() as db:
        cfg=db.get(DeployConfig,"stack")
        assert not flow.sources_for_config(db,cfg,"viewer")
        assert flow.sources_for_config(db,cfg,"owner")[0]["pipeline_id"]=="a"


def test_target_history_and_retry():
    old = {"target:10": {"name": "z"}, "target:2": {"name": "b"}}
    assert [r["name"] for r in flow.target_results(old, "completed")] == ["b", "z"]
    retry = {"targets": dict(attempt="new", items=[dict(name=n) for n in "abc"]),
             "target:0": dict(attempt="new", status="completed", duration_ms=0),
             "target:1": dict(attempt="new", status="running"),
             "target:2": dict(attempt="old", status="completed")}
    assert [r["status"] for r in flow.target_results(retry, "running")] == ["completed", "running", "pending"]
    assert [r["status"] for r in flow.target_results(retry, "failed")] == ["completed", "unknown", "unknown"]
