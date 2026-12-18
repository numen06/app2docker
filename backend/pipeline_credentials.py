"""Team-owned pipeline credentials. Only metadata crosses the management API."""
import base64
import hashlib
import json
import os
import re
import uuid
from datetime import datetime, timezone, date

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.serialization import pkcs12
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy import func, Column, String, Integer, Text, Boolean, JSON, UniqueConstraint
from sqlalchemy.exc import IntegrityError

from backend.database import get_db_session
from backend.models import Base, Pipeline
from backend.team_permissions import require_team_admin, require_team_member
from backend.resource_permissions import user_can_access_resource

router = APIRouter(prefix="/pipeline-credentials")
FIELDS = {"text": ("value",), "password": ("username", "password"),
          "access_key": ("id", "secret"), "file": ("file",),
          "android": ("file", "password", "alias")}
MAX_FILE = 1024 * 1024
NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_-]{0,63}")
ANDROID = {"android-qa-sign": "android", "android-debug-token": "text"}


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Credential(Base):
    __tablename__ = "pipeline_credentials"
    __table_args__ = (UniqueConstraint("team_id", "name"),)
    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    team_id = Column(String(36), nullable=False)
    name = Column(String(64), nullable=False)
    kind = Column(String(20), nullable=False)
    description = Column(Text, default="")
    # Explicitly shared OR assigned to at least one pipeline. Empty never means shared.
    shared = Column(Boolean, nullable=False, default=False)
    bindings = Column(JSON, nullable=False)
    sources = Column(JSON, default=dict)
    enabled = Column(Boolean, nullable=False, default=True)
    expires = Column(String(10))
    fingerprint = Column(String(64))
    provider = Column(String(32), nullable=False, default="encrypted")
    ciphertext = Column(Text)
    revision = Column(Integer, nullable=False, default=1)
    updated = Column(String, default=now)
    __mapper_args__ = {"version_id_col": revision}


class CredentialEvent(Base):
    __tablename__ = "pipeline_credential_events"
    id = Column(Integer, primary_key=True)
    team_id = Column(String(36), nullable=False, index=True)
    credential_id = Column(String(36), nullable=False, index=True)
    action = Column(String(32), nullable=False)
    actor = Column(String(64))
    pipeline_id = Column(String(36))
    task_id = Column(String(36))
    created = Column(String, default=now)


def audit(db, row, action, actor=None, pipeline=None, task=None):
    db.add(CredentialEvent(team_id=row.team_id, credential_id=row.id, action=action,
                           actor=actor, pipeline_id=pipeline, task_id=task))


def status(row):
    if not row.enabled:
        return "disabled"
    if row.expires:
        days = (date.fromisoformat(row.expires) - datetime.now(timezone.utc).date()).days
        if days < 0:
            return "expired"
        if days <= 30:
            return "expiring"
    return "active"


def public(row):
    return {**{k: getattr(row, k) for k in ("id", "name", "kind", "description", "shared",
            "enabled", "expires", "fingerprint", "provider", "revision", "updated")},
            "pipelines": list(row.bindings), "status": status(row)}


def cipher(row):
    from backend.auth import SECRET_KEY
    key = hashlib.sha256(b"app2docker/pipeline-credential/v1\0" + SECRET_KEY.encode()).digest()
    return AESGCM(key), json.dumps([row.team_id, row.id, row.name, row.kind]).encode()


def encode(row, material):
    box, aad = cipher(row)
    nonce = os.urandom(12)
    data = box.encrypt(nonce, json.dumps(material).encode(), aad)
    return base64.b64encode(nonce + data).decode()


def decode(row):
    box, aad = cipher(row)
    data = base64.b64decode(row.ciphertext, validate=True)
    return json.loads(box.decrypt(data[:12], data[12:], aad))


def require(condition, message):
    if not condition:
        raise HTTPException(422, message)


def set_material(row, material):
    require(isinstance(material, dict) and set(material) == set(FIELDS[row.kind]), "凭证字段不完整")
    for k, v in material.items():
        require(isinstance(v, str) and v.strip() and "\0" not in v, "凭证内容不能为空")
        if k != "file":
            require(len(v.encode()) <= 8192, "文本字段不能超过 8 KiB")
    if "file" in material:
        try:
            data = base64.b64decode(material["file"], validate=True)
        except ValueError:
            raise HTTPException(422, "文件格式错误") from None
        require(0 < len(data) <= MAX_FILE, "文件大小须在 1 B 到 1 MiB 之间")
        row.fingerprint = hashlib.sha256(data).hexdigest()
        if row.kind == "android":
            try:
                bag = pkcs12.load_pkcs12(data, material["password"].encode())
                cert = bag.cert.certificate
                if not bag.key or bag.cert.friendly_name != material["alias"].encode():
                    raise ValueError()
                row.expires = cert.not_valid_after_utc.date().isoformat()
                row.fingerprint = cert.fingerprint(hashes.SHA256()).hex()
            except Exception:
                raise HTTPException(422, "无法读取 P12 私钥，请核对证书、密码和别名") from None
    row.ciphertext = encode(row, material)


