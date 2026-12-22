"""Connections for the existing pipeline. No scheduler or additional delivery triggers."""
from datetime import datetime
import hashlib
import json
import logging
import os
import re
from urllib.parse import urlsplit

from fastapi import HTTPException
from sqlalchemy.dialects.sqlite import insert

from backend.database import get_db_session
from backend.models import (CIRun, DeployConfig, Pipeline, PipelineFlowEvent,
                            PipelineTaskHistory, Task)
from backend.resource_permissions import get_effective_permission

KINDS = ("publish", "deploy", "downstream")
CHANNELS = {"android-test": "Android · DEBUG", "android-production": "Android · 正式版"}
log = logging.getLogger(__name__)


def require(ok, message):
    if not ok:
        raise ValueError(message)


def identifier(value):
    return isinstance(value, str) and re.fullmatch(r"[\w][\w.-]{0,127}", value)


def validate(flow):
    require(isinstance(flow, dict) and set(flow) <= {*KINDS, "source", "build", "cache"}, "关联配置包含未知字段")
    if "cache" in flow:
        from backend.dependency_cache import validate as validate_cache
        validate_cache(flow["cache"])
        require(flow.get("source") != "repository", "仓库托管时请在仓库配置缓存")
    if "build" in flow:
        from backend.ci_matrix import validate as validate_matrix
        validate_matrix(flow["build"])
    source = flow.get("source", "platform")
    require(source in ("platform", "repository"), "关联配置来源无效")
    for kind in KINDS:
        rows = flow.get(kind, [])
        require(isinstance(rows, list) and len(rows) <= 32, f"{kind} 应为最多 32 项的列表")
        require(not rows or source == "platform", "仓库托管时不可同时设置平台关联")
        seen = set()
        for i, row in enumerate(rows):
            path = f"{kind}[{i}]"
            require(isinstance(row, dict) and set(row) <= {"ref", "mode", "artifact", "artifacts"},
                    path + " 仅支持 ref、mode、artifact 或 artifacts")
            ref = row.get("ref")
            require(identifier(ref) and ref not in seen, path + " 目标标识缺失或重复")
            seen.add(ref)
            require(row.get("mode", "manual") in ("manual", "auto"), path + " 执行方式无效")
            if "artifacts" in row:
                mapping = row["artifacts"]
                require(kind == "deploy" and "artifact" not in row and isinstance(mapping, dict)
                        and 0 < len(mapping) <= 64 and all(identifier(k) and identifier(v)
                        for k, v in mapping.items()), path + " 服务与产物映射无效")
            else:
                require(identifier(row.get("artifact")), path + " 请选择来源产物")
            if kind == "publish":
                require(ref in CHANNELS and row.get("artifact") == "apk", "发布渠道仅接受 APK")
    require(len(json.dumps(flow, ensure_ascii=False).encode()) <= 65536, "关联配置过大")
    return flow


def repository_flow(document):
    require(isinstance(document, dict), "仓库 YAML 根节点应为对象")
    data = {k: document[k] for k in KINDS if k in document}
    build = document.get("build")
    if isinstance(build, dict) and "cache" in build:
        data["cache"] = build["cache"]
    require(data, ".app2docker.yaml 未声明 publish、deploy、downstream 或 build.cache")
    return validate(data)


def native_channel(pipeline):
    """Reflect the signer policy selected by the existing worker, without granting access."""
    if pipeline.get("project_type") != "feige-android":
        return
    from backend import android_prod_release as prod, android_qa_release as qa
    if prod.permitted(pipeline, "manual", "master", "branch"):
        return dict(ref="android-production", condition="master · 手动 / CLI",
                    configured=bool(os.environ.get("A2D_ANDROID_PROD_SIGNER_IMAGE")))
    if qa.eligible(dict(pipeline, trigger_source="webhook", git_ref_type="branch", branch="dev")):
        return dict(ref="android-test", condition="dev · Webhook",
                    configured=bool(os.environ.get("A2D_ANDROID_QA_SIGNER_IMAGE")))


def publication_evidence(project, jobs):
    if project != "feige-android":
        return []
    result = []
    for job in jobs:
        if job["name"] not in ("Android QA · DEBUG", "Android · 正式版"):
            continue
        steps = job.get("steps", [])
        readback = next((s for s in steps if s["name"].startswith("发布 ") and
                         s["name"].endswith("并回读清单")), None)
        status = readback.get("status") if readback else None
        if not status:
            status = "skipped" if any(s.get("status") == "skipped" for s in steps) else "unverified"
        result.append(dict(name=job["name"], status=status))
    return result


