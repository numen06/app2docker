"""Team artifact catalogue. Expiration applies only to temporary uploads."""
import hashlib
import json
import logging
import os
import re
import shutil
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

import anyio
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from fastapi.responses import FileResponse, JSONResponse

from backend.file_artifacts import digest

router = APIRouter(prefix="/artifacts")
ROOT = Path("data/temporary_artifacts")
MAX_FILE = 2 * 1024**3
MAX_TEAM = 10 * 1024**3
MAX_ITEMS = 500
DAY = 86400
HEADERS = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"}
lock = threading.Lock()
log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Access:
    team: str
    user: str
    username: str
    admin: bool

    @property
    def folder(self):
        return ROOT / hashlib.sha256(self.team.encode()).hexdigest()


def authorize(request: Request, team_id: str):
    from backend.database import get_db_session
    from backend.route_definitions import require_auth
    from backend.team_permissions import (effective_menu_permissions_for_team_user,
                                          get_user_id_by_username, require_team_member)
    if request.method not in ("GET", "HEAD") and request.headers.get("sec-fetch-site", "same-origin") != "same-origin":
        raise HTTPException(403, "禁止跨站修改产物")
    name = require_auth(request)
    with get_db_session() as db:
        user = get_user_id_by_username(db, name)
        member = require_team_member(db, team_id, user)
        if "menu.pipeline" not in effective_menu_permissions_for_team_user(name, member.role):
            raise HTTPException(403, "没有产物管理权限")
        return Access(team_id, user, name, member.role in ("owner", "admin"))


def metadata(folder):
    if folder.is_symlink() or not re.fullmatch("[a-f0-9]{32}", folder.name):
        raise FileNotFoundError
    row = json.loads((folder / "meta.json").read_bytes())
    if row["id"] != folder.name:
        raise ValueError("产物索引不匹配")
    return row


def cleanup():
    """Run with periodic disk maintenance, even if Docker cache pruning is off."""
    if not ROOT.exists():
        return
    now = time.time()
    for team in ROOT.iterdir():
        if team.is_symlink() or not team.is_dir() or not re.fullmatch("[a-f0-9]{64}", team.name):
            continue
        for folder in team.iterdir():
            try:
                if folder.is_symlink() or not folder.is_dir():
                    continue
                if folder.name.startswith(".pending-"):
                    expired = folder.stat().st_mtime < now - DAY
                else:
                    expired = metadata(folder)["expires"] <= now
                if expired:
                    shutil.rmtree(folder)
            except FileNotFoundError:
                continue
            except (OSError, KeyError, ValueError, TypeError):
                log.warning("暂存产物清理失败 %s", folder.name)


def visible(row, access):
    return (row["expires"] > time.time() and row["team"] == access.team
            and (row["shared"] or row["owner"] == access.user))


def public(row, access):
    return {**{k: row[k] for k in ("id", "name", "size", "sha256", "created",
                                   "expires", "username", "shared")},
            "can_delete": row["owner"] == access.user or access.admin,
            "mine": row["owner"] == access.user,
            "reference": bool(row.get("archive")),
            "target": (row.get("target") or {}).get("id") if row["owner"] == access.user else None}


def lookup(access, key):
    if not re.fullmatch("[a-f0-9]{32}", key):
        raise HTTPException(404, "产物不存在或已过期")
    try:
        row = metadata(access.folder / key)
        if visible(row, access):
            return row
    except FileNotFoundError:
        pass
    raise HTTPException(404, "产物不存在或已过期")


def targets(access):
    from backend.database import get_db_session
    from backend.models import Pipeline
    from backend.resource_permissions import get_effective_permission
    with get_db_session() as db:
        rows = db.query(Pipeline).filter_by(team_id=access.team, project_type="github_actions")
        return [{"id": p.pipeline_id, "name": p.name, "branch": p.branch} for p in rows
                if get_effective_permission(db, access.user, "pipeline", p.pipeline_id) == "admin"]


def archives(access):
    from backend import ci_runner
    from backend.database import get_db_session
    from backend.file_artifacts import FileArtifacts
    from backend.models import Pipeline
    from backend.resource_permissions import get_effective_permission
    results, unavailable = [], 0
    with get_db_session() as db:
        rows = db.query(Pipeline.pipeline_id, Pipeline.name).filter_by(team_id=access.team)
        allowed = []
        for key, name in rows:
            if (ci_runner.scope(access.team, key) / "artifacts").is_dir():
                permission = get_effective_permission(db, access.user, "pipeline", key)
                if permission:
                    allowed.append((key, name, permission == "admin"))
    for key, name, can_send in allowed:
        store = FileArtifacts(ci_runner.scope(access.team, key) / "artifacts")
        try:
            for row in store.list():
                if row.get("team_id") != access.team or row.get("pipeline_id") != key:
                    continue
                title = row.get("artifact_name") or row["version"]
                if row.get("platform") and (row.get("outputs") or row.get("matrix")):
                    title += " · " + row["platform"]
                results.append(dict(id=row["id"], pipeline_id=key, pipeline=name, can_send=can_send,
                                    name=title,
                                    commit=row["commit"], created_at=row["created_at"],
                                    files=row["files"], outputs=row.get("outputs"), matrix=row.get("matrix"), platform=row.get("platform"),
                                    task_id=row.get("task_id")))
        except (OSError, ValueError, KeyError):
            unavailable += 1
    return sorted(results, key=lambda r: r["created_at"], reverse=True), unavailable


