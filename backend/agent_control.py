"""Control plane for enrolled and bundled Rust agents. No externally listening proxy."""
import asyncio
import ipaddress
import secrets
import socket
import threading
from contextlib import contextmanager
from urllib.parse import urlsplit

import requests
import urllib3
from fastapi import WebSocket, WebSocketDisconnect

from backend.database import get_db_session
from backend.models import AgentHost

peers = {}
_pending = {}
_busy = {}
role_lock = threading.RLock()


@contextmanager
def deploying(host_id):
    with role_lock:
        with get_db_session() as db:
            host = db.get(AgentHost, host_id)
            if host and host.purpose != "deploy":
                raise ValueError("构建节点不能执行部署")
        _busy[host_id] = _busy.get(host_id, 0) + 1
    try:
        yield
    finally:
        with role_lock:
            _busy[host_id] -= 1
            if not _busy[host_id]:
                del _busy[host_id]


def is_deploying(key):
    return key in _busy


def endpoint(address):
    url = urlsplit(address)
    if url.scheme not in ("ssh", "http", "https") or url.username is not None or url.query or url.fragment or url.path not in ("", "/") or url.port == 0:
        raise ValueError("无效的内网服务")
    ip = ipaddress.IPv4Address(url.hostname)
    if not any(ip in ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")):
        raise ValueError("仅支持内网 IPv4 服务")
    port = url.port or {"ssh": 22, "http": 80, "https": 443}[url.scheme]
    return f"{url.scheme}://{ip}:{port}"


class Peer:
    def __init__(self, ws, host):
        self.ws = ws
        self.key = host["host_id"]
        self.team = host["team_id"]
        self.loop = asyncio.get_running_loop()
        self.services = frozenset()
        self.local_services = frozenset()
        self.sending = asyncio.Lock()

    async def send(self, message):
        async with self.sending:
            await asyncio.wait_for(self.ws.send_json(message), 5)


def _identity(ws):
    from backend.agent_host_manager import AgentHostManager
    token = ws.headers.get("x-app2docker-token", "")
    if not token.startswith("join_"):
        from backend import local_agent
        if not local_agent.registered_id or not ws.client or ws.client.host != "127.0.0.1":
            return None
        host = AgentHostManager().get_agent_host_by_token(token)
        if (host and host["host_id"] == local_agent.registered_id and not host["team_id"]
                and not host["created_by"] and host["host_type"] == "agent"
                and host["name"] == "本地主机" and host["purpose"] == "deploy"):
            return host
        return None
    else:
        host = AgentHostManager().get_agent_host_by_token(token)
        if host and host["team_id"] and host["host_type"] == "agent":
            return host


async def control_socket(ws: WebSocket):
    host = _identity(ws)
    if not host or host["host_id"] in peers:
        await ws.close(code=1008)
        return
    peer = Peer(ws, host)
    peers[peer.key] = peer
    try:
        await ws.accept()
        await peer.send({"type": "purpose", "purpose": host["purpose"]})
        while True:
            message = await asyncio.wait_for(ws.receive_json(), 65)
            entries = message["services"]
            if not isinstance(entries, list) or len(entries) > 64 or not _identity(ws):
                break
            local = message.get("local", [])
            if not isinstance(local, list) or len(local) > 64:
                break
            peer.services = frozenset(endpoint(item) for item in entries)
            peer.local_services = peer.services.intersection(local)
    except (WebSocketDisconnect, asyncio.TimeoutError, KeyError, TypeError, ValueError):
        pass
    finally:
        peers.pop(peer.key, None)
        try:
            await ws.close()
        except RuntimeError:
            pass


async def _connect(peer, service):
    key = secrets.token_urlsafe(32)
    ready = peer.loop.create_future()
    _pending[key] = peer, service, ready
    try:
        await peer.send({"type": "service", "service": service, "ticket": key})
        return await asyncio.wait_for(ready, 10)
    finally:
        _pending.pop(key, None)


async def service_socket(ws: WebSocket):
    host = _identity(ws)
    key = ws.headers.get("x-app2docker-request", "")
    entry = _pending.get(key)
    if not host or not entry or entry[0] is not peers.get(host["host_id"]) or entry[1] not in entry[0].services:
        await ws.close(code=1008)
        return
    peer, _, ready = _pending.pop(key)
    await ws.accept()
    remote = None
    tasks = []
    try:
        if await asyncio.wait_for(ws.receive_text(), 9) != "connected" or ready.done():
            return
        local, remote = socket.socketpair()
        remote.setblocking(False)
        ready.set_result(local)

        async def write():
            while chunk := await peer.loop.sock_recv(remote, 65536):
                await ws.send_bytes(chunk)

        async def read():
            while chunk := await ws.receive_bytes():
                await peer.loop.sock_sendall(remote, chunk)

        tasks = [asyncio.create_task(write()), asyncio.create_task(read())]
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    except (WebSocketDisconnect, asyncio.TimeoutError, OSError):
        pass
    finally:
        if not ready.done():
            ready.set_exception(ConnectionError("代理未能连接服务"))
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if remote is not None:
            remote.close()
        try:
            await ws.close()
        except RuntimeError:
            pass


def service_socket_for(agent_id, address):
    if not agent_id:
        return None
    peer = peers.get(agent_id)
    service = endpoint(address)
    if not peer or service not in peer.services:
        raise ConnectionError("代理离线或目标未在该 Agent 的服务清单内")
    if getattr(peer.loop, "_thread_id", None) == threading.get_ident():
        raise RuntimeError("代理连接必须由工作线程发起")
    future = asyncio.run_coroutine_threadsafe(_connect(peer, service), peer.loop)
    try:
        return future.result(timeout=13)
    except Exception as exc:
        future.cancel()
        raise ConnectionError("Agent 无法连接已登记的内网服务") from exc


def portainer_session(agent_id, address):
    session = requests.Session()
    if not agent_id:
        return session
    service = endpoint(address)
    if not service.startswith(("http://", "https://")):
        raise ValueError("需要 Portainer 服务")

    class RelayConnection:
        def _new_conn(self):
            stream = service_socket_for(agent_id, service)
            stream.settimeout(self.timeout)
            return stream

    class HTTP(RelayConnection, urllib3.connection.HTTPConnection):
        pass

    class HTTPS(RelayConnection, urllib3.connection.HTTPSConnection):
        pass

    class Pool(urllib3.HTTPConnectionPool):
        ConnectionCls = HTTP

    class TLSPool(urllib3.HTTPSConnectionPool):
        ConnectionCls = HTTPS

    class Adapter(requests.adapters.HTTPAdapter):
        def init_poolmanager(self, *args, **kwargs):
            super().init_poolmanager(*args, **kwargs)
            self.poolmanager.pool_classes_by_scheme = {"http": Pool, "https": TLSPool}

        def send(self, request, **kwargs):
            parsed = urlsplit(request.url)
            if endpoint(f"{parsed.scheme}://{parsed.netloc}") != service:
                raise ConnectionError("不允许跨目标转发")
            return super().send(request, **kwargs)

    session.trust_env = False
    session.max_redirects = 0
    session.mount("http://", Adapter())
    session.mount("https://", Adapter())
    return session
