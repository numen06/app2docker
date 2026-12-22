"""One cache policy for disposable file jobs and node-local BuildKit builds."""
import contextlib
import hashlib
import json
import logging
import os
from pathlib import Path
import platform
import re
import sqlite3
import subprocess
import tarfile
import time
import uuid

log = logging.getLogger(__name__)
DATABASE = Path("data/dependency-cache.sqlite3")
LABEL = "app2docker.dependency-cache"
DAY = 86400
# Mount only dependency subdirectories. Never persist tool configuration, auth or init scripts.
TOOLS = {
    "gradle": (["/root/.gradle/caches/modules-2", "/root/.gradle/wrapper/dists"],
               {"GRADLE_USER_HOME": "/root/.gradle"}),
    # Pub atomically renames _temp into hosted. These must share one filesystem.
    "dart-pub": (["/opt/a2d-cache/pub"], {"PUB_CACHE": "/opt/a2d-cache/pub"}),
    "maven": (["/root/.m2/repository"], {}),
    "npm": (["/root/.npm/_cacache"], {"npm_config_cache": "/root/.npm"}),
    "pnpm": (["/opt/a2d-cache/pnpm"], {"npm_config_store_dir": "/opt/a2d-cache/pnpm"}),
    "yarn": (["/opt/a2d-cache/yarn"], {"YARN_CACHE_FOLDER": "/opt/a2d-cache/yarn"}),
    "go": (["/opt/a2d-cache/go-mod", "/opt/a2d-cache/go-build"],
           {"GOMODCACHE": "/opt/a2d-cache/go-mod", "GOCACHE": "/opt/a2d-cache/go-build"}),
    "cargo": (["/root/.cargo/registry", "/root/.cargo/git"], {"CARGO_HOME": "/root/.cargo"}),
    "pip": (["/root/.cache/pip"], {"PIP_CACHE_DIR": "/root/.cache/pip"}),
    "uv": (["/root/.cache/uv"], {"UV_CACHE_DIR": "/root/.cache/uv"}),
    "esp-idf": (["/opt/a2d-cache/idf"], {"IDF_COMPONENT_CACHE_PATH": "/opt/a2d-cache/idf"}),
    "platformio": (["/opt/a2d-cache/pio"], {"PLATFORMIO_PACKAGES_DIR": "/opt/a2d-cache/pio"}),
}
TYPES = {"feige-android": ["gradle", "dart-pub"], "android": ["gradle"], "flutter": ["gradle", "dart-pub"],
         "feige-gateway": ["go", "npm"], "jar": ["maven"], "java": ["maven"], "go": ["go"],
         "nodejs": ["npm"], "vue": ["npm"], "python": ["pip"], "rust": ["cargo"], "esp32": ["esp-idf"]}
MANIFESTS = {"go.mod": "go", "pom.xml": "maven", "build.gradle": "gradle", "build.gradle.kts": "gradle",
             "pubspec.yaml": "dart-pub", "Cargo.toml": "cargo", "package-lock.json": "npm",
             "pnpm-lock.yaml": "pnpm", "yarn.lock": "yarn", "requirements.txt": "pip", "uv.lock": "uv",
             "platformio.ini": "platformio", "idf_component.yml": "esp-idf"}


def validate(value):
    if not isinstance(value, dict) or set(value) - {"mode", "presets", "paths"}:
        raise ValueError("build.cache 仅支持 mode、presets、paths")
    mode = value.get("mode", "auto")
    presets, paths = value.get("presets", []), value.get("paths", [])
    if mode not in ("off", "auto", "custom"):
        raise ValueError("缓存模式应为 auto、custom 或 off")
    if not isinstance(presets, list) or len(presets) > len(TOOLS) or not all(isinstance(x, str) and x in TOOLS for x in presets):
        raise ValueError("未知缓存预设")
    if not isinstance(paths, list) or len(paths) > 4 or not all(
        isinstance(x, str) and re.fullmatch(r"\.cache/[a-zA-Z0-9][a-zA-Z0-9_-]{0,47}", x) for x in paths
    ):
        raise ValueError("最多四个缓存目录，格式为 .cache/目录名")
    if len(set(paths)) != len(paths) or len(set(presets)) != len(presets):
        raise ValueError("缓存预设或目录重复")
    if (mode == "custom") != bool(paths or presets):
        raise ValueError("只有自定义缓存可指定预设或目录，且至少选一项")
    return value


