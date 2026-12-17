"""Current task results and team approvals, scoped to the authenticated team member."""
from datetime import datetime, timedelta
from hashlib import sha256

from sqlalchemy import func, or_
from sqlalchemy.dialects.sqlite import insert

from backend.models import ExportTask, MessageRead, Task, TeamApprovalRequest
from backend.team_permissions import (
    effective_menu_permissions_for_team_user,
    get_user_id_by_username,
    require_team_member,
)


def _message(kind, resource_id, title, status, when):
    timestamp = when.isoformat()
    # A retry or approval transition must not inherit the previous result's receipt.
    key = f"{kind}/{resource_id}/{status}/{timestamp}"
    return dict(id=sha256(key.encode()).hexdigest(), kind=kind, resource_id=resource_id,
                title=title or resource_id[:8], status=status, time=timestamp)


def _recent(db, team_id, user_id, admin, permissions):
    cutoff = datetime.now() - timedelta(days=7)
    items = []
    if "menu.tasks" in permissions or "menu.pipeline" in permissions:
        for model in (Task, ExportTask):
            if model is ExportTask and "menu.tasks" not in permissions:
                continue
            when = func.coalesce(model.completed_at, model.created_at)
            query = db.query(model.task_id, model.task_type, model.image, model.tag,
                             model.status, when.label("time")).filter(
                model.team_id == team_id, when >= cutoff,
                model.status.in_(("completed", "failed", "stopped")),
            )
            if not admin:
                query = query.filter(model.created_by == user_id)
            if "menu.tasks" not in permissions:
                query = query.filter(model.task_type != "deploy", model.pipeline_id.isnot(None))
            for row in query.order_by(when.desc(), model.task_id).limit(100):
                kind = "export" if model is ExportTask else "deploy" if row.task_type == "deploy" else "build"
                title = ":".join(value for value in (row.image, row.tag) if value)
                items.append(_message(kind, row.task_id, title, row.status, row.time))
    items.sort(key=lambda item: item["time"], reverse=True)
    items = items[:100]

    if "menu.team-requests" in permissions:
        approval = TeamApprovalRequest
        when = func.coalesce(approval.completed_at, approval.reviewed_at, approval.created_at)
        query = db.query(approval.request_id, approval.title, approval.status,
                         when.label("time")).filter(
            approval.team_id == team_id, or_(approval.status == "pending", when >= cutoff),
        )
        if not admin:
            query = query.filter(approval.requested_by == user_id)
        for row in query.order_by(when.desc(), approval.request_id).limit(100):
            items.append(_message("approval", row.request_id, row.title, row.status, row.time))
    return sorted(items, key=lambda item: item["time"], reverse=True)


def inbox(db, username, team_id, mark=None, count_only=False):
    user_id = get_user_id_by_username(db, username)
    member = require_team_member(db, team_id, user_id)
    permissions = effective_menu_permissions_for_team_user(username, member.role)
    items = _recent(db, team_id, user_id, member.role in ("owner", "admin"), permissions)
    ids = {item["id"] for item in items}
    # Intersect the displayed snapshot with current access, even for "mark all".
    selected = ids.intersection(mark or ())
    if selected:
        db.execute(insert(MessageRead).on_conflict_do_nothing(), [
            dict(team_id=team_id, user_id=user_id, message_id=key) for key in selected
        ])
        db.commit()
    seen = {key for key, in db.query(MessageRead.message_id).filter(
        MessageRead.team_id == team_id, MessageRead.user_id == user_id, MessageRead.message_id.in_(ids)
    )} if ids else set()
    result = {"unread": len(ids - seen)}
    if not count_only:
        result["items"] = [dict(item, read=item["id"] in seen) for item in items]
    return result