def sources_for_config(db, cfg, user):
    if not cfg.team_id:
        return []
    rows = []
    for p in db.query(Pipeline).filter_by(team_id=cfg.team_id):
        links = (p.flow or {}).get("deploy", [])
        planned = any(link["ref"] == cfg.config_id for link in links)
        matched = False
        if cfg.webhook_token:
            for hook in p.post_build_webhooks or []:
                if not isinstance(hook, dict):
                    continue
                dest = webhook_config(db, cfg.team_id, hook)
                if dest and dest.config_id == cfg.config_id:
                    matched = True
                    break
        if (planned or matched) and get_effective_permission(db, user, "pipeline", p.pipeline_id):
            rows.append(dict(pipeline_id=p.pipeline_id, name=p.name, webhook=matched, planned=planned))
    return rows


def catalog(db, pipeline, user):
    team, pid = pipeline["team_id"], pipeline["pipeline_id"]
    configs = {}
    for cfg in db.query(DeployConfig).filter_by(team_id=team):
        if not get_effective_permission(db, user, "deploy_config", cfg.config_id):
            continue
        cfg_json = cfg.config_json or {}
        configs[cfg.config_id] = dict(name=cfg.app_name, type=(cfg_json.get("deploy") or {}).get("type"),
            targets=[dict(name=t.get("name"), type=t.get("host_type")) for t in cfg_json.get("targets", [])
                     if isinstance(t, dict)])
    downstream = {p.pipeline_id: dict(name=p.name) for p in db.query(Pipeline).filter_by(team_id=team)
                  if p.pipeline_id != pid and p.config_source != "flow_import"
                  and get_effective_permission(db, user, "pipeline", p.pipeline_id)}
    channel = native_channel(pipeline)
    channels = {channel["ref"]: dict(name=CHANNELS[channel["ref"]])} if channel else {}
    return dict(publish=channels, deploy=configs, downstream=downstream)


def validate_update(pipeline, flow, user):
    validate(flow)
    require(pipeline and pipeline.get("team_id"), "流水线必须属于团队")
    if "build" in flow:
        from backend.ci_runner import GATEWAY, MATRIX
        require(pipeline["project_type"] in (GATEWAY, MATRIX), "请选择原生文件构建执行器")
    if any(flow.get(k) != (pipeline.get("flow") or {}).get(k) for k in ("build", "cache")):
        with get_db_session() as db:
            require(get_effective_permission(db, user, "pipeline", pipeline["pipeline_id"]) == "admin",
                    "修改构建命令或缓存需要流水线管理权限")
    if not any(flow.get(kind) for kind in KINDS):
        return
    with get_db_session() as db:
        allowed = catalog(db, pipeline, user)
        for kind in KINDS:
            for row in flow.get(kind, []):
                require(row["ref"] in allowed[kind], f"{kind} 目标不存在、类型不匹配或无权访问")
        links = {p.pipeline_id: (p.flow or {}).get("downstream", [])
                 for p in db.query(Pipeline).filter_by(team_id=pipeline["team_id"])}
        pending = list(flow.get("downstream", []))
        seen = set()
        while pending:
            key = pending.pop()["ref"]
            require(key != pipeline["pipeline_id"], "下游流水线存在循环引用")
            if key not in seen:
                seen.add(key)
                pending.extend(links.get(key, []))


def webhook_config(db, team, hook):
    try:
        url = urlsplit(hook.get("url") or "")
    except ValueError:
        return
    match = re.fullmatch(r"/api/webhook/deploy/([^/]+)/?", url.path)
    if match and url.scheme in ("http", "https") and url.hostname:
        return db.query(DeployConfig).filter_by(team_id=team, webhook_token=match[1]).first()


def hook_plan(db, team, hook):
    config = webhook_config(db, team, hook)
    return dict(ref=config.config_id if config else None, enabled=bool(hook.get("enabled", True)),
                strategy=hook.get("branch_strategy", "all"), branches=hook.get("branches") or [])


def target_snapshot(cfg):
    return [dict(name=t.get("name"), type=t.get("host_type"))
            for t in (cfg.config_json or {}).get("targets", []) if isinstance(t, dict)]


