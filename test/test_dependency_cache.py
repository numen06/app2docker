import json
from pathlib import Path
import tarfile
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend import database, dependency_cache as cache, pipeline_flow, build_workers
from backend.models import Base, Task, PipelineFlowEvent


@pytest.fixture(autouse=True)
def isolate(tmp_path, monkeypatch):
    monkeypatch.setattr(cache, "DATABASE", tmp_path / "cache.sqlite")
    monkeypatch.setattr(cache, "evidence", lambda *args: None)
    monkeypatch.delenv("A2D_CACHE_DISABLED", raising=False)
    monkeypatch.delenv("A2D_CACHE_TYPES", raising=False)
    monkeypatch.setenv("A2D_CACHE_DAYS", "30")
    monkeypatch.setenv("A2D_CACHE_GB", "50")


def config(**kwargs):
    return {**dict(team_id="t", pipeline_id="p", git_url="https://example.invalid/repo",
                   branch="dev", project_type="go", cache={"mode": "auto"}), **kwargs}


def scope(**changes):
    return cache.identity(config(**changes), "local", "buildkit", "build", "image", ["go"], [])


def test_opt_in_and_off(monkeypatch):
    assert cache.policy("go") == {"mode": "off"}
    monkeypatch.setenv("A2D_CACHE_TYPES", "go,python")
    assert cache.policy("go") == {"mode": "auto"}
    assert cache.policy("rust") == {"mode": "off"}
    assert cache.policy("rust", {"mode": "auto"}) == {"mode": "auto"}
    assert cache.policy("go", {"mode": "off"}) == {"mode": "off"}
    assert cache.policy("go", {"mode": "auto"}, True) == {"mode": "off"}
    monkeypatch.setenv("A2D_CACHE_DISABLED", "1")
    assert cache.policy("go", {"mode": "auto"}) == {"mode": "off"}


@pytest.mark.parametrize("option", [
    None, True, {"mode": "write"}, {"presets": ["npm"]}, {"mode": "custom"},
    {"mode": "custom", "presets": ["all"]}, {"paths": ["/var/run/docker.sock"]},
    {"mode": "custom", "paths": [".cache/../qa"]}, {"mode": "custom", "paths": ["dist"]},
    {"mode": "custom", "paths": [".cache/a", ".cache/a"]}, {"key": "another-team"},
])
def test_reject_unsafe(option):
    with pytest.raises(ValueError):
        pipeline_flow.validate({"cache": option})


def test_auto_tools_and_repo():
    policy = {"mode": "custom", "presets": ["gradle", "dart-pub"], "paths": [".cache/dart"]}
    assert pipeline_flow.repository_flow({"build": {"cache": policy}}) == {"cache": policy}
    with pytest.raises(ValueError):
        pipeline_flow.validate({"source": "repository", "cache": policy})
    assert cache.tools("zip", {}, ["src/go.mod", "web/package-lock.json"]) == ["go", "npm"]
    assert cache.tools("bin", {}, ["idf_component.yml", "Cargo.toml"]) == ["cargo", "esp-idf"]
    assert cache.tools("java", {}, ["build.gradle"]) == ["gradle"]
    assert cache.tools("python", {}, ["uv.lock"]) == ["uv"]
    assert cache.tools("vue", {}, ["pnpm-lock.yaml", "package.json"]) == ["pnpm"]
    assert cache.tools("go", policy, []) == ["dart-pub", "gradle"]
    paths = cache.targets(dict(tools=list(cache.TOOLS), paths=policy["paths"]))
    assert "/work/.cache/dart" in paths
    assert all(not p.startswith(("/run", "/tmp")) and p not in ["/root", "/work", "/root/.gradle",
               "/root/.m2", "/root/.cargo"] for p in paths)


def test_identity():
    key = scope()["key"]
    for change in [{"team_id":"b"}, {"pipeline_id":"q"}, {"branch":"main"}, {"profile":"prod"},
                   {"production":True}, {"git_url":"other"}, {"source_id":"other"}, {"sub_path":"x"},
                   {"should_push":True}, {"git_ref_type":"tag"}]:
        assert scope(**change)["key"] != key
    assert scope(source_commit="new")["key"] == key
    assert scope(pipeline_id=None, created_by="me")["key"] != key
    assert not scope(pipeline_id=None) and not scope(source_mode="local") and not scope(git_url="")
    assert "https" not in json.dumps(scope())