def scope(db, team, user, write=False):
    member = (require_team_admin if write else require_team_member)(db, team, user)
    admin = member.role in ("owner", "admin")
    allowed = {p.pipeline_id: p for p in db.query(Pipeline).filter_by(team_id=team)
               if admin or user_can_access_resource(db, user, "pipeline", p)}
    return admin, allowed


def identity(request):
    from backend.route_definitions import _resolve_user_id
    return _resolve_user_id(request)


def response(data):
    return JSONResponse(data, headers={"Cache-Control": "no-store"})


@router.get("")
def listing(request: Request, team_id: str):
    user = identity(request)
    with get_db_session() as db:
        admin, allowed = scope(db, team_id, user)
        items = []
        uses = db.query(CredentialEvent.credential_id, func.count()).filter_by(
            team_id=team_id, action="use")
        if not admin:
            uses = uses.filter(CredentialEvent.pipeline_id.in_(allowed.keys()))
        counts = dict(uses.group_by(CredentialEvent.credential_id).all())
        for row in db.query(Credential).filter_by(team_id=team_id).order_by(Credential.name):
            if not admin and not row.shared and not set(row.bindings).intersection(allowed):
                continue
            item = public(row)
            if not admin:
                item["pipelines"] = [p for p in row.bindings if p in allowed]
            item["uses"] = counts.get(row.id, 0)
            items.append(item)
        return response(dict(items=items, can_manage=admin, pipelines=[
            dict(id=p.pipeline_id, name=p.name, kind=p.project_type) for p in allowed.values()]))


def find(db, team, key):
    row = db.query(Credential).filter_by(team_id=team, id=key).first()
    if not row:
        raise HTTPException(404, "凭证不存在")
    return row


@router.get("/{key}/history")
def history(request: Request, key: str, team_id: str):
    user = identity(request)
    with get_db_session() as db:
        require_team_admin(db, team_id, user)
        find(db, team_id, key)
        events = db.query(CredentialEvent).filter_by(team_id=team_id, credential_id=key)
        return response([dict(action=e.action, created=e.created, actor=e.actor,
                              pipeline_id=e.pipeline_id, task_id=e.task_id)
                         for e in events.order_by(CredentialEvent.id.desc()).limit(100)])


def check_origin(request):
    if request.headers.get("sec-fetch-site", "same-origin") != "same-origin":
        raise HTTPException(403, "禁止跨站修改凭证")


async def body(request):
    check_origin(request)
    if request.headers.get("content-type", "").split(";")[0] != "application/json":
        raise HTTPException(415, "请使用 JSON")
    # Never let validation errors echo private fields back to the caller.
    raw = bytearray()
    async for part in request.stream():
        raw.extend(part)
        if len(raw) > 1500000:
            raise HTTPException(413, "凭证请求过大")
    try:
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError()
        return data
    except (ValueError, RecursionError):
        raise HTTPException(400, "凭证请求格式错误") from None


def update(db, user, team, payload, key=None):
    _, allowed = scope(db, team, user, True)
    if key:
        row = find(db, team, key)
        if row.revision != payload.get("revision"):
            raise HTTPException(409, "凭证已更新，请刷新")
    else:
        name, kind = payload.get("name"), payload.get("kind")
        require(isinstance(name, str) and NAME.fullmatch(name) and name not in ANDROID and name not in {"android-prod-sign", "android-prod-publish"}, "名称无效或已保留")
        require(isinstance(kind, str) and kind in FIELDS, "凭证类型无效")
        row = Credential(id=str(uuid.uuid4()), team_id=team, name=name, kind=kind,
                         provider="encrypted", enabled=True, shared=False)
        db.add(row)
    managed = row.provider != "encrypted"
    action = "edit" if key else "create"
    if managed:
        require(set(payload) == {"revision", "enabled"}, "隔离签名凭证仅支持启用和停用")
    if "enabled" in payload:
        require(key and set(payload) == {"revision", "enabled"}, "请单独修改启用状态")
        require(type(payload["enabled"]) is bool, "状态无效")
        row.enabled = payload["enabled"]
        action = "enable" if row.enabled else "disable"
    if not managed and (not key or set(payload) - {"enabled", "revision"}):
        description = payload.get("description", "")
        require(isinstance(description, str) and len(description) <= 240, "说明最长 240 字")
        row.description = description
        shared = payload.get("shared", False)
        ids = payload.get("pipelines", [])
        require(type(shared) is bool and isinstance(ids, list) and all(
            isinstance(i, str) and i in allowed for i in ids), "授权范围无效")
        require((shared and not ids) or (not shared and ids), "请选择指定流水线或团队共享")
        row.shared, row.bindings = shared, list(dict.fromkeys(ids))
        row.sources = {i: source_identity(allowed[i]) for i in ids}
        if row.kind != "android":
            expires = payload.get("expires") or None
            try:
                row.expires = date.fromisoformat(expires).isoformat() if expires else None
            except (ValueError, TypeError):
                raise HTTPException(422, "到期日期无效") from None
        if not key or "material" in payload:
            set_material(row, payload.get("material"))
            if key:
                action = "rotate"
    row.updated = now()
    if key:
        row.revision += 1
    audit(db, row, action, actor=user)
    commit(db)
    return public(row)


