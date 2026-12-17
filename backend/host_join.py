"""One-use authorizations for registering a single team host."""
import hashlib
import os
import re
import secrets
import shlex
import time
import uuid
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse
from sqlalchemy.exc import IntegrityError

from backend.agent_host_manager import enrollment_digest
from backend.crypto_utils import encrypt_password
from backend.database import get_db_session
from backend.handlers import OperationLogger
from backend.models import AgentHost, Host, HostJoinTicket, User
from backend.resource_permissions import grant_creator_admin
from backend.route_definitions import require_auth
from backend.team_permissions import get_user_id_by_username, require_team_admin

router = APIRouter(prefix="/host-join", tags=["主机接入"])
NO_STORE = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
TTL = 600
Kind = Literal["agent", "ssh", "portainer"]


def digest(code):
    return hashlib.sha256(code.encode()).hexdigest()


def current_team(db, request, team_id):
    username = require_auth(request)
    uid = get_user_id_by_username(db, username)
    require_team_admin(db, team_id, uid)
    return username, uid


def resolve_image():
    from backend.handlers import docker_builder

    try:
        image = docker_builder.client.images.get(
            os.environ.get("A2D_JOIN_IMAGE", "local/app2docker-agent:3.2.0")
        )
        if (image.attrs.get("Os") != "linux"
                or image.attrs["Config"]["Entrypoint"] != ["/usr/local/bin/app2docker-agent"]
                or not re.fullmatch(r"sha256:[a-f0-9]{64}", image.id)
                or image.attrs["Architecture"] not in ("amd64", "arm64")):
            raise ValueError("unsupported agent")
        return image
    except Exception:
        raise HTTPException(503, "未找到可用的 Rust Agent 镜像，请先在服务端准备独立客户端镜像")


def check_ticket(db, code):
    ticket = db.get(HostJoinTicket, digest(code))
    if not ticket or ticket.expires_at <= time.time():
        raise HTTPException(410, "接入命令已过期、被撤销或已使用")
    user = db.get(User, ticket.user_id)
    if not user or not user.enabled:
        raise HTTPException(403, "签发账号不可用")
    require_team_admin(db, ticket.team_id, ticket.user_id)
    return ticket, user.username


@router.post("/tickets", summary="生成一次性接入命令")
def issue(request: Request, team_id: str, kind: Kind, purpose: Literal["deploy", "build"] = "deploy"):
    """团队管理员从 HTTPS 工作台签发。每个账号在同一团队每种类型仅保留最新一条，10 分钟有效。"""
    with get_db_session() as db:
        username, user_id = current_team(db, request, team_id)
        origin = request.headers.get("origin", "")
        if not re.fullmatch(r"https://[a-zA-Z0-9.\-\[\]:]{1,280}", origin):
            raise HTTPException(400, "请通过可从目标机访问的 HTTPS 地址打开工作台")
        if not request.headers.get("authorization"):
            raise HTTPException(401, "请重新登录工作台签发接入命令")
        if purpose == "build" and kind != "agent":
            raise HTTPException(400, "分担构建需要 Rust Agent")
        image = resolve_image() if kind == "agent" else None
        code = secrets.token_urlsafe(32)
        now = int(time.time())
        db.query(HostJoinTicket).filter(HostJoinTicket.expires_at <= now).delete()
        db.query(HostJoinTicket).filter_by(team_id=team_id, user_id=user_id, kind=kind).delete()
        row = HostJoinTicket(digest=digest(code), team_id=team_id, user_id=user_id, kind=kind,
                             origin=origin, expires_at=now + TTL, image_id=image.id if image else "",
                             architecture=image.attrs["Architecture"] if image else "")
        row.purpose = purpose
        db.add(row)
        db.commit()
        command = f"curl -qfsS -d code={code} {shlex.quote(origin + '/api/host-join/install')} | sh"
        result = dict(command=command, ticket_id=row.digest, expires_in=TTL, architecture=row.architecture)
    OperationLogger.log(username, "host_join_issue", {"host_type": kind, "purpose": purpose}, team_id=team_id)
    return JSONResponse(result, headers=NO_STORE)


@router.delete("/tickets/{ticket_id}", summary="撤销未使用的接入命令")
def revoke(request: Request, ticket_id: str, team_id: str):
    with get_db_session() as db:
        username, user_id = current_team(db, request, team_id)
        changed = db.query(HostJoinTicket).filter_by(
            digest=ticket_id, user_id=user_id, team_id=team_id).delete()
        db.commit()
    if changed:
        OperationLogger.log(username, "host_join_revoke", {}, team_id=team_id)
    return {"revoked": bool(changed)}