@router.get("")
def catalogue(access: Access = Depends(authorize)):
    items, unavailable = [], 0
    if access.folder.exists():
        for folder in access.folder.iterdir():
            try:
                row = metadata(folder)
                if visible(row, access):
                    items.append(public(row, access))
            except FileNotFoundError:
                continue
            except (OSError, KeyError, ValueError, TypeError):
                unavailable += 1
    history, skipped = archives(access)
    return JSONResponse(dict(items=sorted(items, key=lambda r: r["created"], reverse=True),
                             archives=history, unavailable=unavailable + skipped,
                             targets=targets(access), max_bytes=MAX_FILE), headers=HEADERS)


def reserve(access, size):
    # Include incomplete transfers so concurrent uploads cannot overbook the team.
    with lock:
        root = access.folder
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        total = count = 0
        for folder in root.iterdir():
            try:
                if folder.is_symlink() or not folder.is_dir():
                    continue
                total += int((folder / "size").read_text())
                count += 1
            except FileNotFoundError:
                continue
        if total + size > MAX_TEAM or count >= MAX_ITEMS:
            raise HTTPException(413, "团队暂存区已满，请先删除不再需要的文件")
        if shutil.disk_usage(root).free < size + 1024**3:
            raise HTTPException(507, "暂存磁盘空间不足")
        pending = Path(tempfile.mkdtemp(prefix=".pending-", dir=root))
        (pending / "size").write_text(str(size))
        return pending


def save_record(pending, access, name, days, size, checksum, shared=False, archive=None):
    key, now = uuid.uuid4().hex, int(time.time())
    row = dict(id=key, name=name, owner=access.user, username=access.username,
               team=access.team, shared=shared, created=now, expires=now + days * DAY,
               size=size, sha256=checksum, archive=archive)
    (pending / "meta.json").write_text(json.dumps(row))
    with lock:
        pending.rename(access.folder / key)
    return JSONResponse(public(row, access), status_code=201, headers=HEADERS)


@router.put("/temporary", status_code=201)
async def upload(request: Request, name: str, days: int = 1, shared: bool = False,
                 access: Access = Depends(authorize)):
    if (not name or name != name.strip() or name in (".", "..") or len(name.encode()) > 240
            or re.search(r'[/\\\x00-\x1f\x7f]', name)):
        raise HTTPException(422, "文件名无效")
    if days not in (1, 3, 7):
        raise HTTPException(422, "保留时间可选 1、3、7 天")
    length = request.headers.get("content-length", "")
    if not re.fullmatch(r"[0-9]{1,12}", length):
        raise HTTPException(411, "需要文件长度")
    size = int(length)
    if not 0 < size <= MAX_FILE:
        raise HTTPException(413, "只接受非空文件，单个文件最大 2 GiB")
    pending = await anyio.to_thread.run_sync(reserve, access, size)
    try:
        checksum, written = hashlib.sha256(), 0
        async with await anyio.open_file(pending / "blob", "xb") as out:
            async for chunk in request.stream():
                written += len(chunk)
                if written > size:
                    raise HTTPException(413, "文件超出声明长度")
                checksum.update(chunk)
                await out.write(chunk)
        if written != size:
            raise HTTPException(400, "文件传输不完整")
        return save_record(pending, access, name, days, size, checksum.hexdigest(), shared)
    finally:
        shutil.rmtree(pending, ignore_errors=True)


def archived_file(team, user, pipeline, artifact, file):
    from backend.ci_runner import scope
    from backend.database import get_db_session
    from backend.file_artifacts import FileArtifacts
    from backend.models import Pipeline
    from backend.resource_permissions import require_resource_permission
    from backend.team_permissions import require_team_member
    with get_db_session() as db:
        require_team_member(db, team, user)
        if not db.query(Pipeline).filter_by(team_id=team, pipeline_id=pipeline).first():
            raise HTTPException(404, "未找到流水线")
        require_resource_permission(db, user, "pipeline", pipeline, "admin")
    store = FileArtifacts(scope(team, pipeline) / "artifacts")
    try:
        bundle = store.get(artifact)
        if bundle.get("team_id") != team or bundle.get("pipeline_id") != pipeline:
            raise KeyError
        info = bundle["files"][file]
        folder = store.root / artifact
        path = folder / file
        path.resolve(strict=True).relative_to(folder.resolve())
        if path.resolve() != folder.resolve() / file or path.is_symlink():
            raise ValueError
        return path, info
    except (KeyError, ValueError, OSError):
        raise HTTPException(404, "归档文件不可用") from None


