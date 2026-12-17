from contextlib import nullcontext
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from backend import android_qa_release as release


@pytest.fixture
def context(tmp_path, monkeypatch):
    from backend import pipeline_signing
    for attr, val in {"TEAM": "team", "PIPELINE": "qa", "SOURCE": "https://example.org/app.git", "NUC": "worker"}.items():
        monkeypatch.setattr(release, attr, val)
    monkeypatch.setattr(pipeline_signing, "authorize", lambda *args: pipeline_signing.mounts())
    monkeypatch.setenv("A2D_ANDROID_QA_SIGNER_IMAGE", "sha256:" + "a"*64)
    monkeypatch.setattr(release.subprocess, "run", Mock())
    monkeypatch.setattr(release.time, "sleep", Mock())
    task = "00000000-0000-4000-8000-000000000001"
    snapshot = dict(initial_trigger="webhook", project="feige-android", builder=release.NUC,
                    ref="refs/heads/dev", commit="a"*40, config_sha256="b"*64, image="image",
                    source_sha256="c"*64, run_id="run")
    cfg = dict(team_id=release.TEAM, pipeline_id=release.PIPELINE, git_url=release.SOURCE,
               project_type=snapshot["project"], branch="dev", git_ref_type="branch",
               source_commit=snapshot["commit"], ci=snapshot, trigger_source="webhook")
    worker = SimpleNamespace(task=task, directory=tmp_path, cfg=cfg, log=Mock(),
                             trace=SimpleNamespace(span=lambda *a: nullcontext({})))
    record = dict(snapshot, task_id=task, team_id=release.TEAM, pipeline_id=release.PIPELINE,
                  toolchain=dict(image="image"), id="d"*64, version="1.0.0", version_code=3)
    store = Mock()
    store.verify.return_value = record
    calls = []

    def command(args, **kw):
        calls.append(args)
        if args[-1] == "stage":
            return b'{"status":"signed","sha256":"abc"}'
        if args[-1] == "publish":
            return b'{"status":"published","sha256":"abc","version":"1.0.0","code":3,"revision":7}'

    return [worker, store, record, lambda: True, lambda: snapshot.copy(), command], calls


@pytest.mark.parametrize("key,value", [
    ("team_id", "other"), ("trigger_source", "manual"), ("trigger_source", "retry"),
    ("git_url", release.SOURCE + ".invalid"), ("branch", "master"), ("pipeline_id", "other"),
    ("git_ref_type", "tag"), ("project_type", "feige-gateway")])
def test_wrong_scope_never_starts_signer(context, key, value):
    args, calls = context
    args[0].cfg[key] = value
    release.release(*args)
    assert calls == []


def test_off_by_default(context, monkeypatch):
    args, calls = context
    monkeypatch.delenv("A2D_ANDROID_QA_SIGNER_IMAGE")
    release.release(*args)
    assert not calls


def test_recheck_before_publication(context):
    args, calls = context
    old = args[4]()
    args[4] = Mock(side_effect=[old, dict(old, commit="e"*40)])
    with pytest.raises(ValueError):
        release.release(*args)
    assert calls[-1][-1] == "stage"
    release.subprocess.run.assert_called_once()


def test_cancel_after_signing(context):
    args, calls = context
    args[3] = Mock(side_effect=[True, True, False])
    with pytest.raises(ValueError):
        release.release(*args)
    assert not any(c[-1] == "publish" for c in calls)


def test_scoped_command(context):
    args, calls = context
    release.release(*args)
    assert [cmd[-1] for cmd in calls[1:]] == ["stage", "publish"]
    assert "--read-only" in calls[0] and "--cap-drop=ALL" in calls[0]
    assert calls[0].count("--mount") == 2 and not any("docker.sock" in v for v in calls[0])
    release.subprocess.run.assert_called_once()


def test_bad_readback_is_failure(context):
    args, _ = context
    command = args[-1]
    args[-1] = lambda cmd, **kw: (json.dumps(dict(status="published", sha256="changed"))
                                  if cmd[-1] == "publish" else command(cmd, **kw))
    with pytest.raises(ValueError, match="回读"):
        release.release(*args)
