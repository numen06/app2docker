"""Immutable file bundles. Only the archive worker can write the store.

The caller selects an authorized store, never a path supplied by a build.
The build only supplies file bytes and cannot mount this directory.
"""
from contextlib import contextmanager
import hashlib
import json
import os
import re
import shutil
import stat
import tarfile
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path

MAX_BYTES = 512 * 1024 * 1024
APK = "feige-android"
GATEWAY = "feige-gateway"
RESCUE = "rescue/linux-arm/"
SYMBOLS = "app.android-arm64.symbols"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def expected_files(project, version):
    require(re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version), "版本号无效")
    if project == APK:
        return [f"feige-android-{version}-arm64.apk", SYMBOLS,
                "apk-metadata.txt", "signing-certificate.txt"]
    require(project == GATEWAY, "不支持的项目")
    return ["linux-arm", RESCUE + "feige-supervisor"] + [
        RESCUE + "runit/bin/" + name for name in ("runit-shim", "runsvdir", "runsv", "sv")
    ]


def digest(file):
    h = hashlib.sha256()
    for chunk in iter(lambda: file.read(1024 * 1024), b""):
        h.update(chunk)
    return h.hexdigest()


def check_outputs(folder, spec, names):
    version = spec["version"]
    if spec["project"] == GATEWAY:
        for name in names[:3]:
            data = (folder / name).read_bytes()
            require(data[:6] == b"\x7fELF\x01\x01" and data[18:20] == b"\x28\x00",
                    f"{name} 不是 ARM 32 位 ELF")
            if name == "linux-arm":
                require(version.encode() in data and b"stub build (no embedfrontend tag)" not in data,
                        "网关版本或嵌入资源错误")
        return dict(platform="linux-arm", channel="snapshot", signed=False)

    formal = spec.get("ref") == "refs/heads/master"
    package = "com.example.feige_app" if formal else "com.example.feige_app.test"
    code = spec["version_code"]
    require(type(code) is int and 0 < code <= 2100000000, "versionCode 无效")
    metadata = (folder / "apk-metadata.txt").read_text().splitlines()
    require(metadata and (metadata[0] + " ").startswith(
        f"package: name='{package}' versionCode='{code}' versionName='{version}' "),
        "APK 包名或版本不匹配")
    require("native-code: 'arm64-v8a'" in metadata, "APK 架构不匹配")
    cert = (folder / "signing-certificate.txt").read_text()
    signers = re.findall(r"^Signer #\d+ certificate SHA-256 digest: (\w+)$", cert, re.M)
    fingerprint = spec["certificate_sha256"]
    require(re.fullmatch("[0-9a-f]{64}", fingerprint) and signers == [fingerprint],
            "测试签名不匹配")
    with zipfile.ZipFile(folder / names[0]) as apk:
        for lib in ("libapp.so", "libflutter.so"):
            require(apk.getinfo("lib/arm64-v8a/" + lib).file_size > 0, "缺少 ARM64 库")
    return dict(platform="arm64-v8a", package=package, channel="prod" if formal else "test",
                certificate_sha256=fingerprint, version_code=code)


def receive(stream, folder, names, executable=None):
    _receive_parts((stream,), folder, names, executable)


def _verified_streams(transfers):
    for path, expected in transfers.values():
        with path.open("rb") as src:
            require(digest(src) == expected, "归档前制品校验失败")
            src.seek(0)
            yield src


def _receive_parts(streams, folder, names, executable):
    """All parts share one allowlist and byte budget, even across platforms."""
    remaining = set(names)
    total = 0
    for stream in streams:
        with tarfile.open(mode="r|*", fileobj=stream) as archive:
            for entry in archive:
                require(entry.name in remaining and entry.isreg() and not entry.issparse(),
                        "无效、重复或非普通制品文件")
                total += entry.size
                require(0 < entry.size and total <= MAX_BYTES, "空文件或制品超限")
                if entry.name.endswith(".txt"):
                    require(entry.size <= 1024 * 1024, "证明文件过大")
                path = folder / entry.name
                path.parent.mkdir(exist_ok=True, parents=True)
                with archive.extractfile(entry) as src, path.open("xb") as dst:
                    shutil.copyfileobj(src, dst)
                if executable is not None and entry.mode & 0o111:
                    executable.append(entry.name)
                remaining.remove(entry.name)
    require(not remaining, "缺少制品 " + ", ".join(sorted(remaining)))


