"""Docker summary reads. Never inspect individual containers, stats or images here."""
import asyncio
import re
import time
from contextlib import closing
from datetime import datetime, timezone

from fastapi import HTTPException
from fastapi.responses import JSONResponse


_inflight = {}
_snapshots = {}
# One immutable full-list snapshot shared between polls. Never mix a partial
# repository result with this view, or use stale data to authorize a write.
_last_full = None
FULL_TTL = 1800
TIMEOUT = 12
POLL_TIMEOUT = 2


async def read(key, fetch, *, poll=False, force=False):
    """Share a slow daemon call even when a client has already timed out."""
    cached = _snapshots.get(key)
    if poll and not force and cached and time.monotonic() < cached[0]:
        if cached[1] is None:
            raise HTTPException(503, "Docker 读取失败，请稍后刷新重试")
        return cached[1]
    if key not in _inflight:
        _snapshots.pop(key, None)
        task = asyncio.create_task(asyncio.to_thread(fetch))
        _inflight[key] = task, time.monotonic()

        def done(finished):
            global _last_full
            _inflight.pop(key, None)
            if not finished.cancelled():
                error = finished.exception()
                if key == ("images", False) and not error:
                    _last_full = (time.monotonic(), datetime.now(timezone.utc).isoformat(), finished.result())
                if isinstance(key, tuple) and key[0] in ("images", "containers"):
                    _snapshots[key] = ((time.monotonic() + 5, None) if error else
                        (time.monotonic() + (300 if key[0] == "images" else 60), finished.result()))

        task.add_done_callback(done)
    task, started = _inflight[key]
    if poll:
        ready, _ = await asyncio.wait({task}, timeout=POLL_TIMEOUT)
        if not ready:
            return JSONResponse({"pending": True, "elapsed": int(time.monotonic()-started)},
                                status_code=202, headers={"Retry-After": "2", "Cache-Control": "no-store"})
    try:
        return await asyncio.wait_for(asyncio.shield(task), TIMEOUT)
    except asyncio.TimeoutError as exc:
        raise HTTPException(504, "Docker 查询超时，请稍后重试或缩小筛选范围") from exc
    except Exception as exc:
        raise HTTPException(503, "Docker 服务暂不可用，请检查连接后重试") from exc


def summaries(kind, running=False, reference=None):
    from backend.handlers import DOCKER_AVAILABLE, docker_builder

    if not DOCKER_AVAILABLE or not getattr(docker_builder, "client", None):
        raise RuntimeError("Docker disconnected")
    from backend.docker_builder import LocalDockerBuilder
    if isinstance(docker_builder, LocalDockerBuilder):
        # A dedicated read session keeps the longer timeout local to inventory.
        import docker
        with closing(docker.from_env(timeout=1200 if kind == "images" and not reference else 480)) as client:
            return collect(client.api, kind, running, reference)
    return collect(docker_builder.client.api, kind, running, reference)


def collect(api, kind, running, reference=None):
    if kind == "containers":
        return [container(row) for row in api.containers(all=not running)]
    source = api.images(filters={"reference": reference}) if reference else api.images()
    return [item for row in source for item in images(row)]


def created(row):
    return datetime.fromtimestamp(row["Created"], timezone.utc).isoformat()


def container(row):
    ports = []
    for port in row.get("Ports") or []:
        public = port.get("PublicPort")
        prefix = f"{public}->" if public else ""
        ports.append(f"{prefix}{port['PrivatePort']}/{port['Type']}")
    state = row.get("State", "unknown")
    return dict(id=row["Id"], name=(row.get("Names") or [row["Id"][:12]])[0].lstrip("/"),
                image=row["Image"], image_id=row.get("ImageID"), status=state, state=state, created=created(row),
                ports=", ".join(ports[:3]) + (f" (+{len(ports)-3})" if len(ports) > 3 else ""))


