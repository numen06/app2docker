"""Durable non-secret run evidence. Tasks own queue state, runs own step history."""
from contextlib import contextmanager
from datetime import datetime, timezone
from time import monotonic
from uuid import uuid4

from backend.database import get_db_session
from backend.models import CIRun


def queued(task, cfg):
    snap = cfg["ci"]
    data = {key: snap[key] for key in ("ref", "commit", "builder", "config_sha256",
            "source_sha256", "project", "outputs", "matrix", "parent_task_id", "actor", "delivery") if key in snap}
    if snap.get("build"):
        from backend.ci_matrix import declarations
        data.update(declarations(snap["build"]))
        data["archive_mode"] = "platform"
        data["build_name"] = snap["build"].get("name")
        data["prepare"] = [s["name"] for s in snap["build"].get("prepare", [])]
    data["jobs"] = []
    return CIRun(task_id=task, team_id=cfg["team_id"], pipeline_id=cfg["pipeline_id"],
                 trigger_source=cfg["trigger_source"], run_id=snap["run_id"],
                 attempt=snap["attempt"], evidence=data)


def event(p, trigger, ref, commit, outcome, reason, original=None, delivery=None):
    if not p.get("team_id"):
        return
    data = dict(ref=ref[:256], commit=(commit or "")[:64], reason=reason[:240])
    if delivery:
        data["delivery"] = delivery
    if original:
        data["original_task_id"] = original
    with get_db_session() as db:
        db.add(CIRun(run_id=str(uuid4()), team_id=p["team_id"], pipeline_id=p["pipeline_id"],
                     trigger_source=trigger, evidence=data, outcome=outcome))
        db.commit()


def public(row):
    return dict(row.evidence, run_id=row.run_id, attempt=row.attempt)


def history(p, tasks, status, source, search):
    """Keep pre-upgrade tasks, skipped events and evidence for removed tasks visible."""
    with get_db_session() as db:
        query = db.query(CIRun).filter_by(team_id=p["team_id"], pipeline_id=p["pipeline_id"])
        if source:
            query = query.filter_by(trigger_source=source)
        by_id = {task["task_id"]: task for task in tasks}
        for row in query:
            if row.task_id in by_id:
                by_id[row.task_id]["ci"] = public(row)
            elif row.outcome or (not status and not source):
                tasks.append(dict(task_id=row.task_id, status=row.outcome or "deleted",
                                  trigger_source=row.trigger_source, triggered_at=row.triggered_at.isoformat(),
                                  ci=public(row)))

    def matches(task):
        data = task.get("ci", {})
        return (not status or task["status"] == status) and (not source or task["trigger_source"] == source) and (
            not search or search.lower() in " ".join(str(value or "") for value in
            [task.get("task_id"), data.get("delivery", {}).get("delivery_id"), *(data.get(k) for k in (
                "commit", "ref", "run_id", "actor", "parent_task_id", "original_task_id"))]).lower())
    return [task for task in tasks if matches(task)]


class Trace:
    def __init__(self, task):
        self.task = task
        self.jobs = []

    def save(self):
        with get_db_session() as db:
            row = db.query(CIRun).filter_by(task_id=self.task).one_or_none()
            if row:
                row.evidence = dict(row.evidence, jobs=self.jobs)
                db.commit()

    def mark(self, job, status, step=None, **metadata):
        if step is None:
            entry = dict(name=job, steps=[])
            self.jobs.append(entry)
        else:
            entry = dict(name=step[:128], **metadata)
            self.jobs[-1]["steps"].append(entry)
        entry["status"] = status
        if status == "running":
            entry["started_at"] = datetime.now(timezone.utc).isoformat()
        self.save()
        return entry

    @contextmanager
    def span(self, job, step=None, **metadata):
        entry = self.mark(job, "running", step, **metadata)
        start = monotonic()
        try:
            yield entry
        except BaseException:
            entry["status"] = "failure"
            raise
        else:
            if entry["status"] == "running":
                entry["status"] = "success"
        finally:
            entry["duration_ms"] = round((monotonic() - start) * 1000)
            entry["finished_at"] = datetime.now(timezone.utc).isoformat()
            self.save()