def snapshot(db, task):
    """Capture only public fields. Never retain URLs, signing data or rendered bodies."""
    if not task.pipeline_id or not task.team_id:
        return
    pipeline = db.query(Pipeline).filter_by(pipeline_id=task.pipeline_id, team_id=task.team_id).first()
    if not pipeline:
        return
    flow = pipeline.flow or {}
    targets = {}
    connections = ((task.task_config or {}).get("ci") or {}).get("repository_flow") or flow
    for link in connections.get("deploy", []):
        cfg = db.query(DeployConfig).filter_by(team_id=task.team_id, config_id=link["ref"]).first()
        if cfg:
            targets[cfg.config_id] = target_snapshot(cfg)
    plan = dict(flow={k:v for k,v in flow.items() if k != "build"}, targets=targets, project=pipeline.project_type, trigger=task.trigger_source,
                branch=task.branch, profile=pipeline.profile, workflow=pipeline.workflow_path,
                services=pipeline.selected_services or [], dockerfile=pipeline.dockerfile_name,
                hooks=[hook_plan(db, task.team_id, h) for h in pipeline.post_build_webhooks or []
                       if isinstance(h, dict)])
    ci = (task.task_config or {}).get("ci") or {}
    if flow.get("source") == "repository" and ci.get("repository_flow"):
        plan["repository_flow"] = ci["repository_flow"]
    db.add(PipelineFlowEvent(task_id=task.task_id, stage="plan", team_id=task.team_id,
                             pipeline_id=task.pipeline_id, evidence=plan))


def observe(task_id, stage, data):
    """Best effort. Replayed updates replace a slot, never reissue an action."""
    try:
        with get_db_session() as db:
            task = db.query(Task).filter_by(task_id=task_id).first()
            if not task or not task.team_id:
                return
            values = dict(task_id=task_id, stage=stage, team_id=task.team_id, pipeline_id=task.pipeline_id,
                          updated_at=datetime.now(), evidence=data)
            stmt = insert(PipelineFlowEvent).values(**values)
            db.execute(stmt.on_conflict_do_update(index_elements=["task_id", "stage"],
                       set_={"evidence": data, "updated_at": values["updated_at"]}))
            db.commit()
    except Exception:
        log.warning("无法记录流程节点 %s / %s", task_id, stage)


def observe_checkout(task_id, root):
    from pathlib import Path
    from backend.app2docker_config import parse_config
    with get_db_session() as db:
        plan = db.get(PipelineFlowEvent, (task_id, "plan"))
        if not plan or plan.evidence["flow"].get("source") != "repository":
            return
    path = Path(root) / ".app2docker.yaml"
    require(not path.is_symlink() and path.is_file() and path.stat().st_size <= 131072,
            "仓库托管的 .app2docker.yaml 缺失或无效")
    text = path.read_text(encoding="utf-8")
    flow = repository_flow(parse_config(text))
    with get_db_session() as db:
        refs = [r["ref"] for r in flow.get("deploy", [])]
        targets = {c.config_id:target_snapshot(c) for c in db.query(DeployConfig).filter(
            DeployConfig.team_id == plan.team_id, DeployConfig.config_id.in_(refs))}
    observe(task_id, "repository", dict(flow=flow, targets=targets,
            sha256=hashlib.sha256(text.encode()).hexdigest()))


def observe_hook(task_id, index, hook, outcome, result=None):
    try:
        with get_db_session() as db:
            task = db.get(Task, task_id)
            if not task or not task.team_id:
                return
            data = hook_plan(db, task.team_id, hook)
            data.update(status=outcome, code=(result or {}).get("status_code"))
            if result and result.get("success") and data["ref"]:
                try:
                    body = json.loads(result.get("response_text") or "{}")
                except ValueError:
                    body = {}
                body = body if isinstance(body, dict) else {}
                if body.get("ignored") is True:
                    data["status"] = "ignored"
                elif (body.get("status") == "started" and body.get("deploy_config_id") == data["ref"]
                      and identifier(body.get("task_id"))):
                    deployment = db.query(Task).filter_by(task_id=body["task_id"], team_id=task.team_id,
                        task_type="deploy", deploy_config_id=data["ref"], trigger_source="webhook").first()
                    if deployment and deployment.created_at >= task.created_at:
                        data.update(deploy_task_id=deployment.task_id, status="started")
        observe(task_id, f"hook:{index}", data)
    except Exception:
        log.warning("无法核对流程回调 %s / %s", task_id, index)


