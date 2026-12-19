import hashlib
import io
import subprocess
import tarfile
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock

import pytest
import yaml

from backend import ci_matrix, ci_runner, ci_trace, file_artifacts, pipeline_flow
from backend.file_artifacts import FileArtifacts


def plan(rows):
    return {"strategy": {"matrix": {"include": rows}}, "directory": "dist/{version}",
            "prepare": [{"name": "prepare", "run": "mkdir -p dist"}],
            "run": 'mkdir -p "$MATRIX_DIR"; echo "$MATRIX_PLATFORM" > "$MATRIX_DIR/$MATRIX_FILE"'}


def local_worker(tmp_path, monkeypatch, build=None, workflow=None):
    monkeypatch.setenv("COPYFILE_DISABLE", "1")
    monkeypatch.chdir(tmp_path)
    snapshot = dict(image="pinned", commit="b"*40, ref="refs/heads/main", builder="worker",
                    source_id="a"*32)
    if build:
        snapshot.update(build=build, config_sha256=ci_matrix.fingerprint(build))
        native = ci_runner.native_plan({}, snapshot)
        if "outputs" in build:
            snapshot["plan_sha256"] = ci_runner.plan_digest(native)
        else:
            snapshot["plan"] = native  # Legacy expanded snapshot
    else:
        snapshot["plan"] = ci_runner.compile_workflow(workflow, "ci.yml", {"linux": "pinned"},
                                                       "push", snapshot["ref"])
        snapshot["config_sha256"] = snapshot["plan"]["sha256"]
    cfg = dict(project_type="matrix" if build else "github_actions", team_id="team",
               pipeline_id="pipeline", workflow_path="ci.yml", ci=snapshot)
    worker = ci_runner.Worker("task", cfg, print, tmp_path)
    worker.trace.save = lambda: None
    worker.job = lambda image: nullcontext(worker)
    worker.checkout = lambda: worker.prepare_files() if build else None
    worker.exec = []
    command = ci_runner.command
    def local_command(args, **kwargs):
        if args[:3] == ["docker", "exec", "-i"]:
            assert args[4] == "tar" and args[-1].startswith("/work/")
            args = [*args[4:-1], args[-1][6:]]
        return command(args, **kwargs)
    monkeypatch.setattr(ci_runner, "command", local_command)
    worker.shell = Mock(side_effect=lambda args, env=None: subprocess.run(args, env=env, check=True))
    return worker, FileArtifacts(tmp_path / "artifacts")


@pytest.mark.parametrize("single", [True, False])
def test_matrix_generic(tmp_path, monkeypatch, single):
    rows = [dict(platform="web", file="ui.zip"), dict(platform="device", file="firmware.bin")]
    build = plan(rows)
    if single:
        build["outputs"] = build.pop("strategy")["matrix"]["include"]
        build["run"] = ('mkdir -p "$OUTPUT_DIR"; echo web > "$OUTPUT_DIR/ui.zip"; '
                        'echo device > "$OUTPUT_DIR/firmware.bin"')
    worker, store = local_worker(tmp_path, monkeypatch, build)
    result = worker.workflow(store)
    assert [s["artifact"] for s in worker.trace.jobs[0]["steps"] if s.get("uses") == "actions/upload-artifact@v4"] == ["web", "device"]
    assert [j["status"] for j in worker.trace.jobs] == ["success", "success"]
    assert [r["platform"] for r in result] == ["web", "device"]
    assert len({r["id"] for r in result}) == len(store.list()) == 2
    assert [s["platform"] for s in worker.trace.jobs[1]["steps"]] == ["web", "device"]
    assert store.verify_attempt("task", worker.snapshot)
    monkeypatch.setattr(store, "get", Mock(wraps=store.get))
    for record, row in zip(result, rows):
        assert record["outputs" if single else "matrix"] == [row] and not record["publishable"]
        store.get.reset_mock()
        expected = {row["file"], "build.txt", "SHA256SUMS"}
        assert set(store.verify(record["id"])["files"]) == expected
        store.get.assert_called_once_with(record["id"])
        buf = io.BytesIO()
        store.export(record["id"], buf)
        buf.seek(0)
        with tarfile.open(fileobj=buf) as archive:
            assert set(archive.getnames()) == expected
    assert worker.shell.call_count == (2 if single else 3)
    run = {"plan":{"flow":{"downstream":[dict(ref="x",artifact="device"),dict(ref="y",artifact="web")]}},
           "artifacts":result[::-1]}
    archives = {}
    bindings = pipeline_flow.resolve_outputs(run, archives)
    assert bindings["device"] == "sha256:" + hashlib.sha256(b"device\n").hexdigest()
    assert archives == {"web":result[0]["id"], "device":result[1]["id"]}
    (store.root / result[-1]["id"]).rename(tmp_path / "missing")
    assert not store.verify_attempt("task", worker.snapshot)
    build["run"] = "false"
    with pytest.raises(ValueError, match="摘要"):
        worker.workflow(store)


