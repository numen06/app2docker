"""Server lifecycle and protocol tests for the standalone Rust binary."""
import asyncio
import json
import os
import shutil
import pytest
import websockets
from backend import local_agent


def test_local_environment(monkeypatch):
    monkeypatch.setenv("A2D_CI_REPOSITORIES", "private")
    monkeypatch.setenv("AGENT_SECRET_KEY", "secret")
    monkeypatch.delenv("A2D_LOCAL_AGENT_ALLOW_DEPLOY", raising=False)
    env = local_agent.child_env("agent", 8000)
    assert not {"AGENT_SECRET_KEY", "A2D_CI_REPOSITORIES"} & env.keys()
    assert env["AGENT_AUTH_HEADERS"] == "1" and env["AGENT_ALLOW_DEPLOY"] == "0"
    assert env["SERVER_URL"] == "http://127.0.0.1:8000"


async def test_rust_agent_wire_protocol():
    binary = shutil.which(os.environ.get("A2D_AGENT_BIN", "app2docker-agent"))
    if not binary:
        pytest.skip("Build agent or set A2D_AGENT_BIN to run wire test")
    events = asyncio.Queue()
    connections = 0

    async def accept(ws):
        nonlocal connections
        connections += 1
        try:
            request = getattr(ws, "request", None)
            path = request.path if request else ws.path
            headers = request.headers if request else ws.request_headers
            assert path == "/api/ws/agent"
            assert headers.get("x-app2docker-token") == "qa-local"
            await ws.send(json.dumps({"type": "pending" if connections == 1 else "welcome", "host_id": "local"}))
            data = json.loads(await ws.recv())
            assert data["type"] == "host_info"
            assert data["host_info"]["agent_runtime"] == "rust"
            assert not data["host_info"]["deploy_enabled"]
            if connections == 1:
                await ws.send(json.dumps({"type": "approved", "host_id": "local"}))
                await asyncio.wait_for(ws.wait_closed(), timeout=4)
                return
            await ws.send(json.dumps({"type": "check_deploy", "check_id": "read-only", "deploy_config": {}}))
            result = json.loads(await ws.recv())
            assert result["check_id"] == "read-only" and not result["checked"]
            await ws.send(json.dumps({"type": "deploy", "task_id": "blocked", "target_name": "qa"}))
            result = json.loads(await ws.recv())
            assert result["type"] == "deploy_result" and result["task_id"] == "blocked"
            assert result["status"] == "failed" and "关闭" in result["error"]
            heartbeat = json.loads(await ws.recv())
            assert heartbeat["type"] == "heartbeat" and "docker_info" in heartbeat
            await events.put(True)
        except Exception as exc:
            await events.put(exc)

    async with websockets.serve(accept, "127.0.0.1", 0) as server:
        env = local_agent.child_env("qa-local", server.sockets[0].getsockname()[1])
        env["AGENT_ALLOW_DEPLOY"] = "0"
        env["DOCKER_HOST"] = "unix:///tmp/no-agent-test-socket"
        process = await asyncio.create_subprocess_exec(binary, env=env)
        try:
            result = await asyncio.wait_for(events.get(), timeout=60)
            if isinstance(result, Exception):
                raise result
            assert connections == 2
        finally:
            if process.returncode is None:
                process.terminate()
            await asyncio.wait_for(process.wait(), 5)