def test_lease_failure_and_expiry(monkeypatch):
    now = [1000.]
    monkeypatch.setattr(cache, "time", SimpleNamespace(time=lambda: now[0]))
    row = cache.acquire(scope())
    assert not cache.acquire(scope())
    assert not cache.clear(row["key"], "t")
    cache.release(row, True)
    current = cache.acquire(scope())
    assert current["token"] != row["token"]
    cache.release(current, False)
    assert not cache.clear(current["key"], "other")
    assert not cache.cleanup("t")
    now[0] += cache.DAY*31
    assert not cache.cleanup("other")
    assert cache.cleanup("t") == 1
    assert not cache.records()


def test_volume_lifecycle(tmp_path, monkeypatch):
    archive = tmp_path / "src.tar"
    with tarfile.open(archive, "w"):
        pass
    volumes = {}
    def docker(*args):
        action = args[1]
        if action == "ls":
            name = args[-1][6:-1]
            return name if name in volumes else ""
        if action == "create":
            volumes[args[-1]] = args[-2].split("=")[1]
        if action == "inspect":
            return json.dumps([dict(Labels={cache.LABEL:volumes[args[-1]]}, Driver="local")])
        if action == "rm":
            del volumes[args[-1]]
    monkeypatch.setattr(cache, "docker", docker)
    worker = SimpleNamespace(cfg=config(), task="id", cache_job="unit", source=archive,
                             snapshot={"cache":{"mode":"auto"}}, log=lambda line: None)
    with cache.file_cache(worker, "image") as first:
        assert worker.cache_data["status"] == "cold"
        assert first.count("--mount") == 2
        assert not cache.clear(cache.records()[0]["key"])
    worker.cfg["cache_off"] = True
    with cache.file_cache(worker, "image") as skipped:
        assert not skipped
    worker.cfg["cache_off"] = False
    worker.snapshot["private_jobs"] = ["unit"]
    with cache.file_cache(worker, "image") as private:
        assert not private
    worker.snapshot["private_jobs"] = []
    with cache.file_cache(worker, "image") as second:
        assert first == second and worker.cache_data["status"] == "reused"
        worker.cache_failed = True
    assert not volumes and not cache.records()
    with cache.file_cache(worker, "image"):
        assert worker.cache_data["status"] == "cold"
    for name in volumes:
        volumes[name] = "other"
    with pytest.raises(ValueError):
        cache.clear(cache.records()[0]["key"])
    assert len(volumes) == 2


@pytest.mark.parametrize("name", [".cache", ".cache/tool", ".cache/tool/source"])
def test_block_source_and_links(tmp_path, name):
    archive = tmp_path / "src.tar"
    with tarfile.open(archive, "w") as f:
        entry = tarfile.TarInfo(name)
        entry.type = tarfile.SYMTYPE
        entry.linkname = "/run/qa"
        f.addfile(entry)
    with pytest.raises(ValueError):
        cache.source_files(archive, [".cache/tool"])


def test_buildkit_namespace(tmp_path):
    (tmp_path / "Dockerfile").write_text("FROM base\nRUN --mount=type=cache,target=/cache echo ok")
    def run(host="local", supported=True, **changes):
        opts = dict(path=tmp_path, buildargs={"BUILDKIT_CACHE_MOUNT_NS":"bad"})
        with cache.image_cache("id", config(**changes), opts, host, supported) as data:
            assert data["status"] == ("off" if changes.get("cache_off") else "namespace" if supported else "legacy")
            assert bool(opts.get("no_cache")) == changes.get("cache_off",False)
            return opts["buildargs"]["BUILDKIT_CACHE_MOUNT_NS"]
    first = run()
    assert first.startswith("a2d-") and run() == first
    assert run("agent") != first and run(branch="master") != first
    assert run("old", False) != run("old", False)
    assert run(cache_off=True) != first
    assert run() == first
    with pytest.raises(ValueError):
        list(build_workers.scheduled_build(None, "id", buildargs={"BUILDKIT_CACHE_MOUNT_NS":"bad"}))


