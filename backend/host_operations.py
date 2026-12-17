"""Team-admin operations on paired Rust agents and their registered services."""
import uuid
from typing import Literal, Optional
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, SecretStr
from sqlalchemy.exc import IntegrityError

from backend import agent_control as control, build_workers
from backend.crypto_utils import encrypt_password
from backend.database import get_db_session
from backend.handlers import OperationLogger
from backend.host_join import current_team
from backend.host_manager import HostManager
from backend.models import AgentHost, Host, is_builtin_agent
from backend.auth import check_role
from backend.portainer_client import PortainerClient
from backend.resource_permissions import grant_creator_admin

router = APIRouter()
router.websocket("/ws/agent-control")(control.control_socket)
router.websocket("/ws/agent-service")(control.service_socket)


def _agent(db, team_id, key, *, relay_actor=None):
    agent = db.get(AgentHost, key)
    if is_builtin_agent(agent):
        # The built-in client belongs to the server, never to a team worker pool.
        if not relay_actor or not check_role(relay_actor, "admin"):
            raise HTTPException(403, "内置代理需要平台管理员权限，且不能切换用途")
        return agent
    if not agent or agent.team_id != team_id or agent.host_type != "agent":
        raise HTTPException(404, "当前团队没有此 Agent")
    return agent


def _online(agent):
    peer = control.peers.get(agent.host_id)
    if not peer or peer.team != agent.team_id or agent.status != "online":
        raise HTTPException(409, "需要在线的 Rust Agent 3.3.0 或更新版本")
    return peer


def _service(agent, address):
    if address not in _online(agent).services:
        raise HTTPException(409, "此服务已不在该 Agent 的清单中，请刷新")
    return urlsplit(address)


@router.put("/agent-ops/{agent_id}/purpose")
async def switch_purpose(request: Request, team_id: str, agent_id: str, purpose: Literal["build", "deploy"]):
    with get_db_session() as db:
        actor, _ = current_team(db, request, team_id)
        with control.role_lock, build_workers._lock:
            agent = _agent(db, team_id, agent_id)
            peer = _online(agent)
            if agent.purpose == purpose:
                return {"purpose": purpose}
            slot = build_workers._slots.get(agent_id)
            if control.is_deploying(agent_id) or (slot and slot.job):
                raise HTTPException(409, "主机正在执行任务，请等待完成后切换")
            old = agent.purpose
            agent.purpose = purpose
            agent.status = "connecting"
            db.commit()
            if slot:
                slot.ready = False
                slot.retiring = True
                slot.loop.call_soon_threadsafe(slot.wake.set)
    OperationLogger.log(actor, "host_purpose_change",
                        {"host_id": agent_id, "previous": old, "purpose": purpose}, team_id=team_id)
    try:
        await peer.send({"type": "purpose", "purpose": purpose})
    except (RuntimeError, OSError, TimeoutError):
        # The agent reads the committed role on every control reconnect.
        return {"purpose": purpose, "pending": True}
    return {"purpose": purpose}


@router.get("/agent-ops/{agent_id}/services")
def discover(request: Request, team_id: str, agent_id: str):
    with get_db_session() as db:
        actor, _ = current_team(db, request, team_id)
        agent = _agent(db, team_id, agent_id, relay_actor=actor)
        peer = _online(agent)
        entries = peer.services
        ssh = {f"ssh://{h.host}:{h.port}" for h in db.query(Host).filter_by(
            team_id=team_id, relay_agent_id=agent_id)}
        portainer = {h.portainer_url for h in db.query(AgentHost).filter_by(
            team_id=team_id, relay_agent_id=agent_id)}
        return {"services": [{"address": url, "kind": "ssh" if url.startswith("ssh:") else "portainer",
                              "local": url in peer.local_services, "joined": url in ssh or url in portainer} for url in sorted(entries)]}


class Connect(BaseModel):
    address: str = Field(max_length=150)
    username: str = Field(default="", max_length=128)
    credential: SecretStr
    endpoint_id: Optional[int] = None