def policy(project, config=None, skip=False):
    if config is not None:
        validate(config)
    if skip or os.getenv("A2D_CACHE_DISABLED") == "1":
        return {"mode": "off"}
    if config is not None:
        return config
    enabled = set(os.getenv("A2D_CACHE_TYPES", "").replace(" ", "").split(","))
    return {"mode": "auto" if enabled.intersection({"*", project}) else "off"}


def tools(project, config, files):
    if config.get("mode") == "off":
        return []
    if config.get("mode") == "custom":
        return sorted(config.get("presets", []))
    names = {name.rsplit("/", 1)[-1] for name in files}
    detected = {MANIFESTS[name] for name in names if name in MANIFESTS}
    if "package.json" in names and not detected.intersection({"pnpm", "yarn"}):
        detected.add("npm")
    if "pyproject.toml" in names and "uv" not in detected:
        detected.add("pip")
    defaults = set(TYPES.get(project, []))
    for alt, default in [({"pnpm", "yarn"}, "npm"), ({"uv"}, "pip"), ({"gradle"}, "maven")]:
        if detected & alt:
            defaults.discard(default)
    return sorted(defaults | detected)


def digest(parts):
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()


def identity(cfg, node, engine, job, image, selected, paths):
    team, pipe = cfg.get("team_id"), cfg.get("pipeline_id")
    ref = cfg.get("git_ref_name") or cfg.get("branch")
    owner = pipe or cfg.get("created_by")
    if not (team and owner and ref and cfg.get("git_url")) or cfg.get("source_mode", "git") != "git":
        return None
    # Never place a repository URL, user-supplied path, environment variable or credential in a label.
    key = digest([1, team, pipe, owner, cfg["git_url"], cfg.get("source_id"), cfg.get("sub_path"),
                  cfg.get("git_ref_type", "branch"), ref, cfg.get("profile"), cfg.get("environment"),
                  cfg.get("project_type"), cfg.get("production", False), bool(cfg.get("should_push")),
                  node, cfg.get("worker_arch") or platform.machine(), engine, job, image, selected, paths])
    return dict(key=key, team=team, pipeline=pipe, ref=ref, node=node, engine=engine, tools=selected,
                paths=paths, project=cfg.get("project_type"), job=job)


@contextlib.contextmanager
def transaction():
    DATABASE.parent.mkdir(exist_ok=True, parents=True)
    with contextlib.closing(sqlite3.connect(DATABASE, timeout=5)) as db:
        db.execute("CREATE TABLE IF NOT EXISTS caches(key TEXT PRIMARY KEY, record TEXT NOT NULL)")
        db.execute("BEGIN IMMEDIATE")
        yield db
        db.commit()


def save(db, row):
    db.execute("INSERT OR REPLACE INTO caches VALUES (?,?)", (row["key"], json.dumps(row)))


def records(team=None):
    with transaction() as db:
        rows = [json.loads(x[0]) for x in db.execute("SELECT record FROM caches")]
    return sorted((r for r in rows if team is None or r["team"] == team), key=lambda r: r["used"])


def acquire(scope):
    now = time.time()
    with transaction() as db:
        found = db.execute("SELECT record FROM caches WHERE key=?", (scope["key"],)).fetchone()
        row = json.loads(found[0]) if found else dict(scope, token=uuid.uuid4().hex, runs=0, size=None)
        if row.get("busy", 0) > now:
            return None
        if row.get("busy") or row.get("failed"):
            # Never reuse data from an interrupted writer.
            if row["engine"] == "volume":
                return None
            row.update(token=uuid.uuid4().hex, runs=0)
        row.update(busy=now + 8 * 3600, used=now, failed=False)
        save(db, row)
        return row