def test_repository_overrides_and_api_permissions(monkeypatch):
    from backend import route_definitions as api
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)
    monkeypatch.setattr(database, "get_db_session", session)
    with session() as db:
        task = Task(task_id="build", task_type="build", team_id="t", pipeline_id="p",task_config=config())
        db.add(task)
        for stage, flow in [("plan", {"source":"repository"}), ("repository", {"cache":{"mode":"off"}})]:
            db.add(PipelineFlowEvent(task_id="build", stage=stage, team_id="t", pipeline_id="p", evidence={"flow":flow}))
        db.commit()
        assert cache.image_config(db, task)["cache"]["mode"] == "off"
    row = cache.acquire(scope())
    cache.release(row, False)
    monkeypatch.setattr(api, "require_auth", lambda req:"member")
    monkeypatch.setattr(api, "get_user_id_by_username", lambda *args:"m")
    monkeypatch.setattr(api, "resolve_team_scope_from_request", lambda db,user,team:team)
    monkeypatch.setattr(api, "require_team_member", lambda *args:SimpleNamespace(role="member"))
    response = api.dependency_caches(None, "t")
    assert not response["manage"] and len(response["items"]) == 1
    assert "token" not in response["items"][0]
    assert not api.dependency_caches(None, "b")["items"]
    with pytest.raises(HTTPException) as exc:
        api.clear_dependency_cache(row["key"], None, "t")
    assert exc.value.status_code == 403 and cache.records()
    engine.dispose()


def test_custom_repository_snapshot(tmp_path, monkeypatch):
    import subprocess
    from backend import ci_runner as runner, release_policy
    repo = tmp_path / "repo"
    repo.mkdir()
    def git(*args):
        subprocess.run(["git", "-C", str(repo), *args], capture_output=True, check=True)
    git("init", "-b", "dev")
    (repo/".app2docker.yaml").write_text("build:\n  cache:\n    mode: custom\n    paths: [.cache/compile]\n")
    git("add", ".")
    git("-c","user.name=CI","-c","user.email=ci@example.invalid","-c","commit.gpgsign=false","commit","-m","test")
    monkeypatch.setattr(runner, "ROOT", tmp_path/"runner")
    monkeypatch.setattr(runner, "node", lambda: "fixture")
    monkeypatch.setattr(runner, "git_access", lambda cfg:{})
    monkeypatch.setattr(runner, "images", lambda: {runner.GATEWAY:"fixture"})
    monkeypatch.setattr(release_policy, "recorded_policy", lambda *_:None)
    (repo/"frontend").mkdir()
    (repo/"frontend"/"package.json").write_text("{}")
    git("add", ".")
    git("-c","user.name=CI","-c","user.email=ci@example.invalid","-c","commit.gpgsign=false","commit","-m","app")
    cfg = config(project_type=runner.GATEWAY, git_url=str(repo), git_ref_type="branch",
                 trigger_source="manual", flow_source="repository",
                 build={"directory":"out","source_paths":["frontend"],"outputs":[{"platform":"linux","file":"x"}],
                        "run":"echo build"})
    snap = runner.prepare(cfg)
    assert snap["cache"] == {"mode":"custom","paths":[".cache/compile"]}
    assert runner.snapshot_path(runner.scope("t","p"), snap).exists()
    assert runner.prepare(dict(cfg, cache_off=True),preview=True)["cache"] == {"mode":"off"}
    with pytest.raises(ValueError, match="产物目录"):
        runner.prepare(dict(cfg,build=dict(cfg["build"],directory=".cache/compile")), preview=True)


@pytest.mark.parametrize("file,tool", [("go/go1.23","go"), ("python/python312","pip"),
                                      ("jar/dragonwell17-build","maven"), ("nodejs/nodejs20","npm")])
def test_template_mounts(tmp_path, monkeypatch, file, tool):
    from unittest.mock import MagicMock
    template = Path("templates") / (file + ".Dockerfile")
    dest = tmp_path / "Dockerfile"
    monkeypatch.setattr(database, "get_db_session", MagicMock())
    for mode in ["auto","off","custom"]:
        value = {"mode":mode}
        if mode=="custom":
            value["presets"] = ["cargo"]
        monkeypatch.setattr(cache,"image_config",lambda *_:config(cache=value))
        dest.write_text(template.read_text())
        cache.render_mounts(template, dest, "id")
        text = dest.read_text()
        assert ("--mount=type=cache" in text) == (mode=="auto")
        if tool == "pip":
            assert ("--no-cache-dir" in text) == (mode!="auto")
        if mode=="auto":
            for target in cache.MOUNTS[tool]:
                assert "target="+target+",sharing=locked" in text
