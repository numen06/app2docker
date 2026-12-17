"""Read only the workload state. Never report Docker credentials, environment or health logs."""
import json
import re
import shlex
import time
from collections import Counter

import yaml


def result(message, *, success=False, pending=False, checked=True):
    return dict(success=success, running=success, pending=pending, checked=checked, message=message)


def wait_ready(probe, timeout=120, stable=3):
    """Require consecutive ready observations. Never treat a missing response as success."""
    deadline = time.monotonic() + timeout
    since = None
    previous = None
    while True:
        try:
            state = probe()
        except Exception:
            return result("无法读取部署状态", checked=False)
        now = time.monotonic()
        if not state.get("checked"):
            return {**state, "success": False}
        if state.get("success"):
            current = state.get("instances")
            if since is None or previous != current:
                previous, since = current, now
            elif now - since >= stable:
                return state
        elif not state.get("pending"):
            return state
        else:
            since = None
        if now >= deadline:
            return result("等待服务就绪超时，" + state["message"])
        time.sleep(1)


def expected_services(content):
    services = yaml.safe_load(content)["services"]
    expected = {}
    for name, spec in services.items():
        if spec.get("profiles"):
            continue
        replicas = (spec.get("deploy") or {}).get("replicas", spec.get("scale", 1))
        if int(replicas) > 0:
            expected[name] = int(replicas)
    if not expected:
        raise ValueError("没有可校验的服务")
    return expected


def containers_ready(containers, expected=None):
    seen = Counter()
    ids = set()
    pending = None
    for item in containers:
        labels = (item.get("Config") or {}).get("Labels") or {}
        if str(labels.get("com.docker.compose.oneoff", "")).lower() == "true":
            continue
        service = labels.get("com.docker.compose.service") or "容器"
        if expected is not None and service not in expected:
            continue
        state = item.get("State") or {}
        status = state.get("Status")
        health = (state.get("Health") or {}).get("Status")
        if status in ("exited", "dead"):
            return result(f"{service} 已退出，退出码 {state.get('ExitCode', '未知')}")
        if status == "restarting" or item.get("RestartCount", 0):
            return result(f"{service} 启动期间发生重启")
        if status == "created" or (status == "running" and health == "starting"):
            pending = f"{service} 启动中"
        elif status != "running" or health not in (None, "healthy"):
            return result(f"{service} 健康检查失败，状态 {health or status or '未知'}")
        if not item.get("Id") or item["Id"] in ids:
            return result("容器 ID 缺失或重复", checked=False)
        seen[service] += 1
        ids.add(item["Id"])
    for name, count in (expected or {}).items():
        if seen[name] < count:
            return result(f"服务 {name} 副本不足 {seen[name]}/{count}", pending=True)
    if not ids or pending:
        return result(pending or "未找到部署容器", pending=True)
    return dict(result(f"{len(ids)} 个容器已就绪", success=True), instances=sorted(ids))


def ssh_read(client, *args):
    _, stdout, _ = client.exec_command(shlex.join(args), timeout=10)
    text = stdout.read().decode().strip()
    if stdout.channel.recv_exit_status():
        raise RuntimeError("远程 Docker 查询失败")
    return text


