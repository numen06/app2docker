import asyncio
import json
import subprocess
import threading
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend import ci_runner, ci_trace, docker_inventory as inventory
from backend.models import CIRun


@pytest.fixture
def sessions(monkeypatch, tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path}/test.sqlite")
    CIRun.__table__.create(engine)
    factory = sessionmaker(bind=engine)
    monkeypatch.setattr(ci_trace, "get_db_session", factory)
    yield factory
    engine.dispose()


def test_inventory_summary_and_filter(monkeypatch):
    row = inventory.container(dict(Id="abc", Names=["/test"], Image="node:22", State="running",
                                   Created=100, Ports=[dict(PrivatePort=80, PublicPort=81, Type="tcp")]))
    assert row["ports"] == "81->80/tcp" and row["name"] == "test"
    assert row["created"].startswith("1970-01-01T00:01:40")
    tags = list(inventory.images(dict(Id="abc", Created=100, RepoTags=["host:5050/path:latest", "host:5050/path:v1"])))
    tags.extend(inventory.images(dict(Id="def", Created=200, RepoTags=None)))
    monkeypatch.setattr(inventory, "summaries", lambda kind, running: tags)
    result = asyncio.run(inventory.listing("images", 1, 1, "PATH", "latest"))
    assert result["total"] == 1 and result["images"][0]["repository"] == "host:5050/path"
    assert asyncio.run(inventory.listing("images", 1, 1, None, "none"))["images"][0]["id"] == "def"


async def test_single_flight_and_timeout(monkeypatch):
    monkeypatch.setattr(inventory, "TIMEOUT", 0.08)
    calls, gate = [], threading.Event()

    def slow():
        calls.append(1)
        return gate.wait(2)

    try:
        tasks = [asyncio.create_task(inventory.read("slow", slow)) for _ in range(5)]
        await asyncio.sleep(.02)
        assert not tasks[0].done()
        results = await asyncio.gather(*tasks, return_exceptions=True)
        assert all(isinstance(e, HTTPException) and e.status_code == 504 for e in results)
        assert len(calls) == 1
    finally:
        gate.set()
    await asyncio.sleep(.02)
    with pytest.raises(HTTPException) as error:
        await inventory.read("fail", lambda: 1/0)
    assert error.value.status_code == 503


def test_trace_scope_and_restart(sessions):
    p = dict(team_id="team", pipeline_id="p", trigger_source="manual")
    snap = dict(run_id="run", commit="a"*40, attempt=1, plan={"env": "PRIVATE"}, source_id="PRIVATE")
    with sessions() as db:
        db.add(ci_trace.queued("t", dict(p, ci=snap)))
        db.commit()
    trace = ci_trace.Trace("t")
    with pytest.raises(RuntimeError):
        with trace.span("qa"):
            with trace.span("qa", "compile"):
                pass
            with trace.span("qa", "verify"):
                raise RuntimeError("PRIVATE")
    for outcome in ("skipped", "duplicate", "rejected"):
        ci_trace.event(p, "webhook", "refs/heads/dev", "a"*40, outcome, "message", delivery={"delivery_id": "qa-"+outcome})
    ci_trace.event(dict(p, team_id="other"), "webhook", "ref", None, "skipped", "PRIVATE")
    history = ci_trace.history(p, [dict(task_id="t", status="failed", trigger_source="manual")], None, None, None)
    assert len(history) == 4 and "PRIVATE" not in json.dumps(history)
    job = history[0]["ci"]["jobs"][0]
    assert job["duration_ms"] >= 0 and job["status"] == "failure"
    assert [s["status"] for s in job["steps"]] == ["success", "failure"]
    assert len(ci_trace.history(p, [], "duplicate", "webhook", "aaaa")) == 1
    assert len(ci_trace.history(p, [], None, None, "qa-duplicate")) == 1
    assert not ci_trace.history(p, [], None, None, "absent")


def test_retry_rechecks_snapshot(monkeypatch, tmp_path):
    monkeypatch.setattr(ci_runner, "ROOT", tmp_path)
    p = dict(team_id="team", pipeline_id="p", project_type=ci_runner.GATEWAY, enabled=True)
    cfg = ci_runner.config(p, "webhook", "dev", "branch", "a"*40)
    cfg["delivery"] = {"platform": "Codeup", "delivery_id": "qa-001"}
    snap = dict(commit="a"*40, source_sha256="hash", source_id="a"*32, config_sha256="script")
    monkeypatch.setattr(ci_runner, "prepare", lambda cfg: dict(snap))
    manager = SimpleNamespace(create_task=lambda task_type, **kw: kw)
    first = ci_runner.enqueue(manager, p, cfg)
    second = ci_runner.enqueue(manager, p, first, "task1", "admin")
    assert second["ci"]["run_id"] == first["ci"]["run_id"]
    assert second["ci"]["attempt"] == 2 and second["ci"]["parent_task_id"] == "task1"
    assert second["ci"]["initial_trigger"] == "webhook" and second["trigger_source"] == "retry"
    assert second["ci"]["delivery"] == cfg["delivery"]
    assert second["ci"]["actor"] == "admin" and not second["should_push"]
    snap["source_sha256"] = "changed"
    with pytest.raises(ValueError, match="已变化"):
        ci_runner.enqueue(manager, p, second, "task2")

