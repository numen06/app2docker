"""Import a reviewed Flow batch from stdin. No trigger writes, command execution or remote calls."""
import argparse
import hashlib
import json
import re
import secrets
import sys
import uuid
from urllib.parse import urlsplit

import yaml

from backend.crypto_utils import decrypt_password, encrypt_password
from backend.database import engine, get_db_session
from backend.models import FlowImport, Pipeline, PipelinePermission, TeamMember, User


def require(value, message):
    if not value:
        raise ValueError(message)


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def digest(obj):
    return hashlib.sha256(canonical(obj).encode()).hexdigest()


def entries(group):
    if isinstance(group, list):
        return [(str(i+1), item) for i, item in enumerate(group)]
    return list(group.items())


def operation(key, step):
    kind = (step.get("step") or step.get("stepType") or step.get("plugin")
            or step.get("sign") or step.get("task", "").split("@")[0])
    require(re.fullmatch(r"[\w.-]+", kind), "unknown step")
    params = step.get("with", step.get("params", step))
    item = {"kind": kind, "name": str(step.get("name") or step.get("displayName") or key)[:120]}
    # Explicit allowlist. Never put arbitrary run text, credentials or variables in the UI.
    for name, aliases in {
        "dockerfile": ("dockerfilePath", "DOCKER_FILE_PATH"),
        "image": ("dockerRegistry", "DOCKER_REPOSITORY"),
        "tag": ("dockerTag", "DOCKER_TAG"),
        "group": ("machine_group_id",),
        "artifact": ("filePath", "ARTIFACT_PATH"),
    }.items():
        for alias in aliases:
            value = params.get(alias)
            if value and re.fullmatch(r"[\w./:$*{}+-]{1,240}", str(value)):
                item[name] = str(value)
    return item


def plan(config):
    flow = yaml.safe_load(config["flow"])
    groups = flow["pipeline"] if "pipeline" in flow else [flow]
    jobs = []
    for group in groups:
        for stage_key, stage in entries(group["stages"]):
            for job_key, job in entries(stage["jobs"]):
                steps = job.get("steps") or job.get("params", {}).get("steps")
                if steps:
                    ops = [operation(k, s) for k, s in entries(steps)]
                elif "deploy" in job.get("task", ""):
                    ops = [operation(job_key, job)]
                else:
                    ops = []
                ops.extend(operation(k, plugin) for k, plugin in entries(job.get("plugins") or []))
                require(ops, "missing steps")
                jobs.append({"stage": str(stage.get("name") or stage_key)[:100],
                             "name": str(job.get("name") or job.get("displayName") or job_key)[:120],
                             "steps": ops})
    require(jobs, "empty pipeline")
    return jobs


def normalize(record, ids):
    config = record["config"]
    require(len(config["sources"]) == 1, "expected one source")
    source = config["sources"][0]
    data = source["data"]
    branch = data["branch"]
    upstream = source["type"] == "flow"
    repo = data["repo"]
    jobs = plan(config)
    ops = [op for job in jobs for op in job["steps"]]
    blockers = []
    if upstream:
        require(re.fullmatch(r"[0-9]+", repo), "invalid upstream ID")
        status = "upstream" if repo in ids else "missing"
        if status == "missing":
            blockers.append("上游流水线不在本次导入范围，无法解析制品")
        else:
            blockers.append("需绑定上游构建的制品和触发条件")
        git_url = ""
    else:
        parsed = urlsplit(repo)
        require(parsed.scheme == "https" and parsed.hostname in {"codeup.aliyun.com", "github.com", "gitee.com"}
                and not (parsed.username or parsed.query or parsed.fragment or parsed.port), "unsafe source URL")
        git_url = repo
        status = record["check"]
        require(status in ("local", "nuc", "provider", "unverified"), "invalid verification")
        if status != "unverified":
            require(re.fullmatch("[0-9a-f]{40}", record["commit"]), "invalid commit")
        if status not in ("local", "nuc"):
            blockers.append("执行节点需补充仓库读取权限或复核分支")
    kinds = " ".join(x["kind"] for x in ops).lower()
    images = [x for x in ops if x.get("image")]
    variant = ""
    if "deploy" in kinds:
        category = "制品部署" if upstream else "构建与部署"
        blockers.append("需核对部署主机组、变量和审批条件")
    elif upstream:
        category = "制品转镜像"
    elif len(ops) == 1 and images:
        category = "Docker 镜像"
    elif "java" in kinds:
        category = "Java 构建"
    elif "node" in kinds:
        category = "Node 构建"
    else:
        category = "多步骤构建"
    if "oss" in kinds or "artifactupload" in kinds:
        blockers.append("需映射制品存储和服务连接")
    if images:
        blockers.append("核验 Dockerfile、构建参数和镜像标签，推送保持关闭")
    if "command" in kinds or "exec-shell" in kinds:
        blockers.append("需审核自定义命令及其外部操作")
    return dict(id=str(record["id"]), revision=str(config["pipelineConfigId"]),
                sha256=digest(config), category=category, variant=variant, jobs=jobs,
                source_type=source["type"], repository=git_url, branch=branch,
                upstream=repo if upstream else "", status=status, commit=record.get("commit", ""),
                triggers=[t["type"] for t in config.get("triggers") or []],
                steps=len(ops), blockers=blockers)