def release(row, failed):
    row.update(busy=0, failed=failed, used=time.time(), runs=row["runs"] + int(not failed))
    with transaction() as db:
        save(db, row)


def docker(*args):
    return subprocess.run(["docker", *args], check=True, capture_output=True, text=True, timeout=30).stdout.strip()


def targets(row):
    return [path for tool in row["tools"] for path in TOOLS[tool][0]] + ["/work/" + p for p in row["paths"]]


def volumes(row):
    for index, path in enumerate(targets(row)):
        yield "a2d-deps-" + row["token"] + "-" + str(index), path


def owned(name, token):
    if not re.fullmatch("a2d-deps-[0-9a-f]{32}-[0-9]+", name):
        raise ValueError("缓存卷名称无效")
    if docker("volume", "ls", "-q", "--filter", "name=^" + name + "$") != name:
        return False
    meta = json.loads(docker("volume", "inspect", name))[0]
    if (meta.get("Labels") or {}).get(LABEL) != token or meta.get("Driver") != "local" or meta.get("Options"):
        raise ValueError("缓存卷归属不符")
    return True


def clear(key, team=None, before=None):
    with transaction() as db:
        found = db.execute("SELECT record FROM caches WHERE key=?", (key,)).fetchone()
        if not found:
            return False
        row = json.loads(found[0])
        if (team is not None and row["team"] != team) or row["busy"] > time.time():
            return False
        if before is not None and row["used"] > before:
            return False
        row["busy"] = time.time() + 600
        save(db, row)
    try:
        if row["engine"] == "volume":
            for name, _ in volumes(row):
                if owned(name, row["token"]):
                    docker("volume", "rm", name)  # Docker also refuses attached volumes.
        # BuildKit owns its records. Drop the namespace and let the builder's GC reclaim space.
        with transaction() as db:
            db.execute("DELETE FROM caches WHERE key=?", (key,))
        return True
    except Exception:
        release(row, True)
        raise


def cleanup(team=None, pressure=False):
    rows = records(team)
    total = sum(r["size"] or 0 for r in rows)
    budget = int(os.getenv("A2D_CACHE_GB", "50")) * 1024**3
    cutoff = time.time() - int(os.getenv("A2D_CACHE_DAYS", "30")) * DAY
    count = 0
    for row in rows:
        now = time.time()
        stale = row["failed"] or (0 < row["busy"] <= now) or row["used"] <= cutoff
        over = team is None and row["size"] and (total > budget or pressure)
        if stale or over:
            try:
                if clear(row["key"], team, row["used"]):
                    count += 1
                    total -= row["size"] or 0
                    if pressure:
                        from backend.build_cache_cleaner import get_disk_usage_percent
                        pressure = (get_disk_usage_percent() or 0) > 70
            except Exception:
                log.warning("缓存清理失败，将在下次维护时重试")
    return count


def evidence(task, job, data):
    from backend.pipeline_flow import observe
    observe(task, "cache:" + digest(job)[:20], dict(data, job=job))


def source_files(source, paths):
    names = set()
    with tarfile.open(source, "r:*") as src:
        for entry in src:
            path = entry.name.removeprefix("./").rstrip("/")
            if paths and ((path == ".cache" and not entry.isdir()) or any(
                    path == p or path.startswith(p + "/") for p in paths)):
                raise ValueError("缓存目录与源码或链接冲突")
            if entry.isfile():
                names.add(path)
    return names