def test_broken_upload_no_partial_version(tmp_path, monkeypatch):
    build = dict(directory="out", run="mkdir out && echo ok > out/site",
                 outputs=[dict(platform="web", file="site"), dict(platform="device", file="missing")])
    worker, store = local_worker(tmp_path, monkeypatch, build)
    with pytest.raises(ValueError, match="工作流有任务失败"):
        worker.workflow(store)
    assert not store.list()
    assert worker.trace.jobs[0]["steps"][-1]["status"] == "failure"


def test_actions_upload_download(tmp_path, monkeypatch):
    worker, store = local_worker(tmp_path, monkeypatch, workflow="""on: push
jobs:
  build:
    runs-on: linux
    steps:
      - uses: actions/checkout@v4
      - run: mkdir out && echo web > out/site && echo device > out/firmware
      - uses: actions/upload-artifact@v4
        with: {name: web, path: out/site}
      - uses: actions/upload-artifact@v4
        with: {name: device, path: out/firmware}
  verify:
    needs: build
    runs-on: linux
    steps:
      - uses: actions/download-artifact@v4
        with: {name: device, path: copy}
      - run: grep -q device copy/firmware
""")
    worker.workflow(store)
    assert {store.verify(r["id"])["artifact_name"] for r in store.list()} == {"web", "device"}
    assert worker.shell.call_count == 2
    assert all(not item["publishable"] for item in store.list())


@pytest.mark.parametrize("bad", [
    [], [{"platform":"a","file":"../x"}], [{"platform":"a","file":"SHA256SUMS"}],
    [{"platform":"a","file":"x","format":"bad"}], [{"platform":"a","file":"x","companions":["x/y"]}],
    [{"platform":"a","file":"x"}, {"platform":"a","file":"y"}],
    [{"platform":"a","file":"x"}, {"platform":"b","file":"x"}],
    [{"platform":"a;exit","file":"x"}],
])
def test_invalid_rows(bad):
    with pytest.raises(ValueError):
        pipeline_flow.validate({"build":plan(bad)})


def test_go_example_and_binary_headers(tmp_path):
    doc = yaml.safe_load((Path(__file__).parents[1] / "docs/examples/go-outputs.yaml").read_text())
    pipeline_flow.validate(doc)
    matrix = ci_matrix.targets(doc["build"])
    with pytest.raises(ValueError, match="outputs"):
        ci_matrix.validate(dict(doc["build"], strategy={"matrix":{"include":matrix}}))
    assert len(matrix) == 6 and len(ci_matrix.filenames(matrix)) == 7
    binary = tmp_path / "binary"
    for row in matrix:
        fmt = row["format"]
        if fmt.startswith("elf"):
            bits, cpu = {"elf-arm":(1,40), "elf-arm64":(2,183), "elf-amd64":(2,62)}[fmt]
            data = b"\x7fELF" + bytes([bits,1]) + bytes(12) + bytes([cpu,0])
        elif fmt.startswith("macho"):
            data = b"\xcf\xfa\xed\xfe" + bytes([12 if fmt.endswith("arm64") else 7,0,0,1])
        else:
            data = b"MZ" + bytes(58) + bytes([64,0,0,0]) + b"PE\0\0\x64\x86"
        binary.write_bytes(data)
        ci_matrix.verify_binary(binary, fmt)
        for other in matrix:
            if other != row:
                with pytest.raises(ValueError):
                    ci_matrix.verify_binary(binary, other["format"])


def test_matrix_archive_atomic(tmp_path):
    store = FileArtifacts(tmp_path)
    rows = [dict(platform="web", file="app", companions=["web/map"])]
    spec = dict(matrix=rows, project="matrix", builder="x", toolchain={}, version="1",
                commit="a"*40, checksums={name:hashlib.sha256(b"ok").hexdigest() for name in ("app","web/map")})
    for files in (["app"],["app","web/map"]):
        stream = io.BytesIO()
        with tarfile.open(fileobj=stream, mode="w") as tar:
            for name in files:
                item = tarfile.TarInfo(name)
                item.size = 3
                tar.addfile(item,io.BytesIO(b"bad"))
        stream.seek(0)
        with pytest.raises(ValueError):
            store.archive(spec,stream)
        assert not store.list()


def test_matrix_runner_authorization(monkeypatch):
    build = plan([dict(platform="board", file="firmware.bin")])
    pipeline = dict(project_type="matrix", pipeline_id="p", team_id="t", enabled=True,
                    git_url="https://example.org/firmware", flow={"build": build}, branch="main")
    cfg = ci_runner.config(pipeline, "webhook", "main", "branch", "b" * 40)
    assert cfg["build"] == build and cfg["should_push"] is False
    for patch in (dict(flow={}), dict(push=True), dict(post_build_webhooks=["callback"]),
                  dict(branch="release"), dict(project_type=ci_runner.APK)):
        with pytest.raises(ValueError):
            ci_runner.config(dict(pipeline, **patch), "manual", "main", "branch")
    monkeypatch.setenv("A2D_CI_REPOSITORIES", "{}")
    with pytest.raises(ValueError, match="授权"):
        ci_runner.git_access(cfg)
    monkeypatch.setattr(pipeline_flow, "get_db_session", nullcontext)
    monkeypatch.setattr(pipeline_flow, "get_effective_permission", lambda *_: "write")
    with pytest.raises(ValueError, match="管理权限"):
        pipeline_flow.validate_update(pipeline, {"build": dict(build, run="other")}, "u")
    monkeypatch.setattr(pipeline_flow, "get_effective_permission", lambda *_: "admin")
    pipeline_flow.validate_update(pipeline, {"build": dict(build, run="other")}, "u")