@router.post("/install", summary="获取本次接入脚本", response_class=PlainTextResponse)
def install(code: str = Form(...)):
    """由生成的命令调用。仅使用一次性接入码，无需提供个人令牌。"""
    with get_db_session() as db:
        ticket, _ = check_ticket(db, code)
        params = dict(server=ticket.origin, kind=ticket.kind, purpose=ticket.purpose, image=ticket.image_id,
                      arch=ticket.architecture, code=code)
    script = Path(__file__).with_name("host_join.sh").read_text(encoding="utf-8")
    settings = "".join(f"{key}={shlex.quote(value)}\n" for key, value in params.items())
    # The call comes last so a partial download cannot start the installer.
    return PlainTextResponse(settings + script + "\njoin_host\n", headers=NO_STORE)


@router.post("/image", summary="下载接入命令绑定的 Rust Agent 镜像", response_class=StreamingResponse)
def download(code: str = Form(...)):
    """仅限 Agent 接入命令。返回 Docker 镜像归档，镜像 ID 由服务端固定。"""
    with get_db_session() as db:
        ticket, _ = check_ticket(db, code)
        if ticket.kind != "agent":
            raise HTTPException(403, "非 Agent 接入命令")
        image = resolve_image()
        if image.id != ticket.image_id:
            raise HTTPException(409, "镜像已更新，请重新生成接入命令")
    return StreamingResponse(image.save(named=False, chunk_size=1024 * 1024),
                             media_type="application/x-tar", headers=NO_STORE)


def validate_address(address, kind):
    if kind == "ssh":
        valid = re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9.:-]{0,252}", address)
    else:
        try:
            url = urlsplit(address)
            valid = (url.scheme == "https" and url.hostname and not url.username and not url.password
                     and not url.query and not url.fragment and (url.port is None or url.port > 0)
                     and not re.search(r"[\s\\]", address) and len(address) <= 500)
        except ValueError:
            valid = False
    if not valid:
        raise HTTPException(400, "主机地址格式错误，Portainer 须使用 HTTPS")


@router.post("/register", summary="兑换接入码并登记主机", response_class=PlainTextResponse)
def register(code: str = Form(...), name: str = Form(...), address: str = Form(""),
             account: str = Form(""), number: str = Form(""), secret: str = Form("")):
    """接入码固定类型和团队。SSH 使用端口、账号及密码，Portainer 使用 Endpoint ID 和 API Key。"""
    if not re.fullmatch(r"[\w][\w.\-]{0,99}", name) or name == "本地主机":
        raise HTTPException(400, "主机名称无效或为系统保留名称")
    with get_db_session() as db:
        # Claim by conditional delete within the host creation transaction.
        ticket, username = check_ticket(db, code)
        kind, team_id, user_id = ticket.kind, ticket.team_id, ticket.user_id
        purpose = ticket.purpose
        token = None
        fields = dict(host_id=str(uuid.uuid4()), name=name, team_id=team_id, created_by=user_id)
        if kind == "agent":
            token = "join_" + secrets.token_urlsafe(32)
            host = AgentHost(**fields, host_type=kind, purpose=purpose, token=enrollment_digest(token))
        else:
            validate_address(address, kind)
            if not secret or len(secret) > 8192 or not re.fullmatch(r"[1-9][0-9]{0,8}", number):
                raise HTTPException(400, "凭证、端口或 Endpoint ID 无效")
            if kind == "ssh":
                if not re.fullmatch(r"[\w][\w.\-]{0,127}", account) or int(number) > 65535:
                    raise HTTPException(400, "SSH 用户名或端口无效")
                host = Host(**fields, host=address, port=int(number), username=account,
                            password=encrypt_password(secret), docker_enabled=False)
            else:
                host = AgentHost(**fields, host_type=kind, portainer_auth_mode="apiKey",
                                 portainer_url=address.rstrip("/"), portainer_endpoint_id=int(number),
                                 portainer_api_key="enc:v1:" + encrypt_password(secret))
        changed = db.query(HostJoinTicket).filter(
            HostJoinTicket.digest == digest(code), HostJoinTicket.expires_at > int(time.time())
        ).delete(synchronize_session=False)
        if not changed:
            raise HTTPException(410, "命令已失效")
        if (db.query(Host).filter_by(name=name).first()
                or db.query(AgentHost).filter_by(name=name).first()):
            raise HTTPException(409, "主机名称已存在")
        try:
            db.add(host)
            db.flush()
            if kind != "ssh":
                grant_creator_admin(db, "agent_host", fields["host_id"], user_id)
            db.commit()
        except IntegrityError:
            db.rollback()
            raise HTTPException(409, "主机登记冲突")
    OperationLogger.log(username, "host_join_complete", {"host_type": kind, "purpose": purpose, "name": name,
                        "host_id": fields["host_id"]}, team_id=team_id)
    return PlainTextResponse(token or "registered", headers=NO_STORE)