@contextlib.contextmanager
def file_cache(worker, image):
    cfg, snap = worker.cfg, worker.snapshot
    job = getattr(worker, "cache_job", "build")
    config = policy(cfg["project_type"], snap.get("cache"), cfg.get("cache_off"))
    data = dict(engine="volume", node="local", status="off", tools=[])
    flags, row = [], None
    if config.get("mode") != "off" and job in snap.get("private_jobs", []):
        data["status"] = "private"
    elif config.get("mode") != "off":
        paths = config.get("paths", [])
        files = source_files(worker.source, paths)
        selected = tools(cfg["project_type"], config, files)
        data.update(tools=selected, paths=paths, status="unavailable")
        scope = identity(cfg, "local", "volume", job, image, selected, paths)
        if scope and (selected or paths):
            try:
                row = acquire(scope)
                if row:
                    warm = bool(row["runs"])
                    for name, path in volumes(row):
                        if not owned(name, row["token"]):
                            warm = False
                            docker("volume", "create", "--label", LABEL + "=" + row["token"], name)
                            if not owned(name, row["token"]):
                                raise ValueError("无法验证缓存卷")
                        flags += ["--mount", f"type=volume,source={name},target={path},volume-nocopy"]
                    for tool in selected:
                        for key, value in TOOLS[tool][1].items():
                            flags += ["-e", key + "=" + value]
                    data["status"] = "reused" if warm else "cold"
                else:
                    data["status"] = "busy"
            except (OSError, sqlite3.Error, subprocess.SubprocessError, ValueError):
                flags = []
                data["status"] = "unavailable"
    worker.cache_data = data
    failed = True
    worker.cache_failed = False
    worker.log("依赖缓存 " + data["status"] + " " + ", ".join(data["tools"]))
    evidence(worker.task, job, data)
    try:
        yield flags
        failed = worker.cache_failed or data["status"] == "unavailable"
    finally:
        if row:
            try:
                row["size"] = data.get("size", row.get("size"))
                release(row, failed)
                if failed:
                    data["status"] = "discarded"
                    evidence(worker.task, job, data)
                    clear(row["key"], row["team"])
            except Exception:
                log.warning("缓存回收失败，等待下次维护")


def measure(worker):
    # Query sizes before the ephemeral worker disappears. Never read cache contents.
    data = worker.cache_data
    if data["status"] not in ("cold", "reused"):
        return
    try:
        lines = docker("exec", worker.name, "du", "-sk", *targets(data)).splitlines()
        data["size"] = sum(int(line.split()[0]) * 1024 for line in lines)
        evidence(worker.task, worker.cache_job, data)
    except (OSError, subprocess.SubprocessError, IndexError, ValueError):
        log.debug("无法统计构建缓存大小")


def image_config(db, task):
    from backend.models import PipelineFlowEvent
    cfg = dict(task.task_config or {}, team_id=task.team_id, pipeline_id=task.pipeline_id,
               created_by=task.created_by)
    if task.pipeline_id:
        plan = db.get(PipelineFlowEvent, (task.task_id, "plan"))
        flow = plan.evidence.get("flow", {}) if plan else {}
        if flow.get("source") == "repository":
            repo = db.get(PipelineFlowEvent, (task.task_id, "repository"))
            flow = repo.evidence["flow"] if repo else {}
        cfg["cache"] = flow.get("cache")
        if plan:
            cfg["profile"] = plan.evidence.get("profile") or cfg.get("profile")
    elif "cache" not in cfg:
        repo = db.get(PipelineFlowEvent, (task.task_id, "manual-cache"))
        if repo:
            cfg["cache"] = repo.evidence["cache"]
    resolved = db.get(PipelineFlowEvent, (task.task_id, "cache-context"))
    if resolved:
        cfg.update(resolved.evidence)
    cfg["cache"] = policy(cfg.get("project_type"), cfg.get("cache"), cfg.get("cache_off"))
    return cfg


# Only the platform's own templates include these instructions. Repository files are read-only.
MOUNTS = {"npm": ["/root/.npm/_cacache"], "go": ["/go/pkg/mod", "/root/.cache/go-build"],
          "maven": ["/root/.m2/repository"], "pip": ["/root/.cache/pip"]}


