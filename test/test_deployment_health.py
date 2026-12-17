"""Service readiness tests without access to a Docker daemon."""
import pytest
from backend import deployment_health as health


def container(cid="one", status="running", probe="healthy", restarts=0, oneoff=False):
    return dict(Id=cid, RestartCount=restarts,
                Config={"Labels": {"com.docker.compose.service": "worker",
                                   "com.docker.compose.oneoff": str(oneoff)}},
                State=dict(Status=status, ExitCode=0, Health={"Status": probe}))


@pytest.mark.parametrize("item", [
    container(status="exited"), container(status="dead"), container(status="paused"),
    container(status="restarting"), container(restarts=1), container(probe="unhealthy"),
])
def test_service_failure_even_with_another_healthy_replica(item):
    state = health.containers_ready([container("other"), item], {"worker": 2})
    assert state["checked"] and not state["success"] and not state["pending"]


def test_counts_and_profiles():
    expected = health.expected_services("""
services:
  worker: {deploy: {replicas: 2}}
  debug: {profiles: [dev]}
  disabled: {scale: 0}
""")
    assert expected == {"worker": 2}
    assert health.containers_ready([container(), container("tmp", oneoff=True)], expected)["pending"]
    assert not health.containers_ready([container(), container()], expected)["success"]
    assert health.containers_ready([container(), container("b", probe=None)], expected)["success"]
    assert health.containers_ready([container(), container("b", probe="starting")], expected)["pending"]


def test_wait_restarts_stability_window_and_fails_closed(monkeypatch):
    clock = [0]
    monkeypatch.setattr(health.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(health.time, "sleep", lambda dt: clock.__setitem__(0, clock[0] + dt))
    ids = iter(["old", "old", "new", "new", "new", "new"])
    assert health.wait_ready(lambda: health.containers_ready([container(next(ids))]))["success"]
    assert clock[0] == 5
    assert not health.wait_ready(lambda: {"success": True, "checked": False})["success"]
    assert not health.wait_ready(lambda: 1 / 0)["checked"]
    expired = health.wait_ready(lambda: health.containers_ready([]), timeout=2)
    assert not expired["success"] and "超时" in expired["message"]


def test_ssh_checks_detached_id_only(monkeypatch):
    calls = []
    monkeypatch.setattr(health, "wait_ready", lambda f: f())
    monkeypatch.setattr(health, "ssh_containers", lambda client, ids: calls.append(ids))
    for flags in ("--rm -itd", "--name test --detach", "--network=none -d"):
        health.ssh_run(None, f"docker run {flags} demo", "a" * 64)
    assert calls == [["a" * 64]] * 3
    assert not health.ssh_run(None, "docker run -d demo", "")["success"]
    assert health.ssh_run(None, "docker run --rm demo test -d /tmp", "") is None
    assert health.ssh_project_name({"command": "--project-name=test up -d"}) == "test"
    assert health.ssh_project_name({"app_name": "My_App"}) == "my-app"


def test_ssh_compose_project_and_stack(monkeypatch):
    def read(client, *args):
        if "service" in args:
            return "qa_worker 2 completed"
        if "services" in args:
            return "qa_worker 1/2"
        if "ps" in args:
            assert args[-1] == "label=com.docker.compose.project=qa"
            return "abc"
        return '["abc","running",0,0,"unhealthy","worker","false"]'
    monkeypatch.setattr(health, "ssh_read", read)
    assert health.ssh_project(None, "qa", {"worker": 2}, True)["pending"]
    assert not health.ssh_project(None, "qa", {"worker": 1})["success"]



@pytest.mark.parametrize("state", ["rollback_completed", "rollback_started", "paused", "updating"])
def test_ssh_swarm_does_not_accept_previous_replicas(monkeypatch, state):
    def read(client, *args):
        return "qa_worker 2/2" if "services" in args else f"qa_worker 15 {state}"
    monkeypatch.setattr(health, "ssh_read", read)
    result = health.ssh_project(None, "qa", {"worker": 2}, True)
    assert not result["success"]
    assert result["pending"] == (state == "updating")
