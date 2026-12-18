import hashlib
import io
import subprocess
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from backend.file_artifacts import APK, GATEWAY, FileArtifacts, expected_files
from backend.ci_presets import ANDROID_BUILD, GATEWAY_BUILD


def bundle(project=GATEWAY):
    names = expected_files(project, "1.2.3")
    spec = dict(project=project, commit="e" * 40, version="1.2.3", toolchain="fixture", builder="test")
    if project == GATEWAY:
        arm = b"\x7fELF\x01\x01" + bytes(12) + b"\x28\x00" + b"1.2.3"
        data = [arm] * 3 + [b"#!/bin/sh"] * 3
    else:
        spec.update(version_code=8321, certificate_sha256="b" * 64)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as apk:
            for lib in ("libapp.so", "libflutter.so"):
                apk.writestr("lib/arm64-v8a/" + lib, b"test")
        data = [buf.getvalue(), b"debug info",
                b"package: name='com.example.feige_app.test' versionCode='8321' versionName='1.2.3'\n"
                b"native-code: 'arm64-v8a'\n",
                b"Signer #1 certificate SHA-256 digest: " + b"b" * 64 + b"\n"]
    spec["sha256"] = hashlib.sha256(data[0]).hexdigest()
    return spec, list(zip(names, data))


def stream(files):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        for name, data in files:
            item = tarfile.TarInfo(name)
            if data is None:
                item.type = tarfile.SYMTYPE
                item.linkname = "/etc/passwd"
                tar.addfile(item)
            else:
                item.size = len(data)
                tar.addfile(item, io.BytesIO(data))
    buf.seek(0)
    return buf


class FileArtifactTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = FileArtifacts(tmp.name)

    def save(self, project=GATEWAY):
        spec, files = bundle(project)
        return self.store.archive(spec, stream(files))["id"]

    def test_snapshot_keeps_history_and_restores_without_build(self):
        first = self.save()
        second = self.save()
        self.assertNotEqual(first, second)
        restored = FileArtifacts(self.store.root)
        self.assertEqual([v["id"] for v in restored.list(GATEWAY)], [second, first])
        self.assertFalse(restored.verify(first)["publishable"])
        output = io.BytesIO()
        restored.download(first, "linux-arm", output)
        self.assertEqual(output.getvalue(), bundle()[1][0][1])

    def test_apk_and_gateway_are_distinct(self):
        self.save()
        key = self.save(APK)
        self.assertEqual(self.store.list(APK), [self.store.verify(key)])
        self.assertEqual(self.store.get(key)["version_code"], 8321)
        for name in ["../build.txt", "/etc/passwd", "linux-arm"]:
            with self.assertRaises(ValueError):
                self.store.download(key, name, io.BytesIO())
        with self.assertRaises(ValueError):
            self.store.get("../other-team")

    def test_bad_files_never_visible(self):
        spec, files = bundle()
        for bad in [files[:-1], files + [files[0]], [("../linux-arm", b"x")],
                    [("linux-arm", None)], [("linux-arm", b"")] + files[1:],
                    [("linux-arm", b"not ELF")] + files[1:]]:
            with self.assertRaises(ValueError):
                self.store.archive(spec, stream(bad))
        with patch("backend.file_artifacts.MAX_BYTES", 8), self.assertRaises(ValueError):
            self.store.archive(spec, stream(files))
        self.assertEqual(list(self.store.root.iterdir()), [])

    def test_wrong_channel_code_certificate_or_digest_rejected(self):
        spec, files = bundle(APK)
        for changes in (dict(version_code=6321), dict(certificate_sha256="c" * 64),
                        dict(sha256="0" * 64), dict(commit="dev")):
            with self.assertRaises(ValueError):
                self.store.archive(dict(spec, **changes), stream(files))
        for src, dest in [(b".test", b""), (b"arm64-v8a", b"x86_64")]:
            with self.assertRaises(ValueError):
                self.store.archive(spec, stream([(k, v.replace(src, dest) if k == "apk-metadata.txt"
                                                  else v) for k, v in files]))
        self.assertEqual(self.store.list(), [])

    def test_corrupt_download_fails_before_returning_bytes(self):
        key = self.save()
        folder = self.store.root / key
        path = folder / "linux-arm"
        path.write_bytes(b"x" * path.stat().st_size)
        sink = io.BytesIO()
        with self.assertRaises(ValueError):
            self.store.download(key, "linux-arm", sink)
        self.assertEqual(sink.getvalue(), b"")
        path.unlink()
        path.symlink_to(folder / "build.txt")
        with self.assertRaises(ValueError):
            self.store.verify(key)
        (folder / "manifest.json").write_bytes(b"{}")
        with self.assertRaises(ValueError):
            self.store.get(key)

    def test_build_scripts_are_valid_and_prefer_domestic_sources(self):
        subprocess.run(["sh", "-n", "-c", GATEWAY_BUILD], check=True)
        subprocess.run(["sh", "-n", "-c", ANDROID_BUILD], check=True)
        self.assertLess(GATEWAY_BUILD.index("mirrors.aliyun.com"), GATEWAY_BUILD.index("goproxy.cn"))
        self.assertIn("registry.npmmirror.com", GATEWAY_BUILD)
        self.assertIn("maven.aliyun.com/repository/google", ANDROID_BUILD)
        self.assertIn("project.buildscript.repositories", ANDROID_BUILD)
        self.assertIn("PREFER_PROJECT", ANDROID_BUILD)
        self.assertIn("gradle.projectsLoaded { loaded ->", ANDROID_BUILD)
        self.assertIn("loaded.rootProject.allprojects { project ->", ANDROID_BUILD)
        self.assertIn("platforms/android-35/android.jar", ANDROID_BUILD)
        self.assertIn("distributionSha256Sum=", ANDROID_BUILD)
        self.assertLess(ANDROID_BUILD.index("pub.flutter-io.cn\"|g"),
                        ANDROID_BUILD.index("flutter pub get --enforce-lockfile"))
        self.assertLess(ANDROID_BUILD.index("bash tools/build_apk.sh test"),
                        ANDROID_BUILD.rindex("sha256sum -c -"))
        self.assertLess(GATEWAY_BUILD.index("make verify-release"),
                        GATEWAY_BUILD.rindex("sha256sum -c -"))


