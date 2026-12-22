"""File CI. The service owns source selection, Docker isolation and storage."""
import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import tempfile
import threading
import uuid
from urllib.parse import urlsplit

from backend import ci_matrix, dependency_cache
from backend.ci_trace import Trace
from backend import android_prod_release as prod
from backend.ci_presets import ANDROID_BUILD, GATEWAY_BUILD, REHEARSAL_KEY
from backend.ci_workflow import compile_workflow, execute, check, safe_path, NotTriggered
from backend.file_artifacts import APK, GATEWAY, FileArtifacts, digest, expected_files, MAX_BYTES

ACTIONS = "github_actions"
MATRIX = "matrix"
TYPES = (APK, GATEWAY, ACTIONS, MATRIX)
LOCK = threading.Lock()
ROOT = Path("data/file_ci")


def validate(project, source, path):
    if source == ACTIONS:
        check(project == ACTIONS and re.fullmatch(r"\.github/workflows/[\w.-]+\.ya?ml", path or ""),
              "需要选择 .github/workflows 下的工作流，不能回退为原生构建")
    else:
        check(source == "native" and not path and project != ACTIONS, "配置来源无效，不能回退执行")


def scope(team, pipeline):
    for key in (team, pipeline):
        check(isinstance(key, str) and re.fullmatch(r"[\w-]+", key), "缺少有效团队或流水线")
    return ROOT / team / pipeline


def snapshot_path(base, snapshot):
    source_id = snapshot.get("source_id")
    check(isinstance(source_id, str) and re.fullmatch("[a-f0-9]{32}", source_id), "源码快照 ID 无效")
    return base / "sources" / source_id


def command(args, *, timeout=120, **kwargs):
    try:
        return subprocess.run(args, check=True, timeout=timeout, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, **kwargs).stdout
    except subprocess.CalledProcessError as exc:
        raise ValueError(f"{args[0]} 执行失败，退出码 {exc.returncode}") from None
    except subprocess.TimeoutExpired:
        raise ValueError(f"{args[0]} 执行超时") from None


def node():
    expected = os.getenv("A2D_NUC_ID")
    check(expected and command(["docker", "info", "--format", "{{.ID}}"], timeout=15).decode().strip()
          == expected, "NUC 未配置或节点身份不匹配")
    return expected


def images():
    result = json.loads(os.getenv("A2D_CI_IMAGES", "{}"))
    check(isinstance(result, dict) and all(re.fullmatch(r"sha256:[a-f0-9]{64}", v)
                                           for v in result.values()), "需要固定的 NUC 镜像摘要")
    return result


def config(p, trigger, branch, ref_type, commit=None):
    project = p.get("project_type")
    validate(project, p.get("config_source", "native"), p.get("workflow_path"))
    scope(p.get("team_id"), p.get("pipeline_id"))
    check(p.get("enabled") and project in TYPES, "文件流水线未启用")
    check(trigger in ("manual", "cli", "webhook"), "文件构建仅支持手动或 Push")
    check(not p.get("push") and not p.get("post_build_webhooks") and not p.get("branch_tag_mapping")
          and not p.get("selected_services"), "文件构建不能绑定镜像推送、多服务或构建后回调")
    build = (p.get("flow") or {}).get("build")
    if build is not None:
        check(project in (MATRIX, GATEWAY), "此执行器不支持原生文件构建")
        ci_matrix.validate(build)
    if project == MATRIX:
        check(build and ref_type == "branch" and branch == p.get("branch"), "需要文件构建配置和已授权的配置分支")
    elif prod.production(p):
        if not prod.permitted(p, trigger, branch, ref_type) or commit:
            raise NotTriggered("正式版仅允许手动构建 master 最新提交")
    elif project != ACTIONS:
        if ref_type != "branch" or branch != "dev":
            raise NotTriggered("首批文件构建只接受 dev")
    if trigger == "webhook":
        check(re.fullmatch("[a-f0-9]{40}", commit or ""), "Push 缺少完整提交 SHA")
    return {**{k: p.get(k) for k in ("pipeline_id", "team_id", "git_url", "source_id",
            "created_by", "project_type", "workflow_path", "config_source")},
            "build": build,
            "cache": (p.get("flow") or {}).get("cache"), "production": prod.production(p),
            "flow_source": (p.get("flow") or {}).get("source", "platform"),
            "branch": branch, "git_ref_type": ref_type, "trigger_source": trigger,
            "source_commit": commit, "image_name": project, "tag": "ci", "should_push": False}