def commit(db):
    from sqlalchemy.orm.exc import StaleDataError
    try:
        db.commit()
    except (IntegrityError, StaleDataError):
        db.rollback()
        raise HTTPException(409, "名称已占用或凭证已更新，请刷新") from None


@router.post("")
@router.put("/{key}")
async def save(request: Request, team_id: str, key: str = None):
    if (request.method == "POST") != (key is None):
        raise HTTPException(400, "请求无效")
    user = identity(request)
    payload = await body(request)
    from starlette.concurrency import run_in_threadpool

    def persist():
        with get_db_session() as db:
            return response(update(db, user, team_id, payload, key))
    return await run_in_threadpool(persist)


@router.delete("/{key}")
def remove(request: Request, team_id: str, key: str, revision: int):
    check_origin(request)
    user = identity(request)
    with get_db_session() as db:
        require_team_admin(db, team_id, user)
        row = find(db, team_id, key)
        if row.provider != "encrypted" or row.enabled or row.revision != revision:
            raise HTTPException(409, "凭证受保护、仍启用或版本已变化")
        audit(db, row, "delete", actor=user)
        db.delete(row)
        commit(db)
    return response({"deleted": True})


def source_identity(p):
    return [p.git_url, p.branch, p.workflow_path]


def references(env):
    from backend.ci_workflow import SECRET_REF
    return {k: ref.groups() for k, val in env.items() if (ref := SECRET_REF.fullmatch(val))}


def resolve(db, cfg, refs):
    """Read only grants for the current pipeline, with the source rechecked at use."""
    pid, team = cfg["pipeline_id"], cfg["team_id"]
    p = db.query(Pipeline).filter_by(pipeline_id=pid, team_id=team, enabled=True).first()
    if (not p or p.project_type != "github_actions" or cfg.get("git_ref_type") != "branch"
            or source_identity(p) != [cfg.get("git_url"), cfg.get("branch"), cfg.get("workflow_path")]):
        raise ValueError("仅授权流水线的指定仓库、工作流和默认配置分支可使用凭证")
    names = {name for name, field in refs.values()}
    rows = {r.name: r for r in db.query(Credential).filter_by(team_id=team)
            .filter(Credential.name.in_(names))}
    for name, field in refs.values():
        row = rows.get(name)
        if (not row or row.provider != "encrypted" or row.kind == "android"
                or status(row) not in ("active", "expiring")
                or not (row.shared or (pid in row.bindings and row.sources.get(pid) == source_identity(p)))):
            raise ValueError("流水线凭证不可用或未获授权")
        if field not in (FIELDS[row.kind] if row.kind in ("password", "access_key") else (None,)):
            raise ValueError("流水线凭证引用字段不匹配")
    return rows


def validate_plan(cfg, plan):
    blocks = [plan["env"]]
    for job in plan["jobs"].values():
        blocks.append(job.get("env", {}))
        blocks.extend(s.get("env", {}) for s in job["steps"])
    refs = {(i, k): v for i, data in enumerate(blocks) for k, v in references(data).items()}
    if refs:
        with get_db_session() as db:
            resolve(db, cfg, refs)


def secret_script(cfg, task, script, env):
    import shlex
    refs = references(env)
    if not refs:
        return None
    with get_db_session() as db:
        rows = resolve(db, cfg, refs)
        try:
            values = {k: decode(v) for k, v in rows.items()}
            files = {k for k, v in rows.items() if v.kind == "file"}
        except Exception:
            raise ValueError("流水线凭证解密失败") from None
        for row in rows.values():
            audit(db, row, "use", pipeline=cfg["pipeline_id"], task=task)
        db.commit()
    lines = ["umask 077", "A2D_DIR=$(mktemp -d /run/a2d/step.XXXXXXXX)",
             """trap 'rm -rf "$A2D_DIR"' EXIT"""]
    exports = []
    for key, val in env.items():
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key) or key.startswith("A2D_"):
            raise ValueError("凭证变量名无效")
        if key in refs:
            name, field = refs[key]
            if name in files:
                lines.append(f"""base64 -d > "$A2D_DIR/{key}" <<'A2D_FILE'
{values[name]["file"]}
A2D_FILE""")
                exports.append(f'export {key}="$A2D_DIR/{key}"')
                continue
            val = values[name][field or "value"]
        exports.append(f"export {key}={shlex.quote(val)}")
    # The step cannot replace the cleanup trap of the outer process.
    lines.extend(["(", *exports, "sh -ec " + shlex.quote(script) + " </dev/null", ")"])
    return ("\n".join(lines) + "\n").encode()