def target_result(task_id, index, target, result, attempt, duration_ms):
    state = result.get("health") or result.get("health_check") or result
    checked = isinstance(state, dict) and state.get("checked") is True
    observe(task_id, f"target:{index}", dict(attempt=attempt, duration_ms=duration_ms,
            name=target.get("name"), type=target.get("host_type"),
            status="completed" if result.get("success") is True else "failed",
            health=("healthy" if state.get("success") else "failed") if checked else "unknown"))


def events(db, team, task_id, pipeline_id=None):
    query = db.query(PipelineFlowEvent).filter_by(task_id=task_id, team_id=team)
    if pipeline_id:
        query = query.filter_by(pipeline_id=pipeline_id)
    return {e.stage: e.evidence for e in query.order_by(PipelineFlowEvent.stage)}


def task_duration_ms(task):
    if task and task.started_at and task.completed_at and task.completed_at >= task.started_at:
        return round((task.completed_at - task.started_at).total_seconds() * 1000)


def target_results(history, status):
    # Use the actual selected subset. Never fill historical runs with today's hosts.
    plan = history.get("targets")
    if not plan:
        keys = [k for k in history if k.startswith("target:") and k[7:].isdigit()]
        return [history[k] for k in sorted(keys, key=lambda k: int(k[7:])) if not history[k].get("attempt")]
    results = []
    for i, target in enumerate(plan["items"]):
        record = history.get(f"target:{i}", {})
        if record.get("attempt") != plan["attempt"]:
            record = {"status": "pending"}
        if status not in ("running", "pending", "deploying") and record["status"] in ("pending", "running"):
            record = {"status": "unknown"}
        results.append({**target, **{k: record[k] for k in ("status", "health", "duration_ms") if k in record}})
    return results


def describe_hook(db, team, options, hook, user):
    item = dict(hook)
    ref = item.get("ref")
    if ref and ref not in options["deploy"]:
        return {"status": "restricted"}
    if item.get("deploy_task_id"):
        key = item["deploy_task_id"]
        task = db.query(Task).filter_by(task_id=key, team_id=team, deploy_config_id=ref).first()
        from backend.team_scope import task_visible_to_user
        from backend.team_permissions import require_team_member
        if task:
            visible = task_visible_to_user(db, user, task, team)
        else:
            visible = require_team_member(db, team, user).role in ("owner", "admin")
        if not visible:
            return {"status": "restricted"}
        history = events(db, team, key)
        item["deployment_status"] = task.status if task else history.get("result", {}).get("status", "unknown")
        item["duration_ms"] = task_duration_ms(task)
        item["results"] = target_results(history, item["deployment_status"])
    return item


