import pytest

from backend import android_prod_release as prod
from backend import ci_runner as runner
from backend.ci_workflow import NotTriggered


@pytest.fixture(autouse=True)
def bindings(monkeypatch):
    for attr, val in {"TEAM": "team", "PIPELINE": "prod", "SOURCE": "https://example.org/app.git", "NUC": "worker"}.items():
        monkeypatch.setattr(prod, attr, val)


def pipeline(**params):
    return dict(dict(pipeline_id=prod.PIPELINE, team_id=prod.TEAM, git_url=prod.SOURCE,
                     branch="master", project_type=runner.APK, enabled=True), **params)


@pytest.mark.parametrize("change,trigger,branch,kind,rev", [
    ({}, "webhook", "master", "branch", "a"*40),
    ({}, "manual", "dev", "branch", None),
    ({}, "manual", "master", "tag", None),
    ({}, "cli", "master", "branch", "a"*40),
    ({"team_id": "other"}, "cli", "master", "branch", None),
    ({"git_url": "https://example.org/wrong.git"}, "manual", "master", "branch", None),
    ({"pipeline_id": "other"}, "manual", "master", "branch", None),
    ({"cron_expression": "* * * * *"}, "cli", "master", "branch", None),
])
def test_reject_non_release_source(change, trigger, branch, kind, rev):
    with pytest.raises(NotTriggered):
        runner.config(pipeline(**change), trigger, branch, kind, rev)


def test_isolated_production(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "ROOT", tmp_path)
    monkeypatch.setenv("A2D_CI_QA_FLOOR", "8300")
    assert runner.allocate_code(True) == 4327
    assert runner.allocate_code() == 8301
    assert runner.allocate_code(True) == 4328
    for trigger in ("cli", "manual"):
        cfg = runner.config(pipeline(), trigger, "master", "branch")
        script = runner.native_script(runner.APK, cfg)
        assert "build_apk.sh prod" in script and "FEIGE_ANDROID_PROD_KEYSTORE=/run/qa/test.p12" in script
        assert runner.native_script(runner.APK, {}) == runner.ANDROID_BUILD


def test_deny_stale_release():
    cfg = runner.config(pipeline(), "manual", "master", "branch")
    snap = dict(initial_trigger="manual", attempt=1, project=runner.APK, builder=prod.NUC,
                ref="refs/heads/master", commit="a"*40, config_sha256="b"*64, image="fixed",
                source_sha256="c"*64, run_id="run")
    cfg.update(ci=snap, source_commit=snap["commit"])
    record = dict(snap, task_id="t", pipeline_id=prod.PIPELINE, team_id=prod.TEAM,
                  package="com.example.feige_app", channel="prod", toolchain=dict(image="fixed"))
    prod.validate(cfg, record, "t", snap)
    for arg in [dict(commit="e"*40), dict(image="changed"), dict(builder="other")]:
        with pytest.raises(ValueError):
            prod.validate(cfg, record, "t", dict(snap, **arg))
    for arg in [dict(channel="test"), dict(attempt=2), dict(package="com.example.feige_app.test")]:
        with pytest.raises(ValueError):
            prod.validate(cfg, dict(record, **arg), "t", snap)
