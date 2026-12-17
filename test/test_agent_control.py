import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend import agent_control as control, host_operations as ops
from backend.models import AgentHost, Base, Host, relay_agent_name


class AgentControlTests(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite://")
        Base.metadata.create_all(engine)
        self.session = sessionmaker(bind=engine)
        self.addCleanup(engine.dispose)
        with self.session() as db:
            db.add(AgentHost(host_id="a", name="relay", host_type="agent", team_id="t",
                             purpose="deploy", status="online", token="dummy"))
            db.commit()
        self.enterContext(patch.object(ops, "get_db_session", self.session))
        self.enterContext(patch.object(control, "get_db_session", self.session))
        self.enterContext(patch.object(ops, "current_team", return_value=("owner", "u")))
        self.enterContext(patch.object(ops.OperationLogger, "log"))
        self.local = "https://172.18.0.2:9443"
        self.ssh = "ssh://172.18.0.3:22"
        self.peer = SimpleNamespace(team="t", services={self.local, self.ssh},
                                    local_services={self.local}, send=AsyncMock())
        self.enterContext(patch.dict(control.peers, {"a": self.peer}))
        self.enterContext(patch.dict(ops.build_workers._slots, {}, clear=True))

    def test_builtin_relay_requires_both_admin_roles_and_denies_switch(self):
        with self.session() as db:
            node = db.get(AgentHost, "a")
            node.team_id = None
            node.name = "本地主机"
            db.commit()
        self.peer.team = None
        with patch.object(ops, "check_role", return_value=False):
            with self.assertRaises(HTTPException) as denied:
                ops.discover(None, "t", "a")
            self.assertEqual(denied.exception.status_code, 403)
        with patch.object(ops, "check_role", return_value=True):
            with patch.object(ops, "current_team", side_effect=HTTPException(403)):
                with self.assertRaises(HTTPException):
                    ops.discover(None, "t", "a")
            self.assertEqual(len(ops.discover(None, "t", "a")["services"]), 2)
            with self.assertRaises(HTTPException):
                asyncio.run(ops.switch_purpose(None, "t", "a", "build"))
            self.peer.send.assert_not_awaited()
            with self.session() as db:
                ssh = Host(host_id="s", name="ssh", host="172.18.0.3", port=22, username="test", team_id="t")
                db.add(ssh)
                db.commit()
            ops.change_route(None, "t", "ssh", "s", "a")
            with self.session() as db:
                self.assertEqual(relay_agent_name(db.get(Host, "s")), "内置 Agent")
            self.assertFalse(any(i["joined"] for i in ops.discover(None, "other", "a")["services"]))

    def test_only_supervised_loopback_identity(self):
        from backend import local_agent
        from backend.agent_host_manager import AgentHostManager
        host = dict(host_id="a", name="本地主机", team_id=None, created_by=None, host_type="agent", purpose="deploy")
        ws = SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"), headers={"x-app2docker-token": "legacy"})
        with patch.object(local_agent, "registered_id", "a"), patch.object(
                AgentHostManager, "get_agent_host_by_token", return_value=host):
            self.assertEqual(control._identity(ws), host)
            ws.client.host = "172.18.0.2"
            self.assertIsNone(control._identity(ws))
            ws.client.host = "127.0.0.1"
            host["team_id"] = "t"
            self.assertIsNone(control._identity(ws))
            host.update(team_id=None, host_id="other")
            self.assertIsNone(control._identity(ws))

    def test_private_only(self):
        self.assertEqual(control.endpoint("ssh://172.18.0.3"), self.ssh)
        for target in ["https://8.8.8.8", "http://169.254.169.254", "ssh://127.0.0.1",
                       "file:///tmp/test", "http://user@10.0.0.1", "https://10.0.0.1/test",
                       "http://10.0.0.1:0", "https://localhost", "http://10.0.0.1?q=1"]:
            with self.subTest(target=target), self.assertRaises(ValueError):
                control.endpoint(target)

    def test_no_fallback(self):
        for key, addr in [("missing", self.local), ("a", "http://172.18.0.4:9000")]:
            with self.assertRaises(ConnectionError):
                control.service_socket_for(key, addr)
        with control.portainer_session("a", self.local) as client:
            with self.assertRaises(ConnectionError):
                client.get("https://172.18.0.6:9443/api/status")

    def test_only_agent_inventory_same_team(self):
        with self.assertRaises(HTTPException):
            ops.discover(None, "other", "a")
        with self.assertRaises(HTTPException):
            ops.attach(None, "t", "a", ops.Connect(address="ssh://172.18.0.5:22", credential="x"))
        items = ops.discover(None, "t", "a")["services"]
        self.assertEqual([i["address"] for i in items if i["local"]], [self.local])
        self.assertFalse(any(i["joined"] for i in items))
        with self.session() as db:
            db.add(Host(host_id="s", name="ssh", host="172.18.0.3", port=22, username="test", team_id="t"))
            db.commit()
        ops.change_route(None, "t", "ssh", "s", "a")
        self.assertTrue(any(i["joined"] for i in ops.discover(None, "t", "a")["services"]))
        with self.session() as db:
            agent = db.get(AgentHost, "a")
            ssh = db.get(Host, "s")
            portainer = AgentHost(host_id="p", name="portainer", team_id="t", host_type="portainer",
                                  relay_agent_id="a", portainer_url=self.local, portainer_endpoint_id=1)
            db.add(portainer)
            db.commit()
            self.assertEqual(relay_agent_name(ssh), "relay")
            agent.name = "new name"
            self.assertEqual(relay_agent_name(ssh), relay_agent_name(portainer))
            self.assertEqual(relay_agent_name(portainer), "new name")
            db.commit()
        self.assertTrue(all(i["joined"] for i in ops.discover(None, "t", "a")["services"]))
        ops.change_route(None, "t", "ssh", "s", "")
        self.assertEqual([i["address"] for i in ops.discover(None, "t", "a")["services"] if i["joined"]], [self.local])

    def test_switch_guards_and_persistence(self):
        def change():
            return asyncio.run(ops.switch_purpose(None, "t", "a", "build"))
        with control.deploying("a"), self.assertRaises(HTTPException) as busy:
            change()
        self.assertEqual(busy.exception.status_code, 409)
        with patch.dict(ops.build_workers._slots, {"a": SimpleNamespace(job=object())}):
            with self.assertRaises(HTTPException):
                change()
        self.peer.send.assert_not_awaited()
        self.assertEqual(change()["purpose"], "build")
        self.peer.send.assert_awaited_once_with({"type": "purpose", "purpose": "build"})
        with self.session() as db:
            host = db.get(AgentHost, "a")
            self.assertEqual((host.purpose, host.status, host.token), ("build", "connecting", "dummy"))
        with self.assertRaises(ValueError), control.deploying("a"):
            self.fail("build worker must not deploy")