def test_two_pushes_resolve_exact_commit(monkeypatch, tmp_path):
    import tarfile
    from backend import database
    root = tmp_path / "repo"
    root.mkdir()

    def git(*args):
        return subprocess.check_output(["git", "-c", "user.name=QA", "-c", "user.email=qa@example.invalid",
                                        *args], cwd=root).decode().strip()
    git("init", "-q", "-b", "dev")
    commits = []
    for content in ("one", "two"):
        (root/"README").write_text(content)
        git("add", "README")
        git("commit", "-qm", content)
        commits.append(git("rev-parse", "HEAD"))
    monkeypatch.setattr(ci_runner, "ROOT", tmp_path / "storage")
    monkeypatch.setattr(ci_runner, "node", lambda: "qa")
    monkeypatch.setattr(ci_runner, "git_access", lambda cfg: {})
    monkeypatch.setattr(ci_runner, "images", lambda: {ci_runner.APK: "pinned"})
    monkeypatch.setattr(database, "DB_FILE", tmp_path/"db")
    p = dict(team_id="team", pipeline_id="p", project_type=ci_runner.APK, enabled=True, git_url=root.as_uri())
    for sha, expected in zip(commits, (b"one", b"two")):
        snap = ci_runner.prepare(ci_runner.config(p, "webhook", "dev", "branch", sha))
        assert snap["commit"] == sha
        with tarfile.open(ci_runner.snapshot_path(ci_runner.scope("team", "p"), snap)) as archive:
            assert archive.extractfile("README").read() == expected
    with pytest.raises(ValueError, match="最近 100"):
        ci_runner.prepare(ci_runner.config(p, "webhook", "dev", "branch", "f"*40))


async def test_inventory_poll_cache_and_refresh(monkeypatch):
    monkeypatch.setattr(inventory, "POLL_TIMEOUT", .01)
    gate = threading.Event()
    calls = []

    def fetch(kind, running):
        calls.append((kind, running))
        gate.wait(2)
        return [{"name": "test", "state": "running", "image": "web", "created": "now"}]

    monkeypatch.setattr(inventory, "summaries", fetch)
    inventory._snapshots.clear()
    try:
        first = await inventory.listing("containers", 1, 10, None, "running", True)
        assert first.status_code == 202 and json.loads(first.body)["pending"]
        gate.set()
        await asyncio.sleep(.03)
        assert (await inventory.listing("containers", 1, 10, "web", "running", True))["total"] == 1
        assert (await inventory.listing("containers", 1, 10, "absent", "running", True))["total"] == 0
        assert len(calls) == 1
        await inventory.listing("containers", 1, 10, None, "running", True, True)
        assert len(calls) == 2
    finally:
        gate.set()
        inventory._snapshots.clear()


async def test_fast_image_scopes(monkeypatch):
    calls = []

    def fetch(kind, running, reference=None):
        calls.append((kind, running, reference))
        if kind == "containers":
            return [{"image": "host:5000/web:v2", "image_id": "abc"}] * 2 + [
                {"image": "sha256:123", "image_id": "sha256:123"},
                {"image": "app@sha256:123", "image_id": "abc"},
            ]
        return list(inventory.images(dict(Id="abc", Created=1, RepoTags=["app:v2", "app-other:v3"])))

    monkeypatch.setattr(inventory, "summaries", fetch)
    monkeypatch.setattr(inventory, "_snapshots", {})
    page = await inventory.listing("images", 1, 10, None, None, scope="running")
    assert page["total"] == 3
    assert page["images"][0] == dict(id="abc", repository="host:5000/web", tag="v2", created=None, size=None)
    assert page["images"][1]["tag"] == "<none>"
    assert page["images"][2]["tag"] == "sha256:123"
    page = await inventory.listing("images", 1, 10, "app", None, scope="repository")
    assert page["total"] == 1 and page["images"][0]["tag"] == "v2"
    for bad in ("", "*", "app:1"):
        with pytest.raises(HTTPException) as exc:
            await inventory.listing("images", 1, 10, bad, None, scope="repository")
        assert exc.value.status_code == 422
    assert calls == [("containers", True, None), ("images", False, "app:*")]


async def test_full_inventory_keeps_filtered_snapshot_during_refresh(monkeypatch):
    monkeypatch.setattr(inventory, "_last_full", None)
    monkeypatch.setattr(inventory, "_snapshots", {})
    monkeypatch.setattr(inventory, "POLL_TIMEOUT", 0.1)
    gate = threading.Event()
    original = [{"repository": "api", "tag": "stable", "created": "now"},
                {"repository": "web", "tag": "test", "created": "then"}]
    monkeypatch.setattr(inventory, "summaries", lambda *args: original)
    first = await inventory.listing("images", 1, 10, None, None, poll=True)
    assert first["total"] == 2 and first["snapshot_at"]

    def broken(*args):
        gate.wait(3)
        raise RuntimeError("daemon timeout")

    monkeypatch.setattr(inventory, "summaries", broken)
    try:
        pending = await inventory.listing("images", 1, 10, "api", None, poll=True, force=True)
        assert pending.status_code == 202
        page = json.loads(pending.body)
        assert page["stale"] and page["images"] == original[:1]
    finally:
        gate.set()
    failed = await inventory.listing("images", 1, 10, None, "test", poll=True)
    assert failed["stale"] and failed["refresh_failed"] and failed["images"] == original[1:]
    assert failed["snapshot_at"] == first["snapshot_at"]
    monkeypatch.setattr(inventory, "FULL_TTL", 0)
    with pytest.raises(HTTPException):
        await inventory.listing("images", 1, 10, None, None, poll=True)