def git_access(cfg):
    from backend.git_source_manager import GitSourceManager
    url = cfg["git_url"]
    parsed = urlsplit(url)
    check(parsed.scheme == "https" and parsed.hostname and not parsed.username and not parsed.password
          and not parsed.query and not parsed.fragment and parsed.port in (443, None)
          and re.fullmatch(r"/[\w./-]+", parsed.path) and ".." not in parsed.path, "需要无凭据的 HTTPS 仓库地址")
    allow = json.loads(os.getenv("A2D_CI_REPOSITORIES", "{}"))
    allowed = allow.get(cfg["team_id"], {})
    check(allowed.get(url) == cfg["project_type"], "团队、仓库与构建类型未在 NUC 授权")
    manager = GitSourceManager()
    auth = {}
    if cfg.get("source_id"):
        source = manager.get_source(cfg["source_id"])
        check(source and source["git_url"] == url and source["team_id"] == cfg["team_id"]
              and (source["scope"] == "team" or source["created_by"] == cfg["created_by"]),
              "Git 源不属于当前团队或仓库")
        auth = manager.get_auth_config(cfg["source_id"])
    elif cfg.get("created_by") and parsed.hostname == "codeup.aliyun.com":
        auth = manager.get_personal_credentials_by_prefix(cfg["created_by"], url) or {}
    return auth


def native_script(project, cfg):
    if project != APK:
        return GATEWAY_BUILD
    if not prod.production(cfg):
        return ANDROID_BUILD
    # The build always uses an ephemeral key. The release key only exists in the signer.
    return ANDROID_BUILD.replace("FEIGE_ANDROID_TEST_", "FEIGE_ANDROID_PROD_").replace(
        "bash tools/build_apk.sh test", "bash tools/build_apk.sh prod")


def native_plan(cfg, snapshot):
    """Adapt trusted platform configuration to the same job/step IR as repository workflows."""
    build = snapshot.get("build")
    if build:
        config_hash = ci_matrix.fingerprint(build)
        steps = ci_matrix.build_steps(build)
    else:
        check(cfg["project_type"] in (APK, GATEWAY), "缺少文件构建配置")
        script = native_script(cfg["project_type"], cfg)
        config_hash = hashlib.sha256(script.encode()).hexdigest()
        steps = [
            dict(name="检出源码", uses="actions/checkout@v4"),
            dict(name="测试与打包", kind="build", run=script),
            {"name": "收集预设产物", "uses": "actions/upload-artifact@v4",
             "with": {"name": "package", "path": "package"}},
        ]
    check(snapshot.get("config_sha256", config_hash) == config_hash, "构建配置摘要不匹配")
    event = "push" if snapshot.get("initial_trigger", cfg.get("trigger_source")) == "webhook" else "workflow_dispatch"
    job = dict(image=snapshot["image"], needs=[], steps=steps)
    return dict(jobs={"build": job}, order=["build"], env={}, literal=True, event=event,
                ref=snapshot["ref"], sha256=config_hash, parser=1)


