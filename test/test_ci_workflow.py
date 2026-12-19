import asyncio
from contextlib import contextmanager
import hashlib
import hmac
import json

import pytest
from fastapi import HTTPException
from fastapi.responses import JSONResponse

from backend import ci_routes, ci_runner
from backend.ci_workflow import compile_workflow, execute, NotTriggered

SAMPLE = """name: check
on:
  push:
    branches: [dev, 'feature/**']
  workflow_dispatch:
env:
  TARGET: top
jobs:
  test:
    runs-on: ubuntu-latest
    env: {TARGET: test}
    steps:
      - uses: actions/checkout@v4
      - run: test "$TARGET" = test && test -s README.md
      - run: mkdir -p out && echo "$TARGET" > out/result
        env: {TARGET: step}
      - uses: actions/upload-artifact@v4
        with: {name: results, path: out}
  lint:
    runs-on: ubuntu-latest
    steps:
      - run: test "$TARGET" = top
  check:
    needs: [test, lint]
    if: success() && needs.test.result == 'success' && github.ref == 'refs/heads/dev'
    runs-on: ubuntu-latest
    container: {image: ubuntu-latest}
    steps:
      - uses: actions/download-artifact@v4
        with: {name: results, path: copy}
      - run: test "$(cat copy/result)" = step
"""
PATH = ".github/workflows/check.yaml"


def compile_sample(source=SAMPLE, event="push", ref="refs/heads/dev"):
    return compile_workflow(source, PATH, {"ubuntu-latest": "pinned"}, event, ref)


@pytest.mark.parametrize("old,new", [
    ("needs: [test, lint]", "needs: check"),
    ("runs-on: ubuntu-latest", "runs-on: unknown"),
    ("actions/checkout@v4", "untrusted/action@main"),
    ("name: results, path: out", "name: results, path: out, token: fake"),
    ("name: results, path: out", "name: results, path: ../outside"),
    ("success()", "always()"),
    ("success()", "secrets.KEY"),
    ("TARGET: top", "A2D_TOKEN: bad"),
    ("TARGET: top", "TARGET: top\n  TARGET: duplicate"),
    ("workflow_dispatch:", "workflow_dispatch: {inputs: {}}"),
    ("image: ubuntu-latest", "image: ubuntu-latest, volumes: []"),
])
def test_invalid_steps_are_rejected_before_run(old, new):
    with pytest.raises(ValueError, match=PATH):
        compile_sample(SAMPLE.replace(old, new))


class FakeWorker:
    def __init__(self, fail):
        self.fail = fail
        self.values = []

    @contextmanager
    def job(self, image):
        assert image == "pinned"
        yield self

    def checkout(self):
        pass

    def run(self, script, env):
        self.values.append(env["TARGET"])
        if self.fail and env["TARGET"] == "test":
            raise RuntimeError("test failure")

    def upload(self, name, path):
        assert (name, path) == ("results", "out")

    def download(self, name, path):
        assert (name, path) == ("results", "copy")


def test_trigger_and_dag():
    for ref in ("refs/heads/main", "refs/tags/dev"):
        with pytest.raises(NotTriggered):
            compile_sample(ref=ref)
    assert compile_sample(ref="refs/heads/feature/x/y")
    plan = json.loads(json.dumps(compile_sample(event="workflow_dispatch")))
    worker = FakeWorker(False)
    assert execute(plan, "a"*40, worker, print)["check"] == "success"
    assert worker.values == ["test", "step", "top", "top"]
    worker = FakeWorker(True)
    assert execute(plan, "a"*40, worker, print) == dict(test="failure", lint="success", check="skipped")
    assert worker.values == ["test", "top"]


def test_node_must_match(monkeypatch):
    monkeypatch.setenv("A2D_NUC_ID", "nuc")
    monkeypatch.setattr(ci_runner, "command", lambda *a, **kw: b"mac")
    with pytest.raises(ValueError, match="NUC"):
        ci_runner.node()