def render_mounts(template, dockerfile, task_id):
    from backend.database import get_db_session
    from backend.models import Task
    if not Path(template).resolve().is_relative_to(Path("templates").resolve()):
        return
    path = Path(dockerfile)
    text = path.read_text()
    if "type=cache" not in text:
        return
    with get_db_session() as db:
        task = db.get(Task, task_id)
        cfg = image_config(db, task)
    config = cfg["cache"]
    allowed = set()
    if identity(cfg, "local", "buildkit", "", "", [], []):
        for tool, dirs in MOUNTS.items():
            if config.get("mode", "auto") == "auto" or tool in config.get("presets", []):
                allowed.update(dirs)
    text = re.sub(r"--mount=type=cache,target=([^, ]+),sharing=locked ",
                  lambda m: m[0] if m[1] in allowed else "", text)
    if "/root/.cache/pip" not in allowed:
        text = text.replace("pip install -r", "pip install --no-cache-dir -r")
    path.write_text(text)


def image_scope(cfg, options, node):
    root = Path(options["path"]).resolve()
    file = (root / (options.get("dockerfile") or "Dockerfile")).resolve()
    if not file.is_relative_to(root) or not file.is_file():
        raise ValueError("构建上下文缺少 Dockerfile")
    text = file.read_text(errors="replace")
    config = policy(cfg.get("project_type"), cfg.get("cache"), cfg.get("cache_off"))
    job = str(options.get("target") or "image")
    platforms = options.get("platforms") or []
    images = re.findall(r"(?im)^\s*FROM\s+(.+)$", text)
    # A build arg can select a different base image or compiler, even on a single branch.
    image_args = {k: str(v) for k, v in (options.get("buildargs") or {}).items()
                  if any("$" + k in line or "${" + k + "}" in line for line in images)}
    selected = tools(cfg.get("project_type"), config, [p.name for p in root.iterdir()])
    paths = config.get("paths", [])
    scope = identity(cfg, node, "buildkit", job, [images, image_args, platforms, str(file.relative_to(root)), cfg.get("template")],
                     selected, paths)
    has_mount = re.search(r"--mount=[^\s]*\btype=cache\b", text)
    return scope, dict(job=job, engine="buildkit", node=node, tools=selected, paths=paths, layers=0,
                       status="off" if config.get("mode") == "off" else
                       "layers" if not has_mount else "unavailable" if not scope else "pending")


@contextlib.contextmanager
def image_cache(task_id, cfg, opts, node, supported):
    args = dict(opts.pop("build_args", None) or opts.get("buildargs") or {})
    args.pop("BUILDKIT_CACHE_MOUNT_NS", None)
    row = None
    scope, data = image_scope(cfg, opts, node)
    if data["status"] == "pending":
        if supported:
            try:
                row = acquire(scope)
                data["status"] = "namespace" if row else "busy"
            except (OSError, sqlite3.Error):
                data["status"] = "unavailable"
        else:
            data["status"] = "legacy"
    # Ephemeral namespace even when disabled: a custom Dockerfile may declare cache mounts.
    args["BUILDKIT_CACHE_MOUNT_NS"] = "a2d-" + (row["token"] if row else uuid.uuid4().hex)
    opts["buildargs"] = args
    if cfg.get("cache_off"):
        opts["no_cache"] = True
    failed = True
    try:
        evidence(task_id, data["job"], data)
        yield data
        failed = data.get("error", False)
    finally:
        if row:
            try:
                row["layers"] = data["layers"]
                if failed:
                    data["status"] = "discarded"
                release(row, failed)
            except (OSError, sqlite3.Error):
                log.warning("无法更新构建缓存统计")
        evidence(task_id, data["job"], data)


def record_context(task_id, profile, project, sub_path, yaml_config, pipeline_id):
    from backend.pipeline_flow import observe
    observe(task_id, "cache-context", {"profile": profile, "project_type": project, "sub_path": sub_path})
    build = yaml_config.get("build") or {}
    if not pipeline_id and isinstance(build, dict) and "cache" in build:
        observe(task_id, "manual-cache", {"cache": validate(build["cache"])})


def daily_cleanup(percent):
    now = time.time()
    if now - getattr(daily_cleanup, "last", 0) >= (3600 if percent >= 80 else DAY):
        cleanup(pressure=percent >= 80)
        daily_cleanup.last = now
