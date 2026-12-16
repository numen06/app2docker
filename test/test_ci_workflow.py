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


def test_webhook_auth_and_dedupe(monkeypatch):
    body = json.dumps(dict(ref="refs/heads/dev", after="b"*40)).encode()
    pipeline = dict(webhook_secret="token", pipeline_id="id")
    headers = {"x-github-event": "push"}
    calls = []

    class Deliveries:
        def reserve_webhook_delivery(self, *args, **kwargs):
            return {"duplicate": bool(calls)}

        def complete_webhook_delivery(self, key, task):
            assert task == "queued"

    async def dispatch(*args):
        calls.append(args)
        return JSONResponse({"task_id": "queued"})

    monkeypatch.setattr(ci_routes, "dispatch", dispatch)
    def trigger():
        return asyncio.run(ci_routes.webhook(pipeline, body, headers, Deliveries()))
    with pytest.raises(HTTPException) as exc:
        trigger()
    assert exc.value.status_code == 403
    headers["x-hub-signature-256"] = "sha256=" + hmac.new(b"token", body, hashlib.sha256).hexdigest()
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
    monkeypatch.setattr(trace, "save", lambda: None)
    execute(compile_sample(), "a"*40, FakeWorker(True), lambda _: None, trace)
    assert [j["status"] for j in trace.jobs] == ["failure", "success", "skipped"]
    assert [step["status"] for step in trace.jobs[0]["steps"]] == [
        "success", "failure", "skipped", "skipped"]