def read_flow(request, pipeline_id, task_id=None):
    from backend.ci_routes import pipeline_for, access, owned
    from backend.route_definitions import _resolve_user_id
    p = pipeline_for(request, pipeline_id, "view")
    user = _resolve_user_id(request)
    team = p["team_id"]
    with get_db_session() as db:
        options = catalog(db, p, user)
        response = dict(options=options)
        if not task_id:
            response["channel"] = native_channel(p)
            hooks = [hook_plan(db, team, h) for h in p.get("post_build_webhooks") or [] if isinstance(h, dict)]
            if (p.get("flow") or {}).get("source") == "repository":
                for e in db.query(PipelineFlowEvent).filter_by(team_id=team, pipeline_id=pipeline_id).filter(
                        PipelineFlowEvent.stage.in_(("repository", "plan"))).order_by(
                        PipelineFlowEvent.updated_at.desc()).limit(25):
                    doc = e.evidence.get("repository_flow") if e.stage == "plan" else e.evidence.get("flow")
                    if doc:
                        response["repository"] = dict(task_id=e.task_id, flow=doc)
                        break
        else:
            task = db.query(Task).filter_by(task_id=task_id, team_id=team, pipeline_id=pipeline_id).first()
            trace = db.query(CIRun).filter_by(task_id=task_id, team_id=team, pipeline_id=pipeline_id).first()
            history = db.query(PipelineTaskHistory).filter_by(task_id=task_id, pipeline_id=pipeline_id).first()
            rows = events(db, team, task_id, pipeline_id)
            if not (task or trace or history or rows):
                raise HTTPException(404, "没有该流水线的运行记录")
            plan = rows.get("plan", {})
            if plan:
                targets = rows.get("repository", {}).get("targets", plan.get("targets", {}))
                plan["targets"] = {k:v for k,v in targets.items() if k in options["deploy"]}
            ci = trace.evidence if trace else {}
            response["run"] = dict(task_id=task_id, plan=plan, jobs=ci.get("jobs", []),
                duration_ms=task_duration_ms(task), matrix=ci.get("matrix"), prepare=ci.get("prepare"),
                outputs=ci.get("outputs"), build_name=ci.get("build_name"), archive_mode=ci.get("archive_mode"),
                trigger=(task.trigger_source if task else trace.trigger_source if trace else
                         history.trigger_source if history else plan.get("trigger")),
                branch=(task.branch if task else None) or ci.get("ref") or plan.get("branch"),
                project=ci.get("project") or (task.project_type if task else None),
                commit=ci.get("commit"), builder=ci.get("builder"), attempt=trace.attempt if trace else None,
                image=task.image if task else None, tag=task.tag if task else None,
                status=task.status if task else rows.get("result", {}).get("status", "unknown"),
                repository=rows.get("repository", {}).get("flow") or plan.get("repository_flow"),
                caches=[v for k, v in rows.items() if k.startswith("cache:")],
                images=[v for k, v in rows.items() if k.startswith("image:")],
                received=[v for k, v in rows.items() if k.startswith("received:")])
            hooks = [v for k, v in rows.items() if k.startswith("hook:")]
            if not hooks:
                hooks = [dict(h, status="unknown") for h in plan.get("hooks", [])]
            # A platform run exposes files only after the whole set passes validation.
            # Avoid reading every historical manifest on each poll while compiling.
            if trace and not (ci.get("archive_mode") == "platform" and
                              response["run"]["status"] in ("pending", "queued", "running", "building")):
                try:
                    response["run"]["artifacts"] = [dict(id=r["id"], files=r["files"], name=r.get("artifact_name"),
                         version=r.get("version"), platform=r.get("platform"), matrix=r.get("matrix"), outputs=r.get("outputs"))
                        for r in access(p).list() if owned(p, r) and r.get("task_id") == task_id]
                except (OSError, ValueError):
                    response["run"]["artifacts_unavailable"] = True
            archive_bindings = {}
            response["run"]["bindings"] = resolve_outputs(response["run"], archive_bindings)
            response["run"]["archive_bindings"] = archive_bindings
            response["run"]["publications"] = publication_evidence(response["run"]["project"], ci.get("jobs", []))
        response["hooks"] = [describe_hook(db, team, options, h, user) for h in hooks]
        return response


def observe_image(task_id, name, repository, tag, chunk):
    if not isinstance(chunk, dict):
        return
    aux = chunk.get("aux")
    raw = aux.get("Digest") if isinstance(aux, dict) else None
    if not raw:
        match = re.search(r"\bdigest: (sha256:[0-9a-f]{64})\b", str(chunk.get("status", "")))
        raw = match[1] if match else None
    if isinstance(raw, str) and re.fullmatch(r"sha256:[a-f0-9]{64}", raw):
        key = hashlib.sha256(str(name).encode()).hexdigest()[:32]
        observe(task_id, "image:" + key, dict(name=name, repository=repository, tag=tag, digest=raw))


def resolve_outputs(run, archive_bindings=None):
    """Resolve aliases against this one attempt. Do not look up mutable tags or latest files."""
    from backend.file_artifacts import SYMBOLS
    possible, archives = {}, {}
    for image in run.get("images", []):
        possible.setdefault(image["name"], set()).add(image["repository"] + "@" + image["digest"])
    for bundle in run.get("artifacts", []):
        platforms = {r["file"]:r["platform"] for r in bundle.get("outputs") or bundle.get("matrix") or []}
        for name, meta in bundle["files"].items():
            aliases = {name}
            if name in platforms:
                aliases.add(platforms[name])
            if name.endswith(".apk"):
                aliases.add("apk")
            if name == SYMBOLS:
                aliases.add("symbols")
            if name == str(bundle.get("name")) + ".tar":
                aliases.add(bundle["name"])
            for alias in aliases:
                possible.setdefault(alias, set()).add("sha256:" + meta["sha256"])
                if bundle.get("id"):
                    archives.setdefault(alias, set()).add(bundle["id"])
    flow = run.get("repository") or run["plan"].get("flow", {})
    bindings = {}
    for kind in KINDS:
        for rule in flow.get(kind, []):
            names = rule["artifacts"].values() if "artifacts" in rule else [rule["artifact"]]
            for name in names:
                matches = possible.get(name) or set()
                bindings[name] = next(iter(matches)) if len(matches) == 1 else None
                if archive_bindings is not None and bindings[name] and len(archives.get(name, ())) == 1:
                    archive_bindings[name] = next(iter(archives[name]))
    return bindings
