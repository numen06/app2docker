import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from backend.inbox import inbox
from backend.models import Base, ExportTask, MessageRead, Task, TeamApprovalRequest, TeamMember, User


class InboxTests(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite://")
        Base.metadata.create_all(engine)
        self.db = Session(engine)
        self.addCleanup(self.db.close)
        perms = patch("backend.inbox.effective_menu_permissions_for_team_user",
                      return_value=["menu.team-requests", "menu.tasks"])
        self.permissions = perms.start()
        self.addCleanup(perms.stop)
        for name, role in (("a", "owner"), ("b", "member"), ("c", "member")):
            self.db.add(User(user_id=name, username=name, password_hash="unused"))
            self.db.add(TeamMember(team_id="team", user_id=name, role=role))
        self.db.add_all([
            Task(task_id="build", task_type="build", status="failed", team_id="team", created_by="b", error="private"),
            Task(task_id="other", task_type="build", status="completed", team_id="elsewhere", created_by="b"),
            Task(task_id="deploy", task_type="deploy", status="completed", team_id="team", created_by="c"),
            Task(task_id="queued", task_type="build", status="pending", team_id="team", created_by="c"),
            ExportTask(task_id="export", status="stopped", team_id="team", created_by="b"),
            TeamApprovalRequest(request_id="request", requested_by="b", team_id="team", status="pending",
                                payload={"secret": "private"}, created_at=datetime.now()-timedelta(days=10)),
        ])
        self.db.commit()

    def test_team_and_menu_scope(self):
        with self.assertRaises(HTTPException) as error:
            inbox(self.db, "a", "elsewhere")
        self.assertEqual(error.exception.status_code, 403)
        self.assertEqual(inbox(self.db, "a", "team", count_only=True), {"unread": 4})
        self.assertEqual(inbox(self.db, "c", "team")["unread"], 1)
        result = inbox(self.db, "b", "team")
        self.assertNotIn("private", str(result))
        self.assertEqual({i["resource_id"] for i in result["items"]}, {"build", "export", "request"})
        self.permissions.return_value = ["menu.team-requests"]
        self.assertEqual(inbox(self.db, "a", "team")["unread"], 1)

    def test_read_is_per_user_and_per_result(self):
        items = inbox(self.db, "b", "team")["items"]
        ids = [i["id"] for i in items] + ["unknown"]
        for _ in range(2):
            self.assertEqual(inbox(self.db, "b", "team", ids)["unread"], 0)
        self.assertEqual(self.db.query(MessageRead).count(), 3)
        self.assertEqual(inbox(self.db, "a", "team")["unread"], 4)
        row = self.db.get(TeamApprovalRequest, "request")
        row.status, row.reviewed_at = "rejected", datetime.now()
        self.db.get(Task, "build").completed_at = datetime.now()
        self.db.commit()
        self.assertEqual(inbox(self.db, "b", "team", ids)["unread"], 2)