class ArchiveFile(BaseModel):
    pipeline: str
    artifact: str
    file: str


@router.post("/temporary/from-archive")
def from_archive(source: ArchiveFile, days: int = 1, access: Access = Depends(authorize)):
    if days not in (1, 3, 7):
        raise HTTPException(422, "保留时间可选 1、3、7 天")
    ref = dict(source)
    path, info = archived_file(access.team, access.user, **ref)
    pending = reserve(access, 0)
    try:
        return save_record(pending, access, path.name, days, info["size"], info["sha256"], archive=ref)
    finally:
        shutil.rmtree(pending, ignore_errors=True)


def target_binding(team, user, key):
    from backend.database import get_db_session
    from backend.models import Pipeline
    from backend.pipeline_credentials import source_identity
    from backend.resource_permissions import require_resource_permission
    from backend.team_permissions import require_team_member
    with get_db_session() as db:
        require_team_member(db, team, user)
        pipeline = db.query(Pipeline).filter_by(team_id=team, pipeline_id=key,
                                               project_type="github_actions").first()
        if not pipeline:
            raise HTTPException(404, "目标必须是当前团队的文件工作流")
        require_resource_permission(db, user, "pipeline", key, "admin")
        return {"id": key, "source": source_identity(pipeline)}


@router.put("/temporary/{key}/access")
def change_access(key: str, shared: bool | None = None, target: str | None = None,
                  access: Access = Depends(authorize)):
    if (shared is None) == (target is None):
        raise HTTPException(422, "请单独设置分享或流水线传递")
    binding = target_binding(access.team, access.user, target) if target else None
    with lock:
        row = lookup(access, key)
        if row["owner"] != access.user:
            raise HTTPException(403, "仅上传者可更改传递权限")
        if shared is not None:
            row["shared"] = shared
        else:
            row["target"] = binding
        folder = access.folder / key
        tmp = folder / "meta.next"
        tmp.write_text(json.dumps(row))
        tmp.replace(folder / "meta.json")
    return JSONResponse(public(row, access), headers=HEADERS)


def transfer(cfg, key):
    # Only the named workflow may pull. No web session or team's shared flag is used.
    team, pid = cfg["team_id"], cfg["pipeline_id"]
    try:
        if not re.fullmatch("[0-9a-f]{32}", key):
            raise ValueError
        row = metadata(Access(team, "", "", False).folder / key)
        target = row.get("target")
        if (not target or target["id"] != pid or row["team"] != team or row["expires"] <= time.time()
                or cfg["project_type"] != "github_actions" or cfg["git_ref_type"] != "branch"
                or target["source"] != [cfg["git_url"], cfg["branch"], cfg["workflow_path"]]
                or target != target_binding(team, row["owner"], pid)):
            raise ValueError
        current, path = checked(Access(team, row["owner"], "", False), key)
        if current.get("target") != target:
            raise ValueError
        return current, path
    except (HTTPException, OSError, KeyError, ValueError):
        raise ValueError("传递文件已失效、校验失败或未授权给当前流水线与分支") from None


def checked(access, key):
    row = lookup(access, key)
    path = access.folder / key / "blob"
    if row.get("archive"):
        path, _ = archived_file(access.team, row["owner"], **row["archive"])
    try:
        if not path.is_symlink() and path.is_file():
            with path.open("rb") as stream:
                if os.fstat(stream.fileno()).st_size == row["size"] and digest(stream) == row["sha256"]:
                    return row, path
    except OSError:
        pass
    raise HTTPException(409, "文件缺失或校验失败，已阻止下载")


@router.get("/temporary/{key}/verify")
def verify(key: str, access: Access = Depends(authorize)):
    row, _ = checked(access, key)
    return JSONResponse({"id": key, "verified": True, "sha256": row["sha256"]}, headers=HEADERS)


@router.get("/temporary/{key}/download")
def download(key: str, access: Access = Depends(authorize)):
    row, path = checked(access, key)
    return FileResponse(path, filename=row["name"], media_type="application/octet-stream",
                        headers=HEADERS)


@router.delete("/temporary/{key}")
def delete(key: str, access: Access = Depends(authorize)):
    row = lookup(access, key)
    if not public(row, access)["can_delete"]:
        raise HTTPException(403, "只有上传者或团队管理员可以删除")
    with lock:
        try:
            shutil.rmtree(access.folder / key)
        except FileNotFoundError:
            pass
    return {"deleted": True}
