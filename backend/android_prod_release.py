"""Manual Android builds on the registered master pipeline only."""
import os
from backend.android_qa_release import NUC, SOURCE, TEAM
from backend.ci_workflow import check

PIPELINE = os.environ.get("A2D_ANDROID_PROD_PIPELINE_ID", "")


def production(cfg):
    return bool(PIPELINE) and cfg.get("pipeline_id") == PIPELINE


def permitted(cfg, trigger, branch, kind):
    return (bool(TEAM and SOURCE and NUC) and production(cfg) and cfg.get("team_id") == TEAM and cfg.get("git_url") == SOURCE
            and cfg.get("project_type") == "feige-android"
            and trigger in ("manual", "cli") and cfg.get("branch") == branch == "master"
            and kind == "branch" and not cfg.get("cron_expression") and not cfg.get("tag_build_enabled"))


def validate(cfg, record, task, head):
    snap = cfg["ci"]
    check(permitted(cfg, cfg["trigger_source"], cfg["branch"], cfg["git_ref_type"])
          and snap["initial_trigger"] == cfg["trigger_source"] and snap["attempt"] == 1
          and record["attempt"] == 1 and record["task_id"] == task and record["run_id"] == snap["run_id"]
          and record["team_id"] == TEAM and record["pipeline_id"] == PIPELINE
          and record["package"] == "com.example.feige_app" and record["channel"] == "prod"
          and record["project"] == "feige-android" and record["builder"] == NUC
          and record["ref"] == "refs/heads/master" and record["commit"] == cfg["source_commit"]
          and snap["source_sha256"] == record["source_sha256"]
          and all(record[k] == snap[k] == head[k] for k in
                  ("commit", "builder", "ref", "config_sha256", "project"))
          and record["toolchain"]["image"] == snap["image"] == head["image"],
          "正式签名拒绝：制品来源、执行器或 master 最新提交不匹配")


def release(worker, store, artifact, active, preview, command):
    import os
    from backend.android_qa_release import run_signer
    image = os.environ.get("A2D_ANDROID_PROD_SIGNER_IMAGE")
    if not image:
        worker.log("仅归档正式构建，未启用正式签名与发布，未更新线上清单")
        return
    run_signer(worker, store, artifact, active, preview, command, image,
               validate, authorize, "正式版", "master")


PROVIDER = "nuc_android_prod_v1"
FINGERPRINT = os.environ.get("A2D_ANDROID_PROD_FINGERPRINT", "")
BINDINGS = {"android-prod-sign": "android", "android-prod-publish": "text"}


def authorize(cfg, task, action):
    from backend.database import get_db_session
    from backend.pipeline_credentials import Credential, audit, status
    check(permitted(cfg, cfg["trigger_source"], cfg["branch"], cfg["git_ref_type"])
          and cfg["ci"]["builder"] == NUC, "正式签名任务未授权")
    with get_db_session() as db:
        rows = db.query(Credential).filter_by(team_id=TEAM, provider=PROVIDER).all()
        check({r.name: r.kind for r in rows} == BINDINGS, "缺少正式签名或发布授权")
        for r in rows:
            if (r.shared or r.bindings != [PIPELINE] or status(r) not in ("active", "expiring")
                    or (r.kind == "android" and (not FINGERPRINT or r.fingerprint != FINGERPRINT))):
                audit(db, r, "denied", pipeline=PIPELINE, task=task)
                db.commit()
                raise ValueError("正式凭证已停用、过期或绑定不匹配")
        for r in rows:
            if action == "use" or r.kind == "text":
                audit(db, r, action, pipeline=PIPELINE, task=task)
        db.commit()
    return [arg for part in ("wrap", "sealed") for arg in (
        "--mount", f"type=volume,src=a2d-nuc-android-prod-{part}-v1,dst=/{part},readonly,volume-nocopy")]