@pytest.mark.parametrize("platform", ["github", "gitee"])
def test_webhook_auth_and_dedupe(monkeypatch, platform):
    body = json.dumps(dict(ref="refs/heads/dev", after="b"*40)).encode()
    pipeline = dict(webhook_secret="token", pipeline_id="id", project_type="github_actions")
    headers = ({"x-github-event": "push"} if platform == "github"
               else {"x-gitee-event": "Push Hook"})
    calls = []
    expected = dict(platform="GitHub" if platform == "github" else "Gitee", delivery_id="test-delivery")

    class Deliveries:
        def reserve_webhook_delivery(self, *args, **kwargs):
            return {"duplicate": bool(calls)}

        def complete_webhook_delivery(self, key, task):
            assert task == "queued"

    async def dispatch(*args, delivery=None):
        assert delivery == expected
        calls.append(args)
        return JSONResponse({"task_id": "queued"})

    monkeypatch.setattr(ci_routes, "dispatch", dispatch)
    def trigger():
        return asyncio.run(ci_routes.webhook(pipeline, body, headers, Deliveries()))
    with pytest.raises(HTTPException) as exc:
        trigger()
    assert exc.value.status_code == 403
    if platform == "github":
        headers["x-hub-signature-256"] = "sha256=" + hmac.new(b"token", body, hashlib.sha256).hexdigest()
        headers["x-github-event"] = "ping"
        assert json.loads(trigger().body)["ignored"]
        headers["x-github-event"] = "push"
    else:
        headers["x-gitee-token"] = "wrong"
        with pytest.raises(HTTPException) as exc:
            trigger()
        assert exc.value.status_code == 403
        headers.update({"x-gitee-token": "token", "x-gitee-ping": "true"})
        assert json.loads(trigger().body)["ignored"]
        del headers["x-gitee-ping"]
    headers[f"x-{platform}-delivery"] = "test-delivery"
    trigger()
    assert json.loads(trigger().body)["status"] == "duplicate"
    assert calls == [(pipeline, "dev", "branch", "webhook", "b"*40)]


def test_codeup_filters_master_without_scheduling(monkeypatch):
    captured = []
    monkeypatch.setattr(ci_routes.ci_trace, "event", lambda *args: captured.append(args))
    headers = {"codeup-event": "Push Hook", "x-codeup-token": "token"}
    pipeline = dict(webhook_secret="token", pipeline_id="id", team_id="team", project_type=ci_runner.GATEWAY,
                    enabled=True)
    body = json.dumps(dict(ref="refs/heads/master", after="a"*40)).encode()

    class Deliveries:
        released = False

        def reserve_webhook_delivery(self, *args, **kw):
            assert kw["keep_completed"]
            return {"duplicate": False}

        def release_webhook_delivery(self, key):
            self.released = True

    manager = Deliveries()
    response = asyncio.run(ci_routes.webhook(pipeline, body, headers, manager))
    assert json.loads(response.body)["ignored"] and manager.released
    assert captured[0][4] == "skipped"


def test_snapshot_cannot_escape(tmp_path):
    with pytest.raises(ValueError):
        ci_runner.snapshot_path(tmp_path, {"source_id": "/etc/passwd"})


def test_file_ci_cannot_publish_or_switch_team(monkeypatch):
    p = dict(pipeline_id="id", team_id="other", enabled=True,
             git_url="https://github.com/example/project", project_type=ci_runner.GATEWAY)
    with pytest.raises(ValueError, match="推送"):
        ci_runner.config(dict(p, push=True), "manual", "dev", "branch")
    monkeypatch.setenv("A2D_CI_REPOSITORIES", json.dumps({"team": {p["git_url"]: ci_runner.GATEWAY}}))
    with pytest.raises(ValueError, match="授权"):
        ci_runner.git_access(ci_runner.config(p, "manual", "dev", "branch"))


def test_trace_failed_and_skipped_steps(monkeypatch):
    from backend.ci_trace import Trace
    trace = Trace("test")
    writes = []
    monkeypatch.setattr(trace, "save", lambda: writes.append(json.dumps(trace.jobs)))
    execute(compile_sample(), "a"*40, FakeWorker(True), lambda _: None, trace)
    # Two active jobs, three active steps and three skipped entries.
    assert len(writes) == 2 * (2 + 3) + 3
    assert "actions/checkout@v4" in writes[1] and "TARGET" not in writes[-1]
    assert trace.jobs[0]["steps"][-1]["artifact"] == "results"
    assert [j["status"] for j in trace.jobs] == ["failure", "success", "skipped"]
    assert [step["status"] for step in trace.jobs[0]["steps"]] == [
        "success", "failure", "skipped", "skipped"]


