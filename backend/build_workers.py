"""Single-slot Rust workers for team-scoped Docker image builds."""
import asyncio
import io
import json
import logging
import queue
import re
import tarfile
import tempfile
import threading
import time
import uuid
from pathlib import Path

from fastapi import WebSocket, WebSocketDisconnect

from backend.agent_host_manager import AgentHostManager
from backend.database import get_db_session
from backend.models import AgentHost, Task

logger = logging.getLogger(__name__)
_slots = {}
_lock = threading.Lock()
LIMIT = 8 * 1024 ** 3


def _context(path, file):
    from docker.utils import tar

    root = Path(path).resolve()
    if not (root / file).resolve().is_relative_to(root) or not (root / file).is_file():
        raise ValueError("Dockerfile 必须位于构建上下文中")
    ignore = root / (file + ".dockerignore")
    if not ignore.is_file():
        ignore = root / ".dockerignore"
    patterns = []
    if ignore.is_file():
        if not ignore.resolve().is_relative_to(root):
            raise ValueError("无效的 .dockerignore")
        patterns = [line.strip() for line in ignore.read_text().splitlines()
                    if line.strip() and not line.startswith("#")]
    patterns.extend([".git", "**/.git"])
    return tar(str(root), exclude=patterns, dockerfile=(file, None), gzip=True)


def _load_image(client, archive, tag):
    """Repackage only the referenced config/layers, never accept tags from a worker."""
    archive.seek(0)
    with tarfile.open(fileobj=archive, mode="r:") as src, tempfile.TemporaryFile() as clean:
        def member(name):
            item = src.getmember(name)
            if not item.isfile() or item.issparse() or item.size > LIMIT:
                raise ValueError("不支持的镜像条目")
            return src.extractfile(item)

        manifest, = json.load(io.BytesIO(member("manifest.json").read(1024 * 1024)))
        config, layers = manifest["Config"], manifest["Layers"]
        if not isinstance(layers, list) or len(layers) > 256:
            raise ValueError("无效的镜像层")
        temp_tag = "app2docker-import:" + uuid.uuid4().hex
        with tarfile.open(fileobj=clean, mode="w") as out:
            seen = set()
            total = 0
            for name in [config, *layers]:
                if not re.fullmatch(r"(?:blobs/sha256/)?[0-9a-f]{64}(?:\.json|/layer\.tar)?", name):
                    raise ValueError("无效的镜像层路径")
                if name in seen:
                    continue
                seen.add(name)
                info = tarfile.TarInfo(name)
                info.size = src.getmember(name).size
                total += info.size
                if total > LIMIT:
                    raise ValueError("回传镜像过大")
                out.addfile(info, member(name))
            data = json.dumps([{"Config": config, "Layers": layers, "RepoTags": [temp_tag]}]).encode()
            info = tarfile.TarInfo("manifest.json")
            info.size = len(data)
            out.addfile(info, io.BytesIO(data))
        clean.seek(0)
        # Do not accept an old local tag as evidence of a successful import.
        for event in client.api.load_image(clean):
            if isinstance(event, dict) and ("error" in event or "errorDetail" in event):
                raise RuntimeError("镜像导入失败")
        image = client.images.get(temp_tag)
        try:
            if not image.tag(tag):
                raise RuntimeError("设置镜像标签失败")
        finally:
            client.images.remove(temp_tag, noprune=True)


class Slot:
    def __init__(self, host):
        self.host = host
        self.loop = asyncio.get_running_loop()
        self.wake = asyncio.Event()
        self.job = None
        self.ready = False
        self.retiring = False


class Job:
    def __init__(self, options):
        self.options = options
        self.events = queue.Queue(maxsize=512)
        self.done = threading.Event()
        self.cancel = threading.Event()
        self.result = tempfile.TemporaryFile()
        self.error = "构建节点已断开，任务未重试"

    def close(self):
        self.cancel.set()
        self.result.close()


def worker_state(host_id):
    """Read current scheduler state instead of trusting a previous heartbeat."""
    with _lock:
        slot = _slots.get(host_id)
        if slot is None:
            return "offline"
        if slot.job is not None:
            return "busy"
        return "ready" if slot.ready else "waiting"


def _claim(task_id, job):
    with _lock:
        if not _slots:
            return
    with get_db_session() as db:
        task = db.get(Task, task_id)
        if not task or not task.team_id:
            return
        if task.status == "stopped":
            raise RuntimeError("任务已停止")
        team = task.team_id
        allowed = {r.host_id for r in db.query(AgentHost.host_id).filter_by(
            team_id=task.team_id, host_type="agent", purpose="build", status="online")}
    with _lock:
        for key, slot in _slots.items():
            if key in allowed and slot.host["team_id"] == team and slot.ready and not slot.job:
                slot.job = job
                slot.ready = False
                slot.loop.call_soon_threadsafe(slot.wake.set)
                return slot


