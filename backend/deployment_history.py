"""Merge live deployments with minimal audit evidence, without reviving expired tasks."""
from backend.models import OperationLog, Task
from backend.team_scope import task_belongs_to_team


def archive_deployment(db, task, team_id):
    """Keep only the outcome and identities when automatic retention removes logs."""
    db.add(OperationLog(
        action="deploy_task_archived", username="system", team_id=team_id,
        details={"config_id": task.deploy_config_id, "task_id": task.task_id,
                 "created_by": task.created_by, "status": task.status,
                 "created_at": task.created_at.isoformat()},
    ))


def deployment_history(db, config, user_id, role, page, page_size):
    admin = role in ("owner", "admin")
    tasks = db.query(Task).filter_by(task_type="deploy", deploy_config_id=config.config_id).all()
    live_ids = {t.task_id for t in tasks}
    rows = {}
    for task in tasks:
        if (admin or task.created_by == user_id) and task_belongs_to_team(db, task, config.team_id):
            rows[task.task_id] = dict(task_id=task.task_id, status=task.status,
                                      created_at=task.created_at.isoformat(), source="task")

    # Older trigger records have no team or owner. Only team administrators can
    # see these, and only after the caller verified ownership of the exact config.
    events = db.query(OperationLog).filter(
        OperationLog.action.in_(("deploy_task_execute", "deploy_task_archived")),
        OperationLog.details["config_id"].as_string() == config.config_id,
        (OperationLog.team_id == config.team_id) | OperationLog.team_id.is_(None),
    ).order_by(OperationLog.id)
    for event in events:
        data = event.details
        tid = data.get("task_id")
        if not isinstance(tid, str) or not tid or tid in live_ids:
            continue
        archived = event.action == "deploy_task_archived"
        if not admin and (not archived or not event.team_id or data.get("created_by") != user_id):
            continue
        if archived:
            rows[tid] = dict(task_id=tid, status=data["status"], created_at=data["created_at"],
                             source="archive")
        elif tid not in rows:
            rows[tid] = dict(task_id=tid, status="unknown", created_at=event.timestamp.isoformat(),
                             source="trigger")

    entries = sorted(rows.values(), key=lambda r: (r["created_at"], r["task_id"]), reverse=True)
    offset = (page - 1) * page_size
    count = max(config.execution_count or 0, len(entries)) if admin else len(entries)
    return dict(tasks=entries[offset:offset + page_size], total=len(entries), execution_count=count,
                summary_only=count - len(entries), restricted=not admin,
                last_executed_at=config.last_executed_at.isoformat()
                if admin and config.last_executed_at else None)