class FileArtifacts:
    def __init__(self, root):
        self.root = Path(root)

    @contextmanager
    def batch(self):
        """Validate each package in private before exposing any of the new IDs."""
        self.root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".batch-", dir=self.root) as tmp:
            staged = FileArtifacts(tmp)
            yield staged
            moved = []
            try:
                for folder in staged.root.iterdir():
                    destination = self.root / folder.name
                    folder.rename(destination)
                    moved.append(destination)
            except OSError:
                for destination in reversed(moved):
                    destination.rename(staged.root / destination.name)
                raise

    def archive(self, spec, stream=None, *, transfers=None):
        require((stream is None) != (transfers is None), "需要唯一的归档来源")
        generic = spec["project"] == "github_actions"
        output_key = "outputs" if "outputs" in spec else "matrix"
        outputs = spec.get(output_key)
        if outputs is not None:
            require(not generic, "工作流制品不能混用原生产物声明")
            from backend.ci_matrix import filenames, validate_targets
            validate_targets(outputs)
            names = filenames(outputs)
        elif generic:
            name = spec["artifact_name"]
            require(re.fullmatch(r"[\w-][\w.-]{0,79}", name), "制品名称无效")
            names = [name + ".tar"]
        else:
            names = expected_files(spec["project"], spec["version"])
        require(re.fullmatch("[0-9a-f]{40}", spec["commit"]), "需要完整提交 SHA")
        self.root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".pending-", dir=self.root) as tmp:
            folder = Path(tmp)
            executable = []
            if stream is not None:
                receive(stream, folder, names, executable)
            elif generic:
                # A normalized Actions tar is already the file to be stored.
                require(set(transfers) == {name}, "制品与声明不符")
                path, expected = transfers[name]
                require(expected == spec["sha256"], "制品摘要不符")
                with path.open("rb") as src, (folder / names[0]).open("xb") as dst:
                    info = os.fstat(src.fileno())
                    require(stat.S_ISREG(info.st_mode) and 0 < info.st_size <= MAX_BYTES, "无效制品或制品超限")
                    shutil.copyfileobj(src, dst)
            else:
                _receive_parts(_verified_streams(transfers), folder, names, executable)
            if outputs is not None:
                from backend.ci_matrix import verify_binary
                for row in outputs:
                    verify_binary(folder / row["file"], row.get("format", "file"))
                details = {output_key: outputs, "executable": executable, "channel": "snapshot", "signed": False}
                if len(outputs) == 1:
                    details["platform"] = outputs[0]["platform"]
            else:
                details = (dict(channel="workflow", platform="linux", artifact_name=name)
                           if generic else check_outputs(folder, spec, names))
            meta = {key: spec[key] for key in ("project", "commit", "version", "builder", "toolchain")}
            for key in ("run_id", "attempt", "parent_task_id", "source_sha256", "task_id", "team_id", "pipeline_id", "config_sha256", "workflow_path", "origin_id", "origin_task_id", "origin_time"):
                if key in spec:
                    meta[key] = spec[key]
            meta.update(details, created_at=datetime.now(timezone.utc).isoformat(), ref=spec.get("ref", "dev"),
                        publishable=False)
            (folder / "build.txt").write_text("".join(f"{k}={v}\n" for k, v in meta.items()))
            files = {}
            for name in names + ["build.txt", "SHA256SUMS"]:
                if name == "SHA256SUMS":
                    (folder / name).write_text("".join(
                        f"{v['sha256']}  {k}\n" for k, v in files.items()))
                with (folder / name).open("rb") as src:
                    files[name] = dict(size=os.fstat(src.fileno()).st_size, sha256=digest(src))
            if outputs is not None:
                require({name: files[name]["sha256"] for name in names} == spec["checksums"],
                        "声明产物与传输内容不一致")
            else:
                require(files[names[0]]["sha256"] == spec["sha256"], "构建输出与传输内容不一致")
            record = dict(meta, files=files)
            raw = json.dumps(record, sort_keys=True, ensure_ascii=False).encode()
            key = hashlib.sha256(raw).hexdigest()
            (folder / "manifest.json").write_bytes(raw)
            folder.rename(self.root / key)
        return dict(id=key, **record)

    def get(self, key):
        require(re.fullmatch("[0-9a-f]{64}", key), "制品 ID 无效")
        folder = self.root / key
        require(not folder.is_symlink(), "存储路径无效")
        raw = (folder / "manifest.json").read_bytes()
        require(hashlib.sha256(raw).hexdigest() == key, "清单已损坏")
        return dict(id=key, **json.loads(raw))

    def list(self, project=None):
        if not self.root.exists():
            return []
        items = (self.get(p.name) for p in self.root.iterdir()
                 if re.fullmatch("[0-9a-f]{64}", p.name))
        return sorted((v for v in items if not project or v["project"] == project),
                      key=lambda v: v["created_at"], reverse=True)

    def verify_attempt(self, task, snapshot):
        """Restart recovery must verify the full declared set, including old shared bundles."""
        found = [r for r in self.list() if r.get("task_id") == task]
        if not found:
            return False
        if snapshot.get("build"):
            from backend.ci_matrix import targets
            expected = targets(snapshot["build"])
            rows = [row for r in found for row in (r.get("outputs") or r.get("matrix") or [])]
            if sorted(rows, key=lambda r: r["platform"]) != sorted(expected, key=lambda r: r["platform"]):
                return False
        for item in found:
            self.verify(item["id"])
        return True

    def download(self, key, name, output):
        self._copy_verified(self.get(key), name, output)

    def _copy_verified(self, record, name, output):
        info = record["files"].get(name)
        require(info, "文件不属于指定制品")
        folder = self.root / record["id"]
        path = folder / name
        require(path.resolve() == folder.resolve() / name and stat.S_ISREG(path.lstat().st_mode),
                "存储文件无效")
        with path.open("rb") as src:
            require(os.fstat(src.fileno()).st_size == info["size"] and digest(src) == info["sha256"],
                    "制品文件已损坏")
            if output is not None:
                src.seek(0)
                shutil.copyfileobj(src, output)

    def verify(self, key):
        record = self.get(key)
        for name in record["files"]:
            self._copy_verified(record, name, None)
        return record

    def export(self, key, output):
        record = self.verify(key)
        if record.get("outputs") or record.get("matrix"):
            executables = set(record["executable"])
        else:
            executables = (set(expected_files(GATEWAY, record["version"]))
                           if record["project"] == GATEWAY else set())
        with tarfile.open(fileobj=output, mode="w|") as archive:
            for name, meta in record["files"].items():
                entry = tarfile.TarInfo(name)
                entry.mode = 0o755 if name in executables else 0o644
                entry.size = meta["size"]
                with (self.root / key / name).open("rb") as src:
                    archive.addfile(entry, src)
