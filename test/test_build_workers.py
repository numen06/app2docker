import asyncio
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, Mock

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend import build_workers as workers
from backend.models import AgentHost, Base, Task
from backend.deploy_executors.factory import ExecutorFactory


class WorkerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        engine = create_engine("sqlite://")
        Base.metadata.create_all(engine)
        session = sessionmaker(bind=engine)
        self.addCleanup(engine.dispose)
        self.enterContext(patch.object(workers, "get_db_session", session))
        self.enterContext(patch.object(workers, "_slots", {}))
        with session() as db:
            for name, team in (("same", "a"), ("other", "b"), ("default", "a")):
                fields = {} if name == "default" else {"purpose": "build"}
                db.add(AgentHost(host_id=name, team_id=team, host_type="agent",
                                 name=name, status="online", **fields))
            db.add(Task(task_id="work", task_type="build", team_id="a", status="running"))
            db.commit()
            self.assertEqual(db.get(AgentHost, "default").purpose, "deploy")

    async def test_team_role_and_capacity(self):
        for name, team in (("other", "b"), ("default", "a"), ("same", "a")):
            slot = workers.Slot({"team_id": team, "name": name})
            workers._slots[name] = slot
            slot.ready = True
        self.assertEqual(workers.worker_state("missing"), "offline")
        self.assertEqual(workers.worker_state("same"), "ready")
        self.assertEqual(workers._claim("work", object()), slot)
        self.assertEqual(workers.worker_state("same"), "busy")
        await asyncio.sleep(0)
        self.assertTrue(slot.wake.is_set())
        self.assertIsNone(workers._claim("work", object()))
        self.assertIsNone(workers._claim("missing", object()))
        builder = Mock()
        builder.build_image.return_value = [{"stream": "local"}]
        self.assertEqual(list(workers.scheduled_build(builder, "work", tag="image")), [{"stream": "local"}])

    async def test_push_and_multi_platform_stay_local(self):
        workers._slots["node"] = Mock()
        builder = Mock()
        builder.build_image.return_value = []
        with patch.object(workers, "_claim") as claim:
            for options in ({"platforms": ["a", "b"]}, {"push": True}, {"auth_config": {"user": "x"}}):
                list(workers.scheduled_build(builder, "work", tag="image", **options))
            claim.assert_not_called()
        self.assertEqual(builder.build_image.call_count, 3)

    def test_no_deployment_to_worker(self):
        factory = ExecutorFactory()
        factory.agent_manager = Mock()
        factory.agent_manager.list_agent_hosts.return_value = [
            {"name": "builder", "host_type": "agent", "purpose": "build"}]
        self.assertIsNone(factory.create_executor("agent", "builder"))

    def test_builtin_summary_only_shares_resource_metrics(self):
        from backend.local_agent import admin_summary
        host = {"name": "本地主机", "host_type": "agent", "token": "private",
                "host_info": {"agent_runtime": "rust", "cpu_count": 8, "ip": "private"},
                "docker_info": {"connected": True, "credentials": "private"}}
        self.assertIsNone(admin_summary([host], is_admin=False))
        result = admin_summary([host], is_admin=True)
        self.assertEqual(result["host_info"], {"cpu_count": 8})
        self.assertEqual(result["docker_info"], {"connected": True})
        self.assertNotIn("private", str(result))

    def test_context_excludes_git_and_ignored_files(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root)
            (path / ".git").mkdir()
            (path / ".git/config").write_text("test")
            (path / "Dockerfile").write_text("FROM scratch")
            (path / "secret").write_text("private")
            (path / ".dockerignore").write_text("secret\n")
            with workers._context(path, "Dockerfile") as context, tarfile.open(fileobj=context) as archive:
                self.assertNotIn(".git/config", archive.getnames())
                self.assertNotIn("secret", archive.getnames())
                self.assertIn("Dockerfile", archive.getnames())