def prepare(cfg, preview=False):
    """Resolve a trusted ref once. Store only a source tar and non-secret metadata."""
    from backend.database import DB_FILE
    from backend.release_policy import recorded_policy
    from backend.app2docker_config import parse_config

    builder = node()
    auth = git_access(cfg)
    directory = scope(cfg["team_id"], cfg["pipeline_id"]) / "sources"
    directory.mkdir(parents=True, exist_ok=True)
    branch = cfg["branch"]
    event = "push" if cfg["trigger_source"] == "webhook" else "workflow_dispatch"
    ref = ("refs/tags/" if cfg["git_ref_type"] == "tag" else "refs/heads/") + (branch or "")
    command(["git", "check-ref-format", ref])
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        root = Path(tmp)
        helper = root / "askpass"
        helper.write_text('#!/bin/sh\ncase "$1" in *Username*) echo "$CI_USER";; *) echo "$CI_PASS";; esac\n')
        helper.chmod(0o700)
        env = dict(PATH=os.environ["PATH"], HOME=tmp, GIT_TERMINAL_PROMPT="0",
                   GIT_CONFIG_NOSYSTEM="1", GIT_ASKPASS=str(helper.resolve()),
                   CI_USER=auth.get("username") or "", CI_PASS=auth.get("password") or "")
        url = cfg["git_url"]
        def git(*args):
            return command(["git", "-c", "http.followRedirects=false", *args], cwd=tmp, env=env)
        git("init", "--bare", "-q")
        git("fetch", "--no-tags", "--depth=1", url, ref)
        sha = git("rev-parse", "FETCH_HEAD^{commit}").decode().strip()
        expected = cfg.get("source_commit")
        if expected and sha != expected:
            check(re.fullmatch("[a-f0-9]{40}", expected) and cfg["git_ref_type"] == "branch",
                  "提交与远端引用不一致")
            # Fetch only the authorized ref. Never accept a detached, unrelated SHA.
            git("fetch", "--no-tags", "--depth=100", url, ref)
            try:
                git("merge-base", "--is-ancestor", expected, "FETCH_HEAD")
            except ValueError:
                raise ValueError("指定提交不在分支最近 100 层历史中") from None
            sha = expected
        def read(revision, path):
            obj = revision + ":" + path
            check(int(git("cat-file", "-s", obj)) <= 131072, "配置文件过大")
            return git("show", obj).decode()
        # A feature branch cannot hide the default branch's release rules.
        git("fetch", "--no-tags", "--depth=1", url, "HEAD")
        default_sha = git("rev-parse", "FETCH_HEAD^{commit}").decode().strip()
        configs = {}
        for revision in dict.fromkeys((sha, default_sha)):
            if git("ls-tree", revision, "--", ".app2docker.yaml"):
                configs[revision] = parse_config(read(revision, ".app2docker.yaml"))
            policy = configs.get(revision, {}).get("release")
            check(not recorded_policy(DB_FILE, url, policy), "受保护发布仓库须通过原发布策略构建")
        mapping = images()
        project = cfg["project_type"]
        snapshot = dict(builder=builder, commit=sha, ref=ref, project=project)
        if cfg.get("flow_source") == "repository":
            from backend.pipeline_flow import repository_flow
            check(sha in configs, "缺少 .app2docker.yaml")
            snapshot["repository_flow"] = repository_flow(configs[sha])
        if project == ACTIONS:
            path = cfg["workflow_path"]
            if event == "workflow_dispatch" and default_sha != sha:
                check(git("ls-tree", default_sha, "--", path), f"{path} 不在默认分支")
                compile_workflow(read(default_sha, path), path, mapping, event, ref)
            check(git("ls-tree", sha, "--", path), f"文件不存在 {path}")
            plan = compile_workflow(read(sha, path), path, mapping, event, ref)
            from backend.pipeline_credentials import references, validate_plan
            validate_plan(cfg, plan)
            snapshot["private_jobs"] = [
                name for name, job in plan["jobs"].items()
                if any(references(item.get("env", {})) for item in (plan, job, *job["steps"]))
            ]
        else:
            check(project in mapping, "缺少 NUC 构建镜像")
            snapshot["image"] = mapping[project]
            if cfg.get("build"):
                snapshot["build"] = cfg["build"]
                if preview:
                    snapshot.update(ci_matrix.declarations(cfg["build"]))
            plan = native_plan(cfg, snapshot)
        cache = (snapshot.get("repository_flow") or {}).get("cache", cfg.get("cache"))
        snapshot["cache"] = dependency_cache.policy(project, cache, cfg.get("cache_off"))
        paths = snapshot["cache"].get("paths", [])
        if paths:
            output_dir = (snapshot.get("build") or {}).get("directory", "")
            check(not output_dir.startswith(".cache/") and output_dir != ".cache", "缓存与产物目录冲突")
            for job in plan["jobs"].values():
                for step in job["steps"]:
                    path = (step.get("with") or {}).get("path", "").removeprefix("./")
                    check(not path or all(path != p and not path.startswith(p + "/") and
                          not p.startswith(path.rstrip("/") + "/") for p in paths), "缓存目录与产物路径冲突")
        snapshot.update(plan=plan, config_sha256=plan["sha256"])
        if not preview:
            paths = ["backend", "frontend", "Makefile", "VERSION", "scripts", "models", "template"] if project == GATEWAY else []
            if snapshot.get("build"):
                paths = snapshot["build"].get("source_paths", [])
            git("archive", "--format=tar", "--output=checkout.tar", sha, *paths)
            archive = root / "checkout.tar"
            with archive.open("rb") as f:
                snapshot["source_sha256"] = digest(f)
            snapshot["source_id"] = uuid.uuid4().hex
            archive.rename(directory / snapshot["source_id"])
        return snapshot


