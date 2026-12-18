import hashlib
import io
import subprocess
import tarfile
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock

import pytest
import yaml

from backend import ci_matrix, ci_runner, pipeline_flow
from backend.file_artifacts import FileArtifacts


def plan(rows):
    return {"strategy": {"matrix": {"include": rows}}, "directory": "dist/{version}",
            "prepare": [{"name": "prepare", "run": "mkdir -p dist"}],
            "run": 'mkdir -p "$MATRIX_DIR"; echo "$MATRIX_PLATFORM" > "$MATRIX_DIR/$MATRIX_FILE"'}


@pytest.mark.parametrize("single", [True, False])
def test_matrix_generic(tmp_path, monkeypatch, single):
    monkeypatch.setenv("COPYFILE_DISABLE","1")
    rows = [dict(platform="web", file="ui.zip"), dict(platform="device", file="firmware.bin")]
    build = plan(rows)
    if single:
        build["outputs"] = build.pop("strategy")["matrix"]["include"]
        build["run"] = ('mkdir -p "$OUTPUT_DIR"; echo web > "$OUTPUT_DIR/ui.zip"; '
                        'echo device > "$OUTPUT_DIR/firmware.bin"')
    meta = dict(project="matrix", commit="b"*40, builder="worker", config_sha256=ci_matrix.fingerprint(build))
    worker = Mock(snapshot=dict(image="image", build=build), meta=meta, exec=[])
    worker.trace.span.side_effect = lambda *args: nullcontext({})
    worker.job.return_value = nullcontext()
    worker.shell.side_effect = lambda args, env=None: subprocess.run(args, cwd=tmp_path, env=env, check=True)
    store = FileArtifacts(tmp_path / "artifacts")
    def cmd(args):
        return subprocess.check_output(args, cwd=tmp_path)
    def write(args, stream):
        stream.write(cmd(args))
        stream.seek(0)
    result = ci_matrix.execute(worker, store, cmd, write)
    assert result["outputs" if single else "matrix"] == rows and result["publishable"] is False
    assert set(store.verify(result["id"])["files"]) == {"ui.zip", "firmware.bin", "build.txt", "SHA256SUMS"}
    assert worker.shell.call_count == (2 if single else 3)
    run = {"plan":{"flow":{"downstream":[dict(ref="x",artifact="device")]}}, "artifacts":[result]}
    assert pipeline_flow.resolve_outputs(run)["device"] == "sha256:" + hashlib.sha256(b"device\n").hexdigest()
    build["run"] = "false"
    with pytest.raises(ValueError, match="摘要"):
        ci_matrix.execute(worker, store, cmd, write)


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
