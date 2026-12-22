"""Pipeline-scoped file CI endpoints, included by route_definitions."""
import asyncio
import hashlib
import hmac
import json
import re
import tempfile

from fastapi import HTTPException
from fastapi.responses import FileResponse, JSONResponse
from starlette.background import BackgroundTask

from backend import ci_runner, ci_trace
from backend.ci_workflow import NotTriggered, describe_plan
from backend.file_artifacts import FileArtifacts
from backend.pipeline_manager import PipelineManager


def pipeline_for(request, pipeline_id, permission):
    from backend.database import get_db_session
    from backend.route_definitions import _resolve_user_id, require_resource_permission
    user = _resolve_user_id(request)
    with get_db_session() as db:
        require_resource_permission(db, user, "pipeline", pipeline_id, permission)
    p = PipelineManager().get_pipeline(pipeline_id)
    if not p or not p.get("team_id"):
        raise HTTPException(404, "流水线不存在或没有团队")
    return p


def access(p):
    return FileArtifacts(ci_runner.scope(p["team_id"], p["pipeline_id"]) / "artifacts")


def owned(p, record):
    return record.get("team_id") == p["team_id"] and record.get("pipeline_id") == p["pipeline_id"]


def artifacts(request, pipeline_id):
    p = pipeline_for(request, pipeline_id, "view")
    try:
        return [item for item in access(p).list() if owned(p, item)]
    except (OSError, ValueError):
        raise HTTPException(409, "制品索引损坏")


def verify(request, pipeline_id, key):
    p = pipeline_for(request, pipeline_id, "view")
    store = access(p)
    try:
        if not owned(p, store.get(key)):
            raise HTTPException(404, "未找到制品")
        record = store.verify(key)
        return JSONResponse({"id": key, "verified": True, "files": len(record["files"]),
                             "publishable": False}, headers={"Cache-Control": "private, no-store"})
    except FileNotFoundError:
        raise HTTPException(404, "未找到制品或文件")
    except (OSError, KeyError, ValueError):
        raise HTTPException(409, "制品完整性校验失败")


def history_fields(task):
    # Never expose the runner plan, environment or repository credentials in history.
    ci = (task.get("task_config") or {}).get("ci")
    if not isinstance(ci, dict):
        return {}
    return {"ci": {key: ci[key] for key in ("ref", "commit", "project", "config_sha256")
                   if isinstance(ci.get(key), str)}}


def download(request, pipeline_id, key, file=None):
    p = pipeline_for(request, pipeline_id, "view")
    store = access(p)
    tmp = tempfile.TemporaryDirectory()
    try:
        record = store.get(key)
        if not owned(p, record) or (file and file not in record["files"]):
            raise HTTPException(404, "未找到制品")
        prefix = record["project"]
        if record.get("platform") and (record.get("outputs") or record.get("matrix")):
            prefix += f"-{record['version']}-{record['platform']}"
        name = file.rsplit("/", 1)[-1] if file else f"{prefix}-{key[:12]}.tar"
        path = tmp.name + "/output"
        with open(path, "wb") as out:
            if file:
                store.download(key, file, out)
            else:
                store.export(key, out)
        response = FileResponse(path, filename=name, media_type="application/octet-stream",
                                headers={"Cache-Control": "private, no-store"},
                                background=BackgroundTask(tmp.cleanup))
        return response
    except (FileNotFoundError, KeyError):
        tmp.cleanup()
        raise HTTPException(404, "未找到制品")
    except (OSError, ValueError):
        tmp.cleanup()
        raise HTTPException(409, "制品校验失败，已阻止下载")
    except Exception:
        tmp.cleanup()
        raise


def preview(request, pipeline_id):
    p = pipeline_for(request, pipeline_id, "run")
    try:
        cfg = ci_runner.config(p, "manual", p["branch"], "branch")
        snap = ci_runner.prepare(cfg, preview=True)
        plan = snap.pop("plan", {})
        snap.pop("build", None)
        snap["jobs"] = describe_plan(plan) if plan else []
        return snap
    except (ValueError, OSError) as exc:
        raise HTTPException(422, str(exc))