def scheduled_build(builder, task_id, **options):
    """Keep existing Buildx handling for jobs needing push, credentials or multiple platforms."""
    with _lock:
        local = not _slots
    if (local or options.get("push") or options.get("auth_config")
            or len(options.get("platforms") or []) > 1 or not isinstance(options["tag"], str)):
        yield from builder.build_image(**options)
        return
    job = Job(options)
    try:
        slot = _claim(task_id, job)
        if not slot:
            yield from builder.build_image(**options)
            return
        yield {"stream": "分配到构建节点 " + slot.host["name"] + "\n"}
        deadline = time.monotonic() + 3700
        while not job.done.is_set() or not job.events.empty():
            try:
                yield {"stream": job.events.get(timeout=1)}
            except queue.Empty:
                if time.monotonic() >= deadline:
                    raise TimeoutError("远端构建超时")
                if not job.done.is_set():
                    yield {"stream": ""}
        if job.error:
            raise RuntimeError(job.error)
        with get_db_session() as db:
            task = db.get(Task, task_id)
            if not task or task.status == "stopped" or task.team_id != slot.host["team_id"]:
                raise RuntimeError("任务已停止或团队变更")
        _load_image(builder.client, job.result, options["tag"])
        yield {"stream": "Successfully built and tagged " + options["tag"] + "（构建节点回传）\n"}
    finally:
        job.close()


async def _exchange(ws, job):
    opts = job.options
    file = opts.get("dockerfile") or "Dockerfile"
    args = {key: str(v) for key, v in (opts.get("buildargs") or {}).items() if v is not None}
    with await asyncio.to_thread(_context, opts["path"], file) as context:
        await ws.send_json({"type": "build", "dockerfile": file, "target": opts.get("target"),
                            "platform": (opts.get("platforms") or [None])[0],
                            "args": args, "pull": bool(opts.get("pull"))})
        while data := await asyncio.to_thread(context.read, 256 * 1024):
            if job.cancel.is_set():
                raise RuntimeError("已取消")
            await ws.send_bytes(data)
        await ws.send_text("end")
    received = 0
    while True:
        packet = await ws.receive()
        if packet["type"] == "websocket.disconnect":
            raise WebSocketDisconnect()
        if packet.get("bytes") is not None:
            chunk = packet["bytes"]
            received += len(chunk)
            if received > LIMIT:
                raise ValueError("回传镜像过大")
            await asyncio.to_thread(job.result.write, chunk)
        else:
            msg = json.loads(packet["text"])
            if "log" in msg:
                if not job.events.full():
                    job.events.put_nowait(str(msg["log"])[:16384])
            elif "success" in msg:
                job.error = None if msg["success"] is True and received else "构建节点未生成镜像"
                return


async def _run(ws, slot, manager):
    job = slot.job
    key = slot.host["host_id"]
    transfer = asyncio.create_task(_exchange(ws, job))
    try:
        deadline = time.monotonic() + 3650
        beat = 0
        while not transfer.done():
            if job.cancel.is_set() or time.monotonic() > deadline:
                raise RuntimeError("已停止或超时")
            if time.monotonic() > beat:
                if not manager.update_host_status(key, "online", {"building": True}):
                    raise RuntimeError("节点已删除")
                beat = time.monotonic() + 20
            await asyncio.wait([transfer], timeout=1)
        await transfer
    finally:
        transfer.cancel()
        await asyncio.gather(transfer, return_exceptions=True)
        job.done.set()
        slot.job = None


async def worker_socket(ws: WebSocket):
    manager = AgentHostManager()
    token = ws.headers.get("x-app2docker-token", "")
    host = manager.get_agent_host_by_token(token)
    if not host or host["purpose"] != "build" or not host["team_id"] or host["host_type"] != "agent":
        await ws.close(code=1008)
        return
    key = host["host_id"]
    await ws.accept()
    slot = Slot(host)
    with _lock:
        existing = key in _slots
        if not existing:
            _slots[key] = slot
    if existing:
        await ws.close(code=1008)
        return
    try:
        while True:
            read = asyncio.create_task(ws.receive_json())
            wake = asyncio.create_task(slot.wake.wait())
            try:
                done, pending = await asyncio.wait([read, wake], timeout=65, return_when=asyncio.FIRST_COMPLETED)
                if not done:
                    break
            finally:
                for future in (read, wake):
                    if not future.done():
                        future.cancel()
                await asyncio.gather(read, wake, return_exceptions=True)
            if slot.retiring:
                break
            if read in done:
                report = read.result()
                info = report["host_info"]
                info.update(deploy_enabled=False, building=False)
                if not manager.update_host_status(key, "online", info, report["docker_info"]):
                    break
                with _lock:
                    slot.ready = slot.job is None and report["docker_info"].get("connected") is True
            if wake in done:
                slot.wake.clear()
                await _run(ws, slot, manager)
    except WebSocketDisconnect:
        pass
    except Exception as exc:
        logger.warning("构建通道中断 %s (%s)", key, type(exc).__name__)
    finally:
        with _lock:
            _slots.pop(key, None)
            if slot.job:
                slot.job.done.set()
        if not slot.retiring:
            manager.update_host_status(key, "offline", {"building": False})
        try:
            await ws.close()
        except RuntimeError:
            pass