@pytest.mark.parametrize("project", [ci_runner.APK, ci_runner.GATEWAY])
def test_codeup_delivery_registration_and_replay(monkeypatch, project):
    from backend import handlers

    p = dict(webhook_secret="token", pipeline_id="p", team_id="t", project_type=project,
             name=project, enabled=True)
    body = json.dumps({"ref": "refs/heads/dev", "after": "b" * 40}).encode()
    headers = {"x-codeup-event": "Push Hook", "x-codeup-token": "token",
               "x-codeup-delivery": "delivery-123"}
    jobs, events, saved = [], [], {}

    class Deliveries:
        def reserve_webhook_delivery(self, key, pipeline_id, **kwargs):
            if saved:
                assert key == saved["key"]
                return {"duplicate": True, "task_id": saved["task_id"]}
            saved.update(key=key, **kwargs)
            return {"reserved": True}

        def complete_webhook_delivery(self, key, task_id):
            saved["task_id"] = task_id

    class Queue:
        def _trigger_task_from_config(self, cfg, **kwargs):
            jobs.append(cfg)
            return "task-1"

    monkeypatch.setattr(handlers, "BuildManager", Queue)
    monkeypatch.setattr(ci_routes.ci_trace, "event", lambda *args: events.append(args))
    first = asyncio.run(ci_routes.webhook(p, body, headers, Deliveries()))
    assert json.loads(first.body)["task_id"] == "task-1"
    assert saved["platform"] == "Codeup" and saved["delivery_id"] == "delivery-123"
    assert jobs[0]["source_commit"] == "b" * 40 and not jobs[0]["should_push"]
    assert jobs[0]["delivery"] == {"platform": "Codeup", "delivery_id": "delivery-123"}
    headers["x-codeup-delivery"] = "delivery-456"
    second = asyncio.run(ci_routes.webhook(p, body, headers, Deliveries()))
    assert len(jobs) == 1 and json.loads(second.body)["status"] == "duplicate"
    assert events[-1][-1]["delivery_id"] == "delivery-456"
    monkeypatch.setattr(Deliveries, "reserve_webhook_delivery", lambda *a, **kw: {"error": "db"})
    with pytest.raises(HTTPException) as e:
        asyncio.run(ci_routes.webhook(p, body, headers, Deliveries()))
    assert e.value.status_code == 503 and len(jobs) == 1


def test_actions_matrix_needs_and_failure():
    sample = SAMPLE.replace("    env: {TARGET: test}", """    strategy:
      matrix:
        include: [{target: test}, {target: second}]
    env: {TARGET: '${{ matrix.target }}'}""").replace("name: results, path: out", "name: '${{ matrix.target }}', path: out")

    class MatrixWorker(FakeWorker):
        def upload(self, name, path):
            assert name in ("test", "second") and path == "out"

    plan = compile_sample(sample)
    assert plan["order"] == ["test__1", "test__2", "lint", "check"]
    worker = MatrixWorker(False)
    assert execute(plan, "a"*40, worker, print)["check"] == "success"
    assert worker.values == ["test", "step", "second", "step", "top", "top"]
    assert execute(plan, "a"*40, MatrixWorker(True), print)["check"] == "skipped"
    for invalid in ("include: []", "target: [one,two,three,four,five]\n        n: [a,b,c,d]",
                    "target: ['bad;command']", "include: [{other: missing}]"):
        with pytest.raises(ValueError):
            compile_sample(sample.replace("include: [{target: test}, {target: second}]", invalid))
    axes = compile_sample(sample.replace("include: [{target: test}, {target: second}]",
                                         "target: [test, second]\n        os: [a, b]"))
    assert len(axes["variants"]["test"]) == 4


def test_redacted_preview():
    from backend.ci_workflow import describe_plan
    plan = compile_sample()
    preview = describe_plan(plan)
    assert [job["name"] for job in preview] == ["test", "lint", "check"]
    assert preview[2]["needs"] == ["test", "lint"]
    assert preview[0]["steps"][-1]["artifact"] == "results"
    assert "echo" not in json.dumps(preview) and "TARGET" not in json.dumps(preview)