async def dispatch(p, branch, kind, trigger, commit=None, actor=None, delivery=None, cache_off=False):
    from backend.handlers import BuildManager
    ref = ("refs/tags/" if kind == "tag" else "refs/heads/") + (branch or "")
    try:
        cfg = ci_runner.config(p, trigger, branch, kind, commit)
        cfg["cache_off"] = cache_off
        if delivery:
            cfg["delivery"] = delivery
        task = await asyncio.to_thread(BuildManager()._trigger_task_from_config, cfg, actor=actor)
        return JSONResponse(dict(task_id=task, pipeline=p["name"], branch=branch, status="queued",
                                 message="文件构建已提交"))
    except NotTriggered as exc:
        await asyncio.to_thread(ci_trace.event, p, trigger, ref, commit, "skipped", str(exc), None, delivery)
        if trigger == "webhook":
            return JSONResponse(dict(ignored=True, message=str(exc)))
        raise HTTPException(422, str(exc))
    except (ValueError, OSError) as exc:
        await asyncio.to_thread(ci_trace.event, p, trigger, ref, commit, "rejected",
                                "提交、仓库授权或配置预检失败", None, delivery)
        raise HTTPException(422, str(exc))


async def webhook(p, body, headers, manager):
    secret = p.get("webhook_secret")
    if not secret:
        raise HTTPException(403, "文件构建未启用受信任的 Webhook")
    github = headers.get("x-github-event")
    gitee = headers.get("x-gitee-event")
    codeup = headers.get("x-codeup-event") or headers.get("codeup-event")
    if (github or gitee) and (codeup or headers.get("x-gitlab-event") or (github and gitee)):
        raise HTTPException(400, "Webhook 来源不明确")
    if gitee:
        # The password-mode token is scoped to this workflow. Never log the headers.
        verified = (p.get("project_type") == ci_runner.ACTIONS and
                    hmac.compare_digest(secret.encode(), headers.get("x-gitee-token", "").encode()))
    elif github or "x-hub-signature-256" in headers:
        signature = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
        verified = hmac.compare_digest(signature.encode(), headers.get("x-hub-signature-256", "").encode())
    else:
        verified = any(hmac.compare_digest(secret.encode(), headers.get(key, "").encode())
                       for key in ("x-gitlab-token", "x-codeup-token"))
    if not verified:
        raise HTTPException(403, "Webhook 签名不匹配")
    if github == "ping" or (gitee and headers.get("x-gitee-ping", "").lower() == "true"):
        return JSONResponse(dict(ignored=True, status="ok"))
    if (github and github != "push") or (gitee and gitee not in ("Push Hook", "Tag Push Hook", "push")):
        return JSONResponse(dict(ignored=True))
    try:
        payload = json.loads(body)
        ref, commit = payload["ref"], payload["after"]
        if not isinstance(ref, str) or not isinstance(commit, str):
            raise ValueError()
    except (KeyError, TypeError, ValueError):
        raise HTTPException(400, "需要 Push 的 ref 和 after")
    event = (github or gitee or headers.get("x-gitlab-event")
             or codeup or payload.get("object_kind"))
    delivery = {}
    if codeup:
        delivery["platform"] = "Codeup"
        delivery_id = headers.get("x-codeup-delivery", "")
        if re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", delivery_id):
            delivery["delivery_id"] = delivery_id
    elif github or gitee:
        source = "github" if github else "gitee"
        delivery_id = headers.get(f"x-{source}-delivery", "")
        if re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", delivery_id):
            delivery.update(platform="GitHub" if github else "Gitee", delivery_id=delivery_id)
    if (event not in ("push", "Push Hook", "Tag Push Hook", "tag_push") or commit == "0"*40
            or not re.fullmatch("refs/(heads|tags)/.+", ref)):
        return JSONResponse(dict(ignored=True))
    kind = "tag" if ref.startswith("refs/tags/") else "branch"
    if kind == "tag" and not p.get("tag_build_enabled"):
        await asyncio.to_thread(ci_trace.event, p, "webhook", ref, commit, "skipped", "未启用标签构建", None, delivery)
        return JSONResponse(dict(ignored=True))
    key = hashlib.sha256(json.dumps([p["pipeline_id"], ref, commit]).encode()).hexdigest()
    result = manager.reserve_webhook_delivery(key, p["pipeline_id"], event="push", ref=ref,
                                              commit_sha=commit, keep_completed=True, **delivery)
    if result.get("error"):
        raise HTTPException(503, "无法登记推送，请稍后重试")
    if result.get("duplicate"):
        await asyncio.to_thread(ci_trace.event, p, "webhook", ref, commit, "duplicate",
                                "同一引用和提交已接收", result.get("task_id"), delivery)
        return JSONResponse(dict(status="duplicate", task_id=result.get("task_id")))
    try:
        response = await dispatch(p, ref.split("/", 2)[2], kind, "webhook", commit, delivery=delivery)
    except Exception:
        manager.release_webhook_delivery(key)
        raise
    task_id = json.loads(response.body).get("task_id")
    if task_id:
        manager.complete_webhook_delivery(key, task_id)
    else:
        manager.release_webhook_delivery(key)
    return response
