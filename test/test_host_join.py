"""Exercise registration without a Docker daemon or external network."""
import json
import re
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend import host_join as join
from backend.agent_host_manager import portainer_key, enrollment_digest
from backend.crypto_utils import decrypt_password
from backend.models import Base, User, TeamMember, Host, AgentHost, HostPermission, HostJoinTicket
from backend.route_definitions import _log_details


class JoinTests(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite://")
        Base.metadata.create_all(engine)
        self.session = sessionmaker(bind=engine)
        self.addCleanup(engine.dispose)
        with self.session() as db:
            db.add(User(username="owner", user_id="u", password_hash="unused"))
            db.add(TeamMember(team_id="t", user_id="u", role="owner"))
            db.commit()
        self.req = SimpleNamespace(headers={"origin": "https://test.invalid", "authorization": "test"})
        self.enterContext(patch.object(join, "get_db_session", self.session))
        self.enterContext(patch.object(join, "require_auth", return_value="owner"))
        self.log = self.enterContext(patch.object(join.OperationLogger, "log"))
        self.enterContext(patch.object(join, "resolve_image", return_value=SimpleNamespace(
            id="sha256:" + "0" * 64, attrs={"Architecture":"amd64"})))

    def issue(self, kind, purpose="deploy"):
        data = json.loads(join.issue(self.req, "t", kind, purpose).body)
        code = re.search(r"code=([\w-]+)", data["command"])[1]
        self.assertEqual(data["ticket_id"], join.digest(code))
        return code

    def test_expiry_replacement_and_revoke(self):
        code = self.issue("agent")
        other = self.issue("agent")
        with self.assertRaises(HTTPException):
            join.install(code)
        self.assertTrue(join.revoke(self.req, join.digest(other), "t")["revoked"])
        with self.assertRaises(HTTPException):
            join.install(other)
        expired = self.issue("ssh")
        with self.session() as db:
            db.get(HostJoinTicket, join.digest(expired)).expires_at = 0
            db.commit()
        with self.assertRaises(HTTPException):
            join.install(expired)

    def test_team_admin_checked_twice(self):
        with self.assertRaises(HTTPException):
            join.issue(self.req, "other-team", "ssh")
        code = self.issue("agent")
        with self.session() as db:
            db.query(TeamMember).update({"role":"member"})
            db.commit()
        with self.assertRaises(HTTPException):
            self.issue("agent")
        with self.assertRaises(HTTPException):
            join.register(code, "example")

    def test_agent_one_use(self):
        code = self.issue("agent")
        self.assertIn("AGENT_ALLOW_DEPLOY=0", join.install(code).body.decode())
        token = join.register(code, "agent-one").body.decode()
        with self.session() as db:
            host = db.query(AgentHost).one()
            self.assertEqual(host.purpose, "deploy")
            self.assertEqual((host.team_id, host.created_by, host.token), ("t","u",enrollment_digest(token)))
            self.assertEqual(db.query(HostPermission).one().permission, "admin")
        with self.assertRaises(HTTPException):
            join.register(code, "agent-two")
        self.assertNotIn(token, str(self.log.call_args_list))
        self.assertNotIn(code, str(self.log.call_args_list))

    def test_build_purpose_is_bound_to_agent_and_ticket(self):
        for kind in ("ssh", "portainer"):
            with self.assertRaises(HTTPException):
                self.issue(kind, "build")
        code = self.issue("agent", "build")
        script = join.install(code).body.decode()
        self.assertIn("purpose=build", script)
        self.assertIn("AGENT_ALLOW_DEPLOY=0", script)
        join.register(code, "builder")
        with self.session() as db:
            self.assertEqual(db.query(AgentHost).one().purpose, "build")

    def test_ssh_and_portainer(self):
        secret = "test-credential-value"
        code = self.issue("ssh")
        with self.assertRaises(HTTPException):
            join.register(code, "ssh-test", "example.invalid", "test", "70000", secret)
        join.register(code, "ssh-test", "example.invalid", "test", "22", secret)
        code = self.issue("portainer")
        with self.assertRaises(HTTPException):
            join.download(code)
        join.register(code, "port-test", "https://test.invalid", "", "1", secret)
        with self.session() as db:
            self.assertEqual(decrypt_password(db.query(Host).one().password), secret)
            self.assertEqual(portainer_key(db.query(AgentHost).one()), secret)
        self.assertNotIn(secret, str(self.log.call_args_list))
        self.assertNotIn(secret, str(_log_details({"api_key":secret, "nested":[{"password":secret}]})))