def ssh_containers(client, ids, expected=None):
    if not ids:
        return result("未找到部署容器", pending=True)
    if not all(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", value) for value in ids):
        return result("无效的目标容器", checked=False)
    fmt = ('[{{json .Id}},{{json .State.Status}},{{.State.ExitCode}},{{.RestartCount}},'
           '{{with (index .State "Health")}}{{json .Status}}{{else}}null{{end}},'
           '{{json (index .Config.Labels "com.docker.compose.service")}},'
           '{{json (index .Config.Labels "com.docker.compose.oneoff")}}]')
    lines = ssh_read(client, "docker", "container", "inspect", "--format", fmt, *ids)
    items = []
    for line in lines.splitlines():
        cid, status, code, restarts, health, service, oneoff = json.loads(line)
        items.append(dict(Id=cid, RestartCount=restarts,
                          State=dict(Status=status, ExitCode=code, Health=dict(Status=health)),
                          Config=dict(Labels={"com.docker.compose.service": service,
                                              "com.docker.compose.oneoff": oneoff})))
    if len(items) != len(ids):
        return result("容器状态不完整", checked=False)
    return containers_ready(items, expected)


def ssh_project(client, project, expected, swarm=False):
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", project):
        return result("无效的项目名称", checked=False)
    if swarm:
        lines = ssh_read(client, "docker", "stack", "services", project,
                         "--format", "{{.Name}} {{.Replicas}}")
        ready = set()
        names = []
        for line in lines.splitlines():
            name, replicas, *_ = line.split()
            service = name.removeprefix(project + "_")
            if not name.startswith(project + "_") or service not in expected:
                continue
            names.append(name)
            actual, desired = map(int, replicas.split("/"))
            if actual == desired and actual >= expected.get(service, 1):
                ready.add(service)
        if names:
            updates = ssh_read(
                client, "docker", "service", "inspect", "--format",
                "{{.Spec.Name}} {{.Version.Index}} {{if .UpdateStatus}}{{.UpdateStatus.State}}{{else}}new{{end}}",
                *sorted(names),
            )
            complete = set()
            for line in updates.splitlines():
                name, _, state = line.split()
                if state == "updating":
                    continue
                if state not in ("new", "completed"):
                    return result(f"{name} 更新未成功，状态 {state}")
                complete.add(name.removeprefix(project + "_"))
            if set(expected) <= ready & complete:
                return dict(result("Stack 服务副本均已就绪", success=True),
                            instances=sorted(updates.splitlines()))
        return result("Stack 服务副本尚未就绪", pending=True)
    ids = ssh_read(client, "docker", "ps", "-aq", "--no-trunc", "--filter",
                   "label=com.docker.compose.project=" + project).splitlines()
    return ssh_containers(client, ids, expected)


def detached(args):
    # Stop parsing at the image. A foreground program may have its own -d option.
    switches = {
        "--rm", "--init", "--read-only", "--privileged", "--interactive", "--tty",
        "--publish-all", "--no-healthcheck", "--sig-proxy", "--oom-kill-disable",
        "--disable-content-trust", "--use-api-socket", "--quiet", "-q",
    }
    options = iter(args)
    enabled = False
    for token in options:
        flag, sep, value = token.partition("=")
        if not flag.startswith("-") or flag == "--":
            break
        if flag == "--detach" or re.fullmatch("-[itP]*d[itP]*", flag):
            enabled = value not in ("false", "0")
        elif not sep and flag not in switches and not re.fullmatch("-[itP]+", flag):
            if flag.startswith("--") or len(flag) == 2:
                next(options, None)
    return enabled


def ssh_run(client, command, output):
    args = shlex.split(command.replace("\\\n", " "))
    if (args[:2] == ["docker", "compose"] or args[:1] == ["docker-compose"]) and "up" in args:
        prefix = args[:args.index("up")]
        config = ssh_read(client, *prefix, "config", "--format", "json")
        project = json.loads(config)["name"]
        services = expected_services(config)
        return wait_ready(lambda: ssh_project(client, project, services))
    if args[:2] != ["docker", "run"]:
        return None
    if not detached(args[2:]):
        return None  # Foreground jobs use their own exit code.
    cid = output.strip()
    if not re.fullmatch("[a-f0-9]{64}", cid):
        return result("未获得新容器 ID", checked=False)
    return wait_ready(lambda: ssh_containers(client, [cid]))


def option(args, *names):
    for i, part in enumerate(args):
        key, sep, value = part.partition("=")
        if key in names:
            return value if sep else args[i + 1]
    return None


def ssh_project_name(config):
    name = config.get("app_name") or config.get("stack_name") or "app"
    if config.get("compose_mode") != "docker-stack":
        explicit = option(shlex.split(config.get("command") or ""), "-p", "--project-name")
        if explicit:
            return explicit
    return re.sub(r"[^a-z0-9-]", "-", name.lower())
