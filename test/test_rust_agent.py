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
    monkeypatch.setenv("A2D_LOCAL_AGENT_RELAY_TARGETS", "ssh://172.18.0.4:22")
    env = local_agent.child_env("agent", 8000)
    assert env["AGENT_BUILTIN"] == env["AGENT_RELAY_DISCOVERY"] == "1"
    assert env["AGENT_RELAY_TARGETS"] == "ssh://172.18.0.4:22"
    assert not {"AGENT_SECRET_KEY", "A2D_CI_REPOSITORIES"} & env.keys()
    assert env["AGENT_AUTH_HEADERS"] == "1" and env["AGENT_ALLOW_DEPLOY"] == "0"
    assert env["SERVER_URL"] == "http://127.0.0.1:8000"


async def test_rust_agent_wire_protocol():
    binary = shutil.which(os.environ.get("A2D_AGENT_BIN", "app2docker-agent"))
    if not binary:
        pytest.skip("Build agent or set A2D_AGENT_BIN to run wire test")
    events = asyncio.Queue()
    connections = 0
    control = asyncio.Event()

    async def accept(ws):
        nonlocal connections
        try:
            request = getattr(ws, "request", None)
            path = request.path if request else ws.path
            headers = request.headers if request else ws.request_headers
            assert headers.get("x-app2docker-token") == "qa-local"
            if path == "/api/ws/agent-control":
                await ws.send(json.dumps({"type": "purpose", "purpose": "deploy"}))
                inventory = json.loads(await ws.recv())
                assert inventory["services"] == ["ssh://172.18.0.4:22"]
                assert not inventory["local"]
                control.set()
                await ws.wait_closed()
                return
            assert path == "/api/ws/agent"
            connections += 1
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
        env["AGENT_RELAY_TARGETS"] = "ssh://172.18.0.4:22"
        env["DOCKER_HOST"] = "unix:///tmp/no-agent-test-socket"
        process = await asyncio.create_subprocess_exec(binary, env=env)
        try:
            result = await asyncio.wait_for(events.get(), timeout=60)
            if isinstance(result, Exception):
                raise result
            assert connections == 2 and control.is_set()
        finally:
            if process.returncode is None:
                process.terminate()
            await asyncio.wait_for(process.wait(), 5)


def test_upgraded_agent_persists_metrics(monkeypatch, tmp_path):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from backend import agent_host_manager as hosts

    engine = create_engine(f"sqlite:///{tmp_path}/agent.sqlite")
    hosts.AgentHost.__table__.create(engine)
    monkeypatch.setattr(hosts, "get_db_session", sessionmaker(bind=engine))
    manager = hosts.AgentHostManager()
    try:
        key = manager.add_agent_host(name="test")["host_id"]
        manager.update_host_status(key, "online", {"cpu_percent": 12}, {"connected": False})
        manager.update_host_status(key, "online", {"agent_runtime": "rust"}, {"connected": True})
        row = manager.get_agent_host(key)
        assert row["host_info"] == {"cpu_percent": 12, "agent_runtime": "rust"}
        assert row["docker_info"] == {"connected": True}
    finally:
        engine.dispose()


def test_admin_local_summary_has_no_credentials_or_team_hosts():
    host = {"name": "本地主机", "host_type": "agent", "status": "online",
            "token": "private", "host_info": {"agent_runtime": "rust", "agent_version": "3.1.0",
                                              "deploy_enabled": False, "ip": "private"}}
    assert local_agent.admin_summary([host], is_admin=False) is None
    for field in ("team_id", "created_by"):
        assert local_agent.admin_summary([{**host, field: "other"}], is_admin=True) is None
    assert local_agent.admin_summary([host], is_admin=True) == {
        "status": "online", "last_heartbeat": None, "version": "3.1.0", "deploy_enabled": False,
    }


def test_offline_check_never_invokes_docker_or_prints_config(tmp_path):
    import subprocess

    binary = shutil.which(os.environ.get("A2D_AGENT_BIN", "app2docker-agent"))
    if not binary:
        pytest.skip("Build agent or set A2D_AGENT_BIN to run offline check")
    sentinel = tmp_path / "called"
    docker = tmp_path / "docker"
    docker.write_text("#!/bin/sh\n: > called\n")
    docker.chmod(0o700)
    messages = [
        {"deploy_config": {"deploy_mode": "docker_run", "command": "-d -e KEY=PRIVATE app:v1"},
         "registry_auth": {"username": "qa", "password": "PRIVATE", "registry": "registry.invalid"}},
        {"deploy_config": {"command": "docker run demo && echo PRIVATE"}},
        {"deploy_config": {"steps": [{"command": "-d web"}, {"command": "-d api"}]}},
    ]
    process = subprocess.run([os.path.abspath(binary), "--check-config"], cwd=tmp_path,
                             env={"PATH": str(tmp_path), "AGENT_ALLOW_DEPLOY": "1"},
                             input="".join(json.dumps(row) + "\n" for row in messages),
                             timeout=10, capture_output=True, text=True)
    assert process.returncode != 0 and not sentinel.exists()
    assert "PRIVATE" not in process.stdout + process.stderr
    assert [json.loads(line) for line in process.stdout.splitlines()] == [
        {"valid": True, "steps": 1}, {"valid": False}, {"valid": True, "steps": 2},
    ]