def test_download_bundle_preserves_only_known_executables(tmp_path):
    store = FileArtifacts(tmp_path)
    for project in (GATEWAY, APK):
        spec, files = bundle(project)
        key = store.archive(spec, stream(files))["id"]
        tar = io.BytesIO()
        store.export(key, tar)
        tar.seek(0)
        with tarfile.open(fileobj=tar) as reader:
            for item in reader:
                executable = project == GATEWAY and item.name in dict(files)
                assert item.mode == (0o755 if executable else 0o644)


def test_scoped_verify_and_redacted_history(tmp_path, monkeypatch):
    import json
    import pytest
    from fastapi import HTTPException
    from backend import ci_routes

    spec, files = bundle()
    spec.update(team_id="team", pipeline_id="pipe")
    store = FileArtifacts(tmp_path)
    key = store.archive(spec, stream(files))["id"]
    pipeline = {"team_id": "team", "pipeline_id": "pipe"}

    def lookup(request, pipeline_id, permission):
        assert permission == "view" and pipeline_id == "pipe"
        return pipeline

    monkeypatch.setattr(ci_routes, "pipeline_for", lookup)
    monkeypatch.setattr(ci_routes, "access", lambda p: store)
    result = ci_routes.verify(None, "pipe", key)
    assert json.loads(result.body) == dict(id=key, verified=True, files=len(store.get(key)["files"]), publishable=False)
    (tmp_path / key / files[0][0]).write_bytes(b"changed")
    with pytest.raises(HTTPException) as exc:
        ci_routes.verify(None, "pipe", key)
    assert exc.value.status_code == 409
    pipeline["team_id"] = "other"
    with pytest.raises(HTTPException) as exc:
        ci_routes.verify(None, "pipe", key)
    assert exc.value.status_code == 404
    ci = dict(commit="e"*40, plan={"env": {"PRIVATE": "secret"}}, ref="dev")
    assert ci_routes.history_fields({"task_config": {"ci": ci}}) == {
        "ci": {"ref": "dev", "commit": ci["commit"]}}
    assert not ci_routes.history_fields({})


def test_builtin_presets_use_workflow_with_original_validation(tmp_path, monkeypatch):
    """Exercise both old, plan-less snapshots without running a signer or a real application build."""
    from contextlib import nullcontext
    from backend import ci_runner as ci

    monkeypatch.setenv("COPYFILE_DISABLE", "1")
    monkeypatch.setattr(ci, "allocate_code", lambda formal: 8321)
    original = ci.command
    for project in (APK, GATEWAY):
        folder = tmp_path / project
        folder.mkdir()
        monkeypatch.chdir(folder)
        metadata, files = bundle(project)
        cfg = dict(team_id="team", pipeline_id="preset", project_type=project)
        script = ci.native_script(project, cfg)
        cfg["ci"] = dict(builder="local", image="fixture", commit=metadata["commit"],
                         ref="refs/heads/dev", source_id="a"*32,
                         config_sha256=hashlib.sha256(script.encode()).hexdigest())
        worker = ci.Worker("task", cfg, print, tmp_path)
        worker.job = lambda image: nullcontext(worker)
        worker.checkout = worker.prepare_files
        worker.exec = []
        worker.trace.save = lambda: None

        def command(args, **kwargs):
            if args[0] == "sha256sum":
                return original(args, **kwargs)
            if args[0] in ("cat", "awk"):
                return b"1.2.3"
            if args[-1] == ci.REHEARSAL_KEY:
                return b"b"*64
            return b"fixture"

        def generate(args, env=None):
            assert args[2] == script
            if project == APK:
                assert args[0] == "bash" and args[-1] == "6321"
            for name, data in files:
                path = Path(worker.folder) / name
                path.parent.mkdir(exist_ok=True, parents=True)
                path.write_bytes(data)

        monkeypatch.setattr(ci, "command", command)
        worker.shell = generate
        store = FileArtifacts(folder / "archives")
        result = worker.workflow(store)
        assert not result["publishable"]
        assert store.verify(result["id"])["files"][files[0][0]]["sha256"] == metadata["sha256"]
        assert [j["name"] for j in worker.trace.jobs] == ["build", "制品归档"]