def images(row):
    for name in row.get("RepoTags") or ["<none>:<none>"]:
        repo, _, tag = name.rpartition(":") if ":" in name.rsplit("/", 1)[-1] else (name, "", "latest")
        yield dict(id=row["Id"], repository=repo, tag=tag, size=row.get("Size", 0), created=created(row))


def running_images(containers):
    # A container records its original reference, even if the tag has moved.
    # Never offer deletion or infer image size/creation date from that reference.
    seen = set()
    for row in containers:
        name, ident = row["image"], row.get("image_id")
        if (ident, name) in seen:
            continue
        seen.add((ident, name))
        if name.startswith("sha256:") or name == ident:
            repo, tag = "<none>", "<none>"
        elif "@" in name:
            repo, tag = name.split("@", 1)
        elif ":" in name.rsplit("/", 1)[-1]:
            repo, _, tag = name.rpartition(":")
        else:
            repo, tag = name, "latest"
        yield dict(id=ident, repository=repo, tag=tag, size=None, created=None)


async def listing(kind, page, size, search, selection, poll=False, force=False, scope="all"):
    meta = {}
    running = kind == "containers" and selection == "running"
    if force and kind == "containers":
        _snapshots.pop((kind, not running), None)
    if kind == "images" and scope == "running":
        rows = await read(("containers", True), lambda: summaries("containers", True),
                          poll=poll, force=force)
        if not isinstance(rows, JSONResponse):
            rows = list(running_images(rows))
    elif kind == "images" and scope == "repository":
        repo = (search or "").strip()
        if not re.fullmatch(r"[a-z0-9][a-z0-9._:/-]{0,254}", repo) or ":" in repo.rsplit("/", 1)[-1]:
            raise HTTPException(422, "请输入完整仓库名，不含标签或通配符")
        key = ("images", "repository", repo)
        # Bound per-query state and concurrent requests to the Docker daemon.
        if key not in _inflight and sum(len(k) == 3 for k in _inflight if isinstance(k, tuple)) >= 3:
            raise HTTPException(429, "镜像查询繁忙，请稍后重试")
        if key not in _snapshots and len(_snapshots) >= 40:
            oldest = next((k for k in _snapshots if len(k) == 3), None)
            if oldest:
                _snapshots.pop(oldest)
        rows = await read(key, lambda: summaries("images", False, repo + ":*"), poll=poll, force=force)
        if not isinstance(rows, JSONResponse):
            rows = [row for row in rows if row["repository"] == repo]
    elif kind == "images" and poll:
        key = ("images", False)
        try:
            rows = await read(key, lambda: summaries("images", False), poll=True, force=force)
        except HTTPException:
            if not _last_full or time.monotonic() - _last_full[0] >= FULL_TTL:
                raise
            rows = _last_full[2]
            meta.update(stale=True, refresh_failed=True)
        if _last_full:
            if isinstance(rows, JSONResponse) and time.monotonic() - _last_full[0] < FULL_TTL:
                rows = _last_full[2]
                started = _inflight.get(key, (None, time.monotonic()))[1]
                meta.update(stale=True, pending=True, elapsed=int(time.monotonic()-started))
            if rows is _last_full[2]:
                meta["snapshot_at"] = _last_full[1]
    else:
        rows = await read((kind, running), lambda: summaries(kind, running), poll=poll, force=force)
    if isinstance(rows, JSONResponse):
        return rows
    names = ("name", "image") if kind == "containers" else ("repository", "tag")
    query = (search or "").strip().lower()
    field = "state" if kind == "containers" else "tag"
    if kind == "images" and selection == "none":
        selection = "<none>"
    matches = [row for row in rows if (not selection or row[field] == selection)
               and (not query or any(query in row[key].lower() for key in names))]
    matches.sort(key=lambda row: row["created"] or "", reverse=True)
    total = len(matches)
    result = {kind: matches[(page-1)*size:page*size], "total": total, "page": page,
            "page_size": size, "total_pages": (total + size - 1) // size, **meta}
    if meta.get("pending"):
        return JSONResponse(result, status_code=202, headers={"Retry-After": "2", "Cache-Control": "no-store"})
    return result