def migrate(db, batch, team, actor, apply=False):
    user = db.query(User).filter_by(username=actor, enabled=True).one()
    member = db.query(TeamMember).filter_by(team_id=team, user_id=user.user_id).one()
    require(member.role in ("owner", "admin"), "team administrator required")
    records = batch["pipelines"]
    ids = {str(r["id"]) for r in records}
    require(len(records) == len(ids) == batch["count"] and ids, "count mismatch")
    require(all(k.isdigit() for k in ids), "invalid id")
    results = []
    for record in records:
        meta = normalize(record, ids)
        key = str(uuid.uuid5(uuid.NAMESPACE_URL, "flow/" + team + "/" + batch["organization"] + "/" + meta["id"]))
        name = record["name"]
        p = db.get(Pipeline, key)
        if not p:
            require(apply, "missing pipeline " + meta["id"])
            require(not db.query(Pipeline).filter_by(name=name, team_id=team).first(), "name conflict " + meta["id"])
            p = Pipeline(pipeline_id=key, name=name, enabled=False, team_id=team, created_by=user.user_id,
                         git_url=meta["repository"], branch=meta["branch"], config_source="flow_import",
                         project_type="flow_import", template_params={"flow":meta},
                         description="云效 Flow #" + meta["id"] + " · " + meta["category"] + " · 仅核验",
                         push=False, webhook_token=str(uuid.uuid4()), webhook_secret=secrets.token_hex(32),
                         webhook_use_push_branch=False, webhook_branch_filter=True,
                         webhook_allowed_branches=[meta["branch"]], post_build_webhooks=[])
            db.add(p)
            db.flush()
            db.add(PipelinePermission(pipeline_id=key, user_id=user.user_id, permission="admin", granted_by=user.user_id))
            db.add(FlowImport(pipeline_id=key, config_sha256=meta["sha256"],
                              sealed_config=encrypt_password(canonical(record["config"]))))
            db.flush()
        sealed = db.get(FlowImport, key)
        require(p.name == name and p.team_id == team and p.git_url == meta["repository"]
                and p.branch == meta["branch"] and p.template_params.get("flow") == meta
                and p.config_source == p.project_type == "flow_import", "pipeline drift " + meta["id"])
        require(not any((p.enabled,p.push,p.post_build_webhooks,p.cron_expression,p.next_run_time,
                         p.current_task_id,p.task_queue,p.service_push_config,p.trigger_count)), "unsafe settings")
        require(sealed and sealed.config_sha256 == meta["sha256"]
                and decrypt_password(sealed.sealed_config) == canonical(record["config"]), "snapshot mismatch")
        results.append(dict(id=meta["id"],pipeline=key,category=meta["category"],status=meta["status"],
                            jobs=len(meta["jobs"]),steps=meta["steps"],upstream=meta["upstream"]))
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--team",required=True)
    parser.add_argument("--actor",required=True)
    parser.add_argument("--apply",action="store_true")
    args = parser.parse_args()
    payload = json.load(sys.stdin)
    if args.apply:
        FlowImport.__table__.create(engine,checkfirst=True)
    with get_db_session() as db:
        result = migrate(db,payload,args.team,args.actor,args.apply)
        if args.apply:
            db.commit()
    print("RESULT="+json.dumps(result,ensure_ascii=False))