def plan_digest(plan):
    return hashlib.sha256(json.dumps(plan, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def matches_plan(snapshot, plan):
    """Old tasks stored a full plan, newer native tasks pin only its digest."""
    return (("plan" not in snapshot or snapshot["plan"] == plan)
            and ("plan_sha256" not in snapshot or snapshot["plan_sha256"] == plan_digest(plan)))


def enqueue(manager, pipeline, request, retry_of=None, actor=None):
    """Revalidate the source and execution policy before each attempt."""
    previous = request.get("ci") if retry_of else None
    if retry_of:
        check(previous and previous.get("run_id"), "原任务缺少可重试的运行记录")
        check(all(request.get(key) == pipeline.get(key) for key in
                  ("git_url", "source_id", "workflow_path", "project_type")), "流水线来源已变化")
    trigger = (previous.get("initial_trigger") if previous else request["trigger_source"])
    cfg = config(pipeline, trigger, request["branch"], request["git_ref_type"],
                 previous["commit"] if previous else request.get("source_commit"))
    cfg["cache_off"] = request.get("cache_off") is True
    snap = prepare(cfg)
    try:
        if previous:
            plan = snap.get("plan")
            if plan and "plan" not in previous and "plan_sha256" not in previous:
                # Before native plans existed, only the frozen build was stored.
                check(cfg["project_type"] != ACTIONS and native_plan(cfg, previous) == plan,
                      "原任务的执行计划已变化，无法重试")
            check(matches_plan(previous, plan) and
                  all(snap.get(k) == previous.get(k) for k in
                      ("builder", "commit", "config_sha256", "source_sha256", "image", "ref", "repository_flow")),
                  "原任务的源码、配置或执行环境已变化，无法重试")
            snap.update(run_id=previous["run_id"], attempt=previous["attempt"] + 1, parent_task_id=retry_of)
            cfg["trigger_source"] = "retry"
        else:
            snap.update(run_id=str(uuid.uuid4()), attempt=1)
        snap.update(initial_trigger=trigger, actor=actor or trigger)
        if trigger == "webhook" and (previous or request).get("delivery"):
            snap["delivery"] = (previous or request)["delivery"]
        # Native steps are reproducible from the frozen build. Pin their expansion
        # without copying a potentially large shell script once per matrix row.
        if snap.get("plan") and cfg["project_type"] != ACTIONS:
            snap["plan_sha256"] = plan_digest(snap.pop("plan"))
        cfg.pop("build", None)
        cfg.update(ci=snap, source_commit=snap["commit"])
        return manager.create_task("build_from_source", **cfg)
    except Exception:
        snapshot_path(scope(cfg["team_id"], cfg["pipeline_id"]), snap).unlink(missing_ok=True)
        raise


class Worker:
    def __init__(self, task, cfg, log, directory):
        self.task, self.cfg, self.log = task, cfg, log
        self.directory, self.transfers = Path(directory), {}
        self.groups, self.bundle_bytes = {}, 0
        self.cache_job = "build"
        self.trace = Trace(task)
        self.snapshot = cfg["ci"]
        self.base = scope(cfg["team_id"], cfg["pipeline_id"])
        self.source = snapshot_path(self.base, self.snapshot)
        self.name = "a2d-ci-" + task
        self.exec = ["docker", "exec", "-w", "/work", self.name]
        self.meta = {k: self.snapshot[k] for k in ("run_id", "attempt", "parent_task_id", "source_sha256")
                     if k in self.snapshot}
        self.meta.update(team_id=cfg["team_id"], pipeline_id=cfg["pipeline_id"], task_id=task,
                         commit=self.snapshot["commit"], ref=self.snapshot["ref"], project=cfg["project_type"],
                         builder=self.snapshot["builder"], config_sha256=self.snapshot["config_sha256"])

    @contextlib.contextmanager
    def job(self, image):
        check(image in images().values(), "执行器已撤销")
        with dependency_cache.file_cache(self, image) as mounts:
            with self.container(image, mounts):
                try:
                    yield self
                finally:
                    dependency_cache.measure(self)

    @contextlib.contextmanager
    def container(self, image, mounts):
        script = self.cfg["project_type"] == ACTIONS
        flags = ["--network=none", "--cap-drop=ALL", "--tmpfs",
                 "/run/a2d:rw,nosuid,noexec,nodev,size=16m,mode=1777"] if script else []
        if self.cfg["project_type"] == APK:
            flags += ["--tmpfs", "/run/qa:rw,noexec,nosuid,size=1m"]
        command(["docker", "run", "-d", "--rm", "--pull=never", "--name", self.name,
                 "--label", "app2docker.file-ci=" + self.task, "--init", "--pids-limit=1200",
                 "--memory=10g", "--cpus=4", "--security-opt=no-new-privileges", "-w", "/work",
                 *flags, *mounts, "--entrypoint", "sleep", image,
                 "5400" if self.snapshot.get("build") else "3900" if self.cfg["project_type"] == APK else "2100"])
        try:
            yield self
        finally:
            remove_worker(self.task)

    def checkout(self):
        with self.source.open("rb") as src:
            check(digest(src) == self.snapshot["source_sha256"], "源码快照损坏")
            src.seek(0)
            command(["docker", "exec", "-i", self.name, "tar", "--no-same-owner", "-xf", "-", "-C", "/work"],
                    stdin=src)

        if self.cfg["project_type"] != ACTIONS:
            self.prepare_files()

    def shell(self, args, env=None):
        opts = [v for k, val in (env or {}).items() for v in ("-e", k + "=" + val)]
        limit = "3600" if self.cfg["project_type"] == APK else "1800"
        cmd = ["docker", "exec", "-w", "/work", *opts, self.name, "timeout", "-k", "10", limit, *args]
        with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as proc:
            from collections import deque
            tail = deque(maxlen=40)
            count = 0
            while True:
                line = proc.stdout.readline(4096)
                if not line:
                    break
                if count < 500:
                    self.log(line.decode(errors="replace").rstrip())
                else:
                    tail.append(line.decode(errors="replace").rstrip())
                count += 1
            if count > 540:
                self.log(f"已省略 {count - 540} 行日志")
            for line in tail:
                self.log(line)
            check(proc.wait() == 0, f"命令失败，退出码 {proc.returncode}")

    def run(self, script, env):
        build = self.snapshot.get("build")
        if build:
            script = build.get("setup", "") + "\n" + script
            if "outputs" in build:
                env = dict(env, OUTPUT_DIR=self.folder, BUILD_VERSION=self.version)
            elif "MATRIX_PLATFORM" in env:
                env = dict(env, MATRIX_DIR=self.folder, MATRIX_VERSION=self.version)
        elif self.cfg["project_type"] == APK:
            return self.shell(["bash", "-ec", script, "qa", str(self.spec["version_code"] - 2000)])
        from backend.pipeline_credentials import secret_script
        payload = secret_script(self.cfg, self.task, script, env)
        if payload is None:
            self.shell(["sh", "-ec", script], env)
            return
        self.log("此步骤使用流水线凭证，命令输出已隐藏")
        # No secret on the command line, in Docker Config.Env, in task snapshots or logs.
        with subprocess.Popen(["docker", "exec", "-i", "-w", "/work", self.name,
                               "timeout", "-k", "10", "1800", "sh", "-se"],
                              stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL) as proc:
            proc.communicate(input=payload)
            check(proc.returncode == 0, "凭证步骤失败，已隐藏输出")

    def prepare_files(self):
        """Resolve paths inside the checked out worker. No caller controls host paths."""
        build = self.snapshot.get("build")
        self.spec = dict(self.meta, toolchain={"image": self.snapshot["image"]})
        if build:
            self.version = self.meta["commit"][:12]
            if "version_file" in build:
                self.version = command(self.exec + ["head", "-c", "130", build["version_file"]]).decode().strip()
                check(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._+-]{0,126}", self.version), "版本文件无效")
            self.folder = ci_matrix.path(build["directory"].replace("{version}", self.version))
            rows = ci_matrix.targets(build)
            self.groups = {row["platform"]: ci_matrix.filenames([row]) for row in rows}
        else:
            self.prepare_preset()
        self.spec["version"] = self.version
        self.checksums = {}

    def prepare_preset(self):
        project = self.cfg["project_type"]
        if project == APK:
            formal = prod.production(self.cfg)
            self.channel = "prod" if formal else "test"
            code = allocate_code(formal)
            self.log(f"Android {self.channel} · 临时签名 · versionCode {code}")
            cert = command(self.exec + ["sh", "-ec", REHEARSAL_KEY]).decode().strip()
            self.version = command(self.exec + ["awk", '/^version:/ {split($2,v,"+");print v[1]}', "pubspec.yaml"]).decode().strip()
            self.spec.update(version_code=code, certificate_sha256=cert)
            self.spec["toolchain"].update(signing="isolated-validation", flutter="3.44.4")
            self.folder = "build/releases/" + self.channel
        else:
            self.version = command(self.exec + ["cat", "VERSION"]).decode().strip()
            self.spec["toolchain"].update(go=command(self.exec + ["go", "version"]).decode().strip(),
                                          node=command(self.exec + ["node", "-v"]).decode().strip())
            self.folder = f"dist/build/{self.version}-snapshot"
        self.groups = {"package": expected_files(project, self.version)}

    def upload(self, name, path):
        check(name not in self.transfers, "制品重名")
        path = safe_path(path)
        files = self.groups.get(name) if self.groups else None
        if self.groups:
            check(files and (not self.snapshot.get("build") or path == files[0]), "产物与声明不符")
            if self.cfg["project_type"] == APK:
                command(self.exec + ["sh", "-ec", """
                    cp "build/symbols/$2/app.android-arm64.symbols" "build/releases/$2/"
                    cd "build/releases/$2"
                    "$ANDROID_HOME/build-tools/36.0.0/aapt" dump badging "$1" >apk-metadata.txt
                    "$ANDROID_HOME/build-tools/36.0.0/apksigner" verify --print-certs "$1" >signing-certificate.txt
                """, "metadata", files[0], self.channel])
            for item in files:
                raw = command(self.exec + ["sha256sum", self.folder + "/" + item])
                self.checksums[item] = raw.decode().split()[0]
        dest = self.directory / (name + ".tar")
        # Keep only regular files. Never extract a worker tar on the host.
        with tempfile.TemporaryFile() as raw:
            args = ["-C", self.folder, "-cf", "-", "--", *files] if files else ["-cf", "-", "--", path]
            write_tar(self.exec + ["tar", *args], raw)
            total = 0
            seen = set()
            with tarfile.open(fileobj=raw) as src, tarfile.open(dest, "w") as out:
                for member in src:
                    if member.isdir() and not files:
                        continue
                    check(member.isreg() and not member.issparse(), "制品包含链接或特殊文件")
                    rel = safe_path(member.name)
                    if files:
                        check(rel in files, "产物未声明")
                    else:
                        check(rel == path or rel.startswith(path + "/"), "制品路径越界")
                        rel = rel[len(path)+1:] if rel != path else Path(path).name
                    total += member.size
                    if files:
                        self.bundle_bytes += member.size
                        check(self.bundle_bytes <= MAX_BYTES, "版本归档过大")
                    check(rel not in seen and len(seen) < 4096 and total <= MAX_BYTES, "制品重复或超限")
                    seen.add(rel)
                    info = tarfile.TarInfo(rel)
                    info.size, info.mode = member.size, member.mode & 0o755
                    out.addfile(info, src.extractfile(member))
            check(seen and (not files or seen == set(files)), "制品为空或文件缺失")
        with dest.open("rb") as f:
            self.transfers[name] = dest, digest(f)

    def download(self, name, path):
        if name not in self.transfers and re.fullmatch(r"a2d-[0-9a-f]{32}", name):
            from backend.artifact_library import transfer
            row, source = transfer(self.cfg, name[4:])
            folder = safe_path(path)
            command(self.exec + ["mkdir", "-p", folder])
            # Do not extract a user-supplied archive or interpolate a filename in shell code.
            with source.open("rb") as f:
                command(["docker", "exec", "-i", "-w", "/work", self.name,
                         "sh", "-ec", 'set -C; cat > "$1"', "receive", folder + "/" + row["name"]],
                        stdin=f, timeout=600)
            from backend.pipeline_flow import observe
            observe(self.task, "received:" + row["id"], dict(name=row["name"], sha256=row["sha256"]))
            self.log("已接收传递文件 SHA-256 " + row["sha256"])
            return
        check(name in self.transfers, "本次运行没有该制品")
        dest, expected = self.transfers[name]
        with dest.open("rb") as f:
            check(digest(f) == expected, "跨任务制品校验失败")
            f.seek(0)
            command(self.exec + ["mkdir", "-p", safe_path(path)])
            command(["docker", "exec", "-i", self.name, "tar", "--no-same-owner",
                     "-xf", "-", "-C", "/work/" + safe_path(path)], stdin=f)

    def workflow(self, store):
        plan = self.snapshot.get("plan")
        if self.cfg["project_type"] != ACTIONS:
            plan = native_plan(self.cfg, self.snapshot)
            check(matches_plan(self.snapshot, plan), "执行计划与构建配置或摘要不符")
        else:
            check(plan and not plan.get("literal") and plan["sha256"] == self.meta["config_sha256"],
                  "工作流摘要不匹配")
        results = execute(plan, self.meta["commit"], self, self.log, self.trace)
        check("failure" not in results.values(), "工作流有任务失败")
        if self.groups:
            check(self.transfers.keys() == self.groups.keys(), "缺少构建产物")
        if not self.transfers:
            return
        with self.trace.span("制品归档"):
            if self.snapshot.get("build"):
                return self.archive_platforms(store)
            if self.groups:
                with self.trace.span("制品归档", "校验与归档"):
                    self.spec["sha256"] = self.checksums[self.groups["package"][0]]
                    result = store.archive(self.spec, transfers=self.transfers)
                    self.log("归档 " + result["id"])
                    return result
            for name, (dest, sha) in self.transfers.items():
                with self.trace.span("制品归档", name):
                    self.archive_transfer(store, name, dest, sha)

    def archive_platforms(self, store):
        """Keep companions with their primary file. Never combine different platforms."""
        build = self.snapshot["build"]
        key = "outputs" if "outputs" in build else "matrix"
        records = []
        with store.batch() as batch:
            for row in ci_matrix.targets(build):
                name = row["platform"]
                checksums = {f: self.checksums[f] for f in self.groups[name]}
                spec = {**self.spec, key: [row], "checksums": checksums}
                with self.trace.span("制品归档", "归档 · " + name, platform=name):
                    records.append(batch.archive(spec, transfers={name: self.transfers[name]}))
        for record in records:
            self.log("归档 " + record["platform"] + " " + record["id"])
        return records

    def archive_transfer(self, store, name, dest, sha):
        spec = dict(self.meta, workflow_path=self.cfg["workflow_path"], version=self.meta["commit"][:12],
                    artifact_name=name, sha256=sha, toolchain={k: v["image"] for k, v in self.snapshot["plan"]["jobs"].items()})
        self.log("归档 " + store.archive(spec, transfers={name: (dest, sha)})["id"])


def write_tar(cmd, output):
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
        try:
            while chunk := proc.stdout.read(1024 * 1024):
                check(output.tell() + len(chunk) <= MAX_BYTES, "制品超过大小限制")
                output.write(chunk)
            check(proc.wait() == 0, "制品收集失败")
        finally:
            if proc.poll() is None:
                proc.kill()
    output.seek(0)


def allocate_code(formal=False):
    import fcntl
    ROOT.mkdir(exist_ok=True, parents=True)
    with (ROOT / "android.lock").open("a") as guard:
        fcntl.flock(guard, fcntl.LOCK_EX)
        path = ROOT / ("android-prod-code" if formal else "android-code")
        floor = int(os.getenv("A2D_CI_PROD_FLOOR", "4326") if formal else os.environ["A2D_CI_QA_FLOOR"])
        code = max(int(path.read_text()) if path.exists() else 0, floor) + 1
        check(2000 < code <= 2100000000, "Android 版本号无效")
        tmp = path.with_suffix(".tmp")
        tmp.write_text(str(code))
        tmp.replace(path)
        return code


def remove_worker(task):
    if re.fullmatch(r"[\da-f-]{36}", task):
        subprocess.run(["docker", "rm", "-f", "a2d-ci-" + task], timeout=30,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def run_task(manager, task, cfg):
    def log(text):
        manager.add_log(task, str(text)[:4096] + "\n")
    def active():
        return (manager.get_task(task) or {}).get("status") == "running"
    base = scope(cfg["team_id"], cfg["pipeline_id"])
    try:
        log("等待 NUC 文件构建执行器")
        with LOCK, tempfile.TemporaryDirectory() as tmp:
            if not active():
                return
            check(node() == cfg["ci"]["builder"], "NUC 身份变更")
            git_access(cfg)
            worker = Worker(task, cfg, log, tmp)
            log("检出 " + worker.meta["commit"])
            store = FileArtifacts(base / "artifacts")
            artifact = worker.workflow(store)
            if cfg["project_type"] == APK:
                if prod.production(cfg):
                    from backend.android_prod_release import release
                else:
                    from backend.android_qa_release import release
                release(worker, store, artifact, active,
                        lambda: prepare(dict(cfg, source_commit=None), preview=True), command)
            if active():
                manager.update_task_status(task, "completed")
    except Exception as exc:
        log(f"构建失败 {exc}")
        if active():
            manager.update_task_status(task, "failed", error=str(exc)[:512])
    finally:
        snapshot_path(base, cfg["ci"]).unlink(missing_ok=True)
