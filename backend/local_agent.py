"""Lifecycle of the Rust client bundled with the server."""
import asyncio
import logging
import os
import shutil

log = logging.getLogger(__name__)
# Set only for the unassigned host actually launched by this server process.
registered_id = None


def child_env(token, port):
    # Never inherit repository credentials, registry secrets or CI configuration.
    allowed = ("PATH", "HOME", "TZ", "DOCKER_HOST", "DOCKER_CONFIG", "DOCKER_TLS_VERIFY",
               "DOCKER_CERT_PATH", "SSL_CERT_FILE", "SSL_CERT_DIR")
    return {**{k: os.environ[k] for k in allowed if k in os.environ},
            "SERVER_URL": f"http://127.0.0.1:{int(port)}",
            "AGENT_TOKEN": token, "AGENT_AUTH_HEADERS": "1", "AGENT_BUILTIN": "1",
            "AGENT_RELAY_DISCOVERY": "1",
            "AGENT_RELAY_TARGETS": os.getenv("A2D_LOCAL_AGENT_RELAY_TARGETS", ""),
            "AGENT_ALLOW_DEPLOY": "1" if os.getenv("A2D_LOCAL_AGENT_ALLOW_DEPLOY") == "1" else "0"}


async def supervise(binary, env):
    while True:
        try:
            process = await asyncio.create_subprocess_exec(binary, env=env,
                                                            stdin=asyncio.subprocess.DEVNULL)
            try:
                code = await process.wait()
                log.warning("Rust Agent exited (%s), restarting in 5 seconds", code)
            except asyncio.CancelledError:
                if process.returncode is None:
                    process.terminate()
                    try:
                        await asyncio.wait_for(process.wait(), 5)
                    except asyncio.TimeoutError:
                        process.kill()
                        await process.wait()
                raise
        except OSError as exc:
            log.warning("Unable to start Rust Agent: %s", exc)
        await asyncio.sleep(5)


def admin_summary(hosts, *, is_admin):
    """Read-only status of the unassigned built-in agent, separate from team resources."""
    if not is_admin:
        return None
    for host in hosts:
        if (host.get("name") != "本地主机" or host.get("host_type") != "agent"
                or host.get("team_id") or host.get("created_by")):
            continue
        info = host.get("host_info") or {}
        if info.get("agent_runtime") != "rust":
            continue
        docker = host.get("docker_info") or {}
        summary = {
            "status": host.get("status"),
            "last_heartbeat": host.get("last_heartbeat"),
            "version": info.get("agent_version"),
            "deploy_enabled": info.get("deploy_enabled"),
        }
        # Only surface capacity and runtime facts. Never forward the raw host report.
        for key, source, allowed in (
            ("host_info", info, ("os", "arch", "cpu_count", "cpu_percent", "memory_total",
                                 "memory_percent", "disk_total", "disk_percent")),
            ("docker_info", docker, ("version", "connected", "compose_supported", "swarm_mode",
                                    "containers", "images")),
        ):
            fields = {k: source[k] for k in allowed if isinstance(source.get(k), (str, bool, int, float))}
            if fields:
                summary[key] = fields
        return summary
    return None


def start(manager, port):
    global registered_id
    registered_id = None
    if os.environ.get("A2D_LOCAL_AGENT_ENABLED") == "0":
        return None
    binary = shutil.which(os.environ.get("A2D_AGENT_BIN", "app2docker-agent"))
    if not binary:
        log.error("Rust Agent binary missing. Local host is unavailable.")
        return None
    agent = next((host for host in manager.list_agent_hosts() if host.get("name") == "本地主机"), None)
    if not agent:
        agent = manager.add_agent_host(name="本地主机", description="主程序自动注册的本地 Agent")
    if agent.get("host_type") != "agent" or agent.get("team_id") or agent.get("created_by"):
        log.error("Reserved local agent name is owned by another resource")
        return None
    token = agent.get("token")
    if not token:
        log.error("Local host has no Agent token")
        return None
    registered_id = agent["host_id"]
    return asyncio.create_task(supervise(binary, child_env(token, port)), name="local-rust-agent")
