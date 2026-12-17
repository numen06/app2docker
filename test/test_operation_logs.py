import asyncio
import json
import unittest
from unittest.mock import patch

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend import route_definitions as routes
from backend.handlers import OperationLogger
from backend.models import Base, Pipeline, Task


class LogScopeTests(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite://")
        Base.metadata.create_all(engine)
        self.addCleanup(engine.dispose)
        session = sessionmaker(bind=engine)
        self.enterContext(patch("backend.database.get_db_session", session))
        self.enterContext(patch.object(routes, "require_auth", return_value="tester"))
        self.enterContext(patch.object(routes, "resolve_team_scope_from_request", return_value="team"))
        self.admin = self.enterContext(patch("backend.auth.check_role", return_value=False))
        with session() as db:
            db.add(Pipeline(pipeline_id="pipe", name="test", git_url="test", webhook_token="test", team_id="team"))
            db.add(Task(task_id="build", task_type="build_from_source", team_id="team"))
            db.add(Task(task_id="other", task_type="build", team_id="another"))
            db.commit()

    def logs(self, system=False, auth=False):
        response = asyncio.run(routes.get_operation_logs(
            request=None, page=1, page_size=15, username=None, operation=None, team_id="team",
            auth_events=auth, system_events=system, start_date=None, end_date=None
        ))
        return json.loads(response.body)["logs"]

    def test_pipeline_owner_and_task_scope(self):
        for task in ("build", "other", "expired"):
            OperationLogger.log("tester", "pipeline_run", {"pipeline_id": "pipe", "task_id": task})
        logs = self.logs()
        self.assertEqual(len(logs), 3)
        self.assertEqual([r.get("build_task_id") for r in logs], [None, None, "build"])
        self.assertEqual(logs[0]["details"]["pipeline_name"], "test")

    def test_global_scopes(self):
        OperationLogger.log("tester", "login")
        OperationLogger.log("tester", "pipeline_update", {"pipeline_id": "old", "url": "https://name:pw@test.invalid"})
        self.assertFalse(self.logs())
        for scope in ("system", "auth"):
            with self.assertRaises(HTTPException) as error:
                self.logs(**{scope: True})
            self.assertEqual(error.exception.status_code, 403)
        self.admin.return_value = True
        self.assertEqual([r["operation"] for r in self.logs(auth=True)], ["login"])
        logs = self.logs(system=True)
        self.assertEqual([r["operation"] for r in logs], ["pipeline_update"])
        self.assertNotIn("name:pw", str(logs))
        with self.assertRaises(HTTPException) as error:
            self.logs(system=True, auth=True)
        self.assertEqual(error.exception.status_code, 400)
