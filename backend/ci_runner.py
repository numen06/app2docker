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

from backend import ci_matrix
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
        for revision in (sha, "FETCH_HEAD"):
            policy = None
            if git("ls-tree", revision, "--", ".app2docker.yaml"):
                policy = parse_config(read(revision, ".app2docker.yaml")).get("release")
            check(not recorded_policy(DB_FILE, url, policy), "受保护发布仓库须通过原发布策略构建")
        mapping = images()
        project = cfg["project_type"]
        snapshot = dict(builder=builder, commit=sha, ref=ref, project=project)
        if cfg.get("flow_source") == "repository":
            from backend.pipeline_flow import repository_flow
            check(git("ls-tree", sha, "--", ".app2docker.yaml"), "缺少 .app2docker.yaml")
            snapshot["repository_flow"] = repository_flow(parse_config(read(sha, ".app2docker.yaml")))
        if project == ACTIONS:
            path = cfg["workflow_path"]
            if event == "workflow_dispatch":
                check(git("ls-tree", "FETCH_HEAD", "--", path), f"{path} 不在默认分支")
                compile_workflow(read("FETCH_HEAD", path), path, mapping, event, ref)
            check(git("ls-tree", sha, "--", path), f"文件不存在 {path}")
            plan = compile_workflow(read(sha, path), path, mapping, event, ref)
            from backend.pipeline_credentials import validate_plan
            validate_plan(cfg, plan)
            snapshot.update(plan=plan, config_sha256=plan["sha256"])
        else:
            check(project in mapping, "缺少 NUC 构建镜像")
            if cfg.get("build"):
                build = cfg["build"]
                snapshot.update(image=mapping[project], config_sha256=ci_matrix.fingerprint(build),
                                build=build)
                snapshot["outputs" if "outputs" in build else "matrix"] = ci_matrix.targets(build)
            else:
                script = native_script(project, cfg)
                snapshot.update(image=mapping[project], config_sha256=hashlib.sha256(script.encode()).hexdigest())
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
    snap = prepare(cfg)
    try:
        if previous:
            check(all(snap.get(k) == previous.get(k) for k in
                      ("builder", "commit", "config_sha256", "source_sha256", "plan", "image", "ref", "repository_flow")),
                  "原任务的源码、配置或执行环境已变化，无法重试")
            snap.update(run_id=previous["run_id"], attempt=previous["attempt"] + 1, parent_task_id=retry_of)
            cfg["trigger_source"] = "retry"
        else:
            snap.update(run_id=str(uuid.uuid4()), attempt=1)
        snap.update(initial_trigger=trigger, actor=actor or trigger)
        if trigger == "webhook" and (previous or request).get("delivery"):
            snap["delivery"] = (previous or request)["delivery"]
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
        script = self.cfg["project_type"] == ACTIONS
        flags = ["--network=none", "--cap-drop=ALL", "--tmpfs",
                 "/run/a2d:rw,nosuid,noexec,nodev,size=16m,mode=1777"] if script else []
        if self.cfg["project_type"] == APK:
            flags += ["--tmpfs", "/run/qa:rw,noexec,nosuid,size=1m"]
        command(["docker", "run", "-d", "--rm", "--pull=never", "--name", self.name,
                 "--label", "app2docker.file-ci=" + self.task, "--init", "--pids-limit=1200",
                 "--memory=10g", "--cpus=4", "--security-opt=no-new-privileges", "-w", "/work",
                 *flags, "--entrypoint", "sleep", image,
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

    def upload(self, name, path):
        check(name not in self.transfers, "制品重名")
        path = safe_path(path)
        dest = self.directory / (name + ".tar")
        # Normalize paths and accept only regular files. Never extract a worker tar on the host.
        with tempfile.TemporaryFile() as raw:
            write_tar(self.exec + ["tar", "-cf", "-", "--", path], raw)
            total = count = 0
            seen = set()
            with tarfile.open(fileobj=raw) as src, tarfile.open(dest, "w") as out:
                for member in src:
                    if member.isdir():
                        continue
                    check(member.isreg() and not member.issparse(), "制品包含链接或特殊文件")
                    rel = safe_path(member.name)
                    check(rel == path or rel.startswith(path + "/"), "制品路径越界")
                    rel = rel[len(path)+1:] if rel != path else Path(path).name
                    total += member.size
                    count += 1
                    check(rel not in seen and count <= 4096 and total <= MAX_BYTES, "制品重复或超限")
                    seen.add(rel)
                    info = tarfile.TarInfo(rel)
                    info.size, info.mode = member.size, member.mode & 0o755
                    out.addfile(info, src.extractfile(member))
            check(count, "制品为空")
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
        plan = self.snapshot["plan"]
        results = execute(plan, self.meta["commit"], self, self.log, self.trace)
        check("failure" not in results.values(), "工作流有任务失败")
        if self.transfers:
            with self.trace.span("制品归档"):
                for name, (dest, sha) in self.transfers.items():
                    with self.trace.span("制品归档", name):
                        self.archive_transfer(store, name, dest, sha)
        return results

    def archive_transfer(self, store, name, dest, sha):
        with tempfile.TemporaryFile() as stream:
            with tarfile.open(fileobj=stream, mode="w") as out:
                out.add(dest, arcname=dest.name)
            stream.seek(0)
            spec = dict(self.meta, workflow_path=self.cfg["workflow_path"], version=self.meta["commit"][:12],
                        artifact_name=name, sha256=sha, toolchain={k: v["image"] for k, v in self.snapshot["plan"]["jobs"].items()})
            self.log("归档 " + store.archive(spec, stream)["id"])

    def native(self, store):
        project = self.meta["project"]
        script = native_script(project, self.cfg)
        check(hashlib.sha256(script.encode()).hexdigest() == self.meta["config_sha256"], "构建脚本已变更，请重新运行")
        image = self.snapshot["image"]
        with self.trace.span(project), self.job(image):
            with self.trace.span(project, "检出源码"):
                self.checkout()
            with self.trace.span(project, "准备版本与工具链"):
                spec = dict(self.meta, toolchain={"image": image})
                if project == APK:
                    formal = prod.production(self.cfg)
                    channel = "prod" if formal else "test"
                    code = allocate_code(formal)
                    self.log(f"Android {channel} · 临时签名 · versionCode {code}")
                    cert = command(self.exec + ["sh", "-ec", REHEARSAL_KEY]).decode().strip()
                    version = command(self.exec + ["awk", '/^version:/ {split($2,v,"+");print v[1]}', "pubspec.yaml"]).decode().strip()
                    spec.update(version_code=code, certificate_sha256=cert)
                    spec["toolchain"].update(signing="isolated-validation", flutter="3.44.4")
                    folder = "build/releases/" + channel
                    steps = ["bash", "-ec", script, "qa", str(code - 2000)]
                else:
                    self.log("Gateway · linux-arm · snapshot")
                    version = command(self.exec + ["cat", "VERSION"]).decode().strip()
                    spec["toolchain"].update(go=command(self.exec + ["go", "version"]).decode().strip(),
                                             node=command(self.exec + ["node", "-v"]).decode().strip())
                    folder = f"dist/build/{version}-snapshot"
                    steps = ["sh", "-ec", script]
                names = expected_files(project, version)
            with self.trace.span(project, "测试与打包"):
                self.shell(steps)
            with self.trace.span(project, "校验与归档"):
                if project == APK:
                    command(self.exec + ["sh", "-ec", """
                        cp "build/symbols/$2/app.android-arm64.symbols" "build/releases/$2/"
                        cd "build/releases/$2"
                        "$ANDROID_HOME/build-tools/36.0.0/aapt" dump badging "$1" >apk-metadata.txt
                        "$ANDROID_HOME/build-tools/36.0.0/apksigner" verify --print-certs "$1" >signing-certificate.txt
                    """, "metadata", names[0], channel])
                spec.update(version=version, sha256=command(self.exec + [
                    "sha256sum", folder + "/" + names[0]]).decode().split()[0])
                with tempfile.TemporaryFile() as stream:
                    write_tar(self.exec + ["tar", "-C", folder, "-cf", "-", *names], stream)
                    artifact = store.archive(spec, stream)
                    self.log("归档 " + artifact["id"])
                    return artifact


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
            if cfg["project_type"] == ACTIONS:
                worker.workflow(store)
            elif worker.snapshot.get("build"):
                ci_matrix.execute(worker, store, command, write_tar)
            else:
                artifact = worker.native(store)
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
