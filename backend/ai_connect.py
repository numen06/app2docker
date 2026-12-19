"""Account-owned, single-use CLI enrollment for an AI coding assistant."""
import hashlib
import io
import secrets
import time
import zipfile
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field, SecretStr
from sqlalchemy.exc import IntegrityError

from backend.app_key_manager import stage_app_key
from backend.auth import verify_auth_from_request
from backend.cli_credential_manager import stage_credential
from backend.database import get_db_session
from backend.handlers import OperationLogger
from backend.models import AiConnectTicket as Ticket, TeamMember, User

router = APIRouter(prefix="/ai-connect", tags=["CLI 认证"])
NO_STORE = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
TTL = 300
Mode = Literal["certificate", "api-key"]


class Grant(BaseModel):
    team_id: str = Field(min_length=1, max_length=36)
    mode: Mode
    name: str = Field(min_length=1, max_length=100)
    days: Literal[7, 30, 90] = 30


class Claim(BaseModel):
    code: SecretStr
    mode: Mode
    public_key: str = Field(default="", max_length=16384)


@lru_cache(maxsize=1)
def bundle():
    root = Path(__file__).resolve().parents[1]
    buf = io.BytesIO()
    # Only ship the known CLI, installer and Skill. No working tree/config files.
    with zipfile.ZipFile(buf, "w") as out:
        for name in ("cli.py", "install_ai.py"):
            src = root / "cli/src/app2docker_cli" / name
            out.writestr(zipfile.ZipInfo("__main__.py" if name == "install_ai.py" else name),
                         src.read_bytes())
        for name in ("SKILL.md", "agents/openai.yaml", "references/cli.md"):
            out.writestr(zipfile.ZipInfo(name), (root / "skills/app2docker-build" / name).read_bytes())
    return buf.getvalue()


@router.get("/cli.pyz")
def download():
    return Response(bundle(), media_type="application/octet-stream", headers=NO_STORE)


def owner(request, db):
    origin = request.headers.get("origin")
    if (request.headers.get("sec-fetch-site", "same-origin") != "same-origin"
            or (origin and origin != "https://" + request.headers.get("host", ""))
            or "access_token" in request.query_params):
        raise HTTPException(403, "请在本站 CLI 认证页操作")
    auth = verify_auth_from_request(request)
    if not auth.get("valid") or auth.get("auth_type") == "api_key":
        raise HTTPException(401, "请登录网页后操作")
    user = db.query(User).filter_by(username=auth["username"], enabled=True).first()
    if not user or auth.get("user_id", user.user_id) != user.user_id:
        raise HTTPException(403, "账号不可用")
    return user


def member(db, uid, team_id):
    if not db.query(TeamMember).filter_by(user_id=uid, team_id=team_id).first():
        raise HTTPException(403, "请先加入该团队")


@router.post("/tickets")
def issue(body: Grant, request: Request):
    if not body.name.strip():
        raise HTTPException(400, "请填写凭证名称")
    checksum = hashlib.sha256(bundle()).hexdigest()
    code = secrets.token_urlsafe(32)
    now = int(time.time())
    with get_db_session() as db:
        user = owner(request, db)
        member(db, user.user_id, body.team_id)
        db.query(Ticket).filter((Ticket.user_id == user.user_id) | (Ticket.deadline <= now)).delete()
        row = Ticket(user_id=user.user_id, team_id=body.team_id, name=body.name.strip(),
                     mode=body.mode, digest=hashlib.sha256(code.encode()).hexdigest(),
                     deadline=now + TTL, days=body.days)
        db.add(row)
        db.flush()
        data = dict(id=row.ticket_id, code=code, ttl=TTL, sha256=checksum)
        db.commit()
    return JSONResponse(data, headers=NO_STORE)


@router.get("/tickets/{ticket_id}")
def status(ticket_id: str, request: Request):
    with get_db_session() as db:
        user = owner(request, db)
        row = db.query(Ticket).filter_by(user_id=user.user_id, ticket_id=ticket_id).first()
        state = "invalid"
        if row:
            if row.digest is None:
                state = "claimed"
            elif row.deadline > time.time():
                state = "pending"
        return JSONResponse({"state": state}, headers=NO_STORE)


@router.delete("/tickets/{ticket_id}")
def cancel(ticket_id: str, request: Request):
    with get_db_session() as db:
        user = owner(request, db)
        n = db.query(Ticket).filter_by(user_id=user.user_id, ticket_id=ticket_id).filter(
            Ticket.digest.isnot(None)).delete()
        db.commit()
        return {"cancelled": bool(n)}


@router.post("/exchange")
def exchange(body: Claim):
    digest = hashlib.sha256(body.code.get_secret_value().encode()).hexdigest()
    if (body.mode == "certificate") != bool(body.public_key):
        raise HTTPException(400, "公钥与认证方式不匹配")
    with get_db_session() as db:
        ticket = db.query(Ticket).filter_by(digest=digest, mode=body.mode).first()
        # Conditional write and credential creation share one transaction. A
        # competing exchange, cancellation or failed binding cannot mint twice.
        if not ticket or db.query(Ticket).filter(
            Ticket.digest == digest, Ticket.deadline > int(time.time())
        ).update({"digest": None}, synchronize_session=False) != 1:
            raise HTTPException(410, "接入码已失效，请重新生成")
        user = db.query(User).filter_by(user_id=ticket.user_id, enabled=True).first()
        if not user:
            raise HTTPException(403, "账号不可用")
        member(db, user.user_id, ticket.team_id)
        username = user.username
        expiry = datetime.now() + timedelta(days=ticket.days)
        data = {"team_id": ticket.team_id, "auth_mode": ticket.mode}
        try:
            if ticket.mode == "certificate":
                cred = stage_credential(db, user.user_id, ticket.name, body.public_key, expiry)
                data["credential_id"] = cred.credential_id
            else:
                cred, data["api_key"] = stage_app_key(db, user.user_id, ticket.name, expiry)
            db.flush()
            ident = cred.credential_id if ticket.mode == "certificate" else cred.key_id
            db.commit()
        except (ValueError, IntegrityError) as exc:
            raise HTTPException(400, "凭证绑定失败，请检查公钥是否有效或重复") from exc
    OperationLogger.log(username, "create_cli_credential" if body.mode == "certificate"
                        else "create_app_key", {"source": "ai-agent", "id": ident})
    return JSONResponse(data, headers=NO_STORE)