@router.post("/agent-ops/{agent_id}/services")
def attach(request: Request, team_id: str, agent_id: str, body: Connect):
    with get_db_session() as db:
        actor, user_id = current_team(db, request, team_id)
        agent = _agent(db, team_id, agent_id, relay_actor=actor)
        target = _service(agent, body.address)
        prefix = agent.name[:48]
        if is_builtin_agent(agent):
            prefix += "-" + team_id[:8]
    secret = body.credential.get_secret_value()
    if not secret or len(secret) > 8192:
        raise HTTPException(400, "请填写有效凭证")
    ssh = target.scheme == "ssh"
    kind = "ssh" if ssh else "portainer"
    dest = f"{target.hostname}-{target.port}"
    name = f"{prefix}-{kind}-{dest}"
    fields = dict(host_id=str(uuid.uuid4()), name=name, team_id=team_id, created_by=user_id,
                  relay_agent_id=agent_id)
    if ssh:
        if not body.username.strip():
            raise HTTPException(400, "请填写 SSH 用户名")
        test = HostManager().test_ssh_connection(target.hostname, target.port, body.username.strip(),
                                                 password=secret, relay_agent_id=agent_id)
        if not test.get("success"):
            raise HTTPException(400, "SSH 验证失败，请核对代理连通性、账号和密码")
        record = Host(**fields, host=target.hostname, port=target.port, username=body.username.strip(),
                      password=encrypt_password(secret), docker_version=test.get("docker_version"),
                      docker_enabled=bool(test.get("docker_available")))
    else:
        try:
            client = PortainerClient(body.address, secret, 0, relay_agent_id=agent_id)
            endpoints = [{"id": int(item["Id"]), "name": item.get("Name") or str(item["Id"])}
                         for item in client._request("GET", "/endpoints", timeout=10)]
            if not endpoints:
                raise HTTPException(400, "未找到有权限的 Portainer 环境")
            with get_db_session() as db:
                saved = {r.portainer_endpoint_id for r in db.query(AgentHost).filter_by(
                    team_id=team_id, relay_agent_id=agent_id, portainer_url=body.address)}
            endpoints = [e for e in endpoints if e["id"] not in saved]
            if not endpoints:
                raise HTTPException(409, "此凭证下的所有环境均已接入")
            if (saved or len(endpoints) > 1) and not body.endpoint_id:
                return {"endpoints": endpoints}
            eid = body.endpoint_id or endpoints[0]["id"]
            if eid not in [e["id"] for e in endpoints]:
                raise HTTPException(400, "无权访问所选环境")
            client.endpoint_id = eid
            info = client.get_docker_info()
            if not info.get("ServerVersion"):
                raise ValueError("no Docker engine")
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(400, "Portainer 验证失败，请核对 API Key、证书和环境权限") from None
        finally:
            if "client" in locals():
                client.session.close()
        fields["name"] += f"-{eid}"
        record = AgentHost(**fields, host_type="portainer", portainer_url=body.address,
                           portainer_auth_mode="apiKey", portainer_api_key="enc:v1:" + encrypt_password(secret),
                           portainer_endpoint_id=eid, status="online",
                           docker_info={"version": info["ServerVersion"], "connected": True})
    with get_db_session() as db:
        actor, _ = current_team(db, request, team_id)
        _service(_agent(db, team_id, agent_id, relay_actor=actor), body.address)
        already = (db.query(Host).filter_by(team_id=team_id, relay_agent_id=agent_id, host=target.hostname, port=target.port)
                   if ssh else db.query(AgentHost).filter_by(team_id=team_id, relay_agent_id=agent_id, portainer_url=body.address,
                                                             portainer_endpoint_id=record.portainer_endpoint_id))
        if already.first() or db.query(Host).filter_by(name=record.name).first() or db.query(AgentHost).filter_by(name=record.name).first():
            raise HTTPException(409, "此主机已接入或名称重复")
        db.add(record)
        try:
            db.flush()
            if not ssh:
                grant_creator_admin(db, "agent_host", record.host_id, user_id)
            db.commit()
        except IntegrityError:
            db.rollback()
            raise HTTPException(409, "主机已存在")
    OperationLogger.log(actor, "host_service_join", {"host_id": fields["host_id"], "host_type": kind,
                        "name": fields["name"], "agent_id": agent_id}, team_id=team_id)
    return {"host_id": fields["host_id"], "name": fields["name"]}


@router.put("/agent-ops/routes/{kind}/{host_id}")
def change_route(request: Request, team_id: str, kind: Literal["ssh", "portainer"], host_id: str,
                 agent_id: str):
    with get_db_session() as db:
        actor, _ = current_team(db, request, team_id)
        host = db.get(Host if kind == "ssh" else AgentHost, host_id)
        if not host or host.team_id != team_id or (kind == "portainer" and host.host_type != kind):
            raise HTTPException(404, "主机不存在")
        if host.relay_agent_id and is_builtin_agent(db.get(AgentHost, host.relay_agent_id)):
            _agent(db, team_id, host.relay_agent_id, relay_actor=actor)
        if agent_id:
            address = f"ssh://{host.host}:{host.port}" if kind == "ssh" else host.portainer_url
            try:
                service = control.endpoint(address)
            except ValueError:
                raise HTTPException(400, "代理仅支持已登记的内网 IPv4 目标")
            _service(_agent(db, team_id, agent_id, relay_actor=actor), service)
        host.relay_agent_id = agent_id or None
        if kind == "portainer":
            host.status = "offline"
            host.docker_info = {}
        db.commit()
    OperationLogger.log(actor, "host_route_change", {"host_id": host_id, "agent_id": agent_id}, team_id=team_id)
    return {"success": True}
