"""Docker summary reads. Never inspect individual containers, stats or images here."""
import asyncio
import time
from contextlib import closing
from datetime import datetime, timezone

from fastapi import HTTPException
from fastapi.responses import JSONResponse


_inflight = {}
_snapshots = {}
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
            _inflight.pop(key, None)
            if not finished.cancelled():
                error = finished.exception()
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


def summaries(kind, running=False):
    from backend.handlers import DOCKER_AVAILABLE, docker_builder

    if not DOCKER_AVAILABLE or not getattr(docker_builder, "client", None):
        raise RuntimeError("Docker disconnected")
    from backend.docker_builder import LocalDockerBuilder
    if isinstance(docker_builder, LocalDockerBuilder):
        # A dedicated read session keeps the longer timeout local to inventory.
        import docker
        with closing(docker.from_env(timeout=480)) as client:
            return collect(client.api, kind, running)
    return collect(docker_builder.client.api, kind, running)


def collect(api, kind, running):
    if kind == "containers":
        return [container(row) for row in api.containers(all=not running)]
    return [item for row in api.images() for item in images(row)]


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
                image=row["Image"], status=state, state=state, created=created(row),
                ports=", ".join(ports[:3]) + (f" (+{len(ports)-3})" if len(ports) > 3 else ""))


def images(row):
    for name in row.get("RepoTags") or ["<none>:<none>"]:
        repo, _, tag = name.rpartition(":") if ":" in name.rsplit("/", 1)[-1] else (name, "", "latest")
        yield dict(id=row["Id"], repository=repo, tag=tag, size=row.get("Size", 0), created=created(row))


async def listing(kind, page, size, search, selection, poll=False, force=False):
    running = kind == "containers" and selection == "running"
    if force and kind == "containers":
        _snapshots.pop((kind, not running), None)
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
    matches.sort(key=lambda row: row["created"], reverse=True)
    total = len(matches)
    return {kind: matches[(page-1)*size:page*size], "total": total, "page": page,
            "page_size": size, "total_pages": (total + size - 1) // size}