def test_retry_of_pre_plan_build(tmp_path, monkeypatch):
    build = dict(directory="out", run="make", outputs=[dict(platform="web",file="app.zip")])
    p = dict(team_id="team", pipeline_id="p", project_type="matrix", branch="main",
             enabled=True, flow=dict(build=build))
    previous = dict(image="pinned", build=build, config_sha256=ci_matrix.fingerprint(build),
                    source_id="a"*32, commit="c"*40, ref="refs/heads/main", run_id="run", attempt=1,
                    initial_trigger="manual")
    cfg = ci_runner.config(p, "manual", "main", "branch")
    cfg["ci"] = previous
    plan = ci_runner.native_plan(cfg, previous)
    monkeypatch.setattr(ci_runner, "ROOT", tmp_path)
    monkeypatch.setattr(ci_runner, "prepare", lambda cfg: dict(previous, plan=plan))
    manager = Mock()
    manager.create_task.side_effect = lambda _, **kw: kw
    retry = ci_runner.enqueue(manager, p, cfg, "old")
    assert retry["ci"]["attempt"] == 2 and "plan" not in previous
    assert "plan" not in retry["ci"] and retry["ci"]["plan_sha256"] == ci_runner.plan_digest(plan)
    assert "outputs" not in retry["ci"]
    evidence = ci_trace.queued("new", retry).evidence
    assert evidence["archive_mode"] == "platform"
    assert evidence["outputs"] == build["outputs"] and "make" not in str(evidence)
    third = ci_runner.enqueue(manager, p, retry, "second")
    assert third["ci"]["attempt"] == 3
    third["ci"]["plan_sha256"] = "0"*64
    with pytest.raises(ValueError, match="已变化"):
        ci_runner.enqueue(manager, p, third, "bad")
    retry["ci"]["plan"] = dict(plan, order=[])
    with pytest.raises(ValueError, match="已变化"):
        ci_runner.enqueue(manager, p, retry, "bad")


def test_archive_parts_integrity_and_shared_limit(tmp_path, monkeypatch):
    rows = [dict(platform="first", file="one"), dict(platform="second", file="two")]
    transfers = {}
    checksums = {}
    for row in rows:
        path = tmp_path / (row["platform"] + ".tar")
        with tarfile.open(path, "w") as tar:
            entry = tarfile.TarInfo(row["file"])
            entry.size, entry.mode = 4, 0o755
            tar.addfile(entry, io.BytesIO(b"test"))
        transfers[row["platform"]] = path, hashlib.sha256(path.read_bytes()).hexdigest()
        checksums[row["file"]] = hashlib.sha256(b"test").hexdigest()
    spec = dict(outputs=rows, checksums=checksums, project="matrix", commit="a"*40,
                version="demo", builder="test", toolchain={})
    store = FileArtifacts(tmp_path / "store")
    with pytest.raises(ValueError, match="缺少制品"):
        store.archive(spec, transfers={"first": transfers["first"]})
    with pytest.raises(ValueError, match="重复"):
        store.archive(spec, transfers=dict(transfers, second=transfers["first"]))
    with pytest.raises(ValueError, match="校验失败"):
        store.archive(spec, transfers=dict(transfers, second=(path, "0"*64)))
    monkeypatch.setattr(file_artifacts, "MAX_BYTES", 7)
    with pytest.raises(ValueError, match="超限"):
        store.archive(spec, transfers=transfers)
    assert not list(store.root.iterdir())
    monkeypatch.setattr(file_artifacts, "MAX_BYTES", 8)
    assert store.archive(spec, transfers=transfers)["executable"] == ["one", "two"]


def test_platform_companions_and_failed_batch(tmp_path, monkeypatch):
    rows = [dict(platform="board", file="app", companions=["boot.bin"]),
            dict(platform="web", file="site", format="elf-arm")]
    build = dict(directory="out", outputs=rows,
                 run="mkdir -p out; echo app >out/app; echo boot >out/boot.bin; echo web >out/site")
    worker, store = local_worker(tmp_path, monkeypatch, build)
    with pytest.raises(ValueError, match="目标格式"):
        worker.workflow(store)
    assert not list(store.root.iterdir())
    assert worker.trace.jobs[-1]["status"] == "failure"
    rows[1]["format"] = "file"
    worker, store = local_worker(tmp_path, monkeypatch, build)
    board, web = worker.workflow(store)
    assert set(board["files"]) == {"app", "boot.bin", "build.txt", "SHA256SUMS"}
    assert "boot.bin" not in web["files"]
    (store.root / board["id"] / "boot.bin").write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="损坏"):
        store.verify_attempt("task", worker.snapshot)
    assert store.verify(web["id"])["platform"] == "web"
