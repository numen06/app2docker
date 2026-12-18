"""Opt-in, NUC-only release stage. CI source never gets access to the signing volumes."""
import json
import os
import re
import subprocess
import time
import uuid

from backend.ci_workflow import check

TEAM = os.environ.get("A2D_ANDROID_TEAM_ID", "")
PIPELINE = os.environ.get("A2D_ANDROID_QA_PIPELINE_ID", "")
SOURCE = os.environ.get("A2D_ANDROID_SOURCE_URL", "")
NUC = os.environ.get("A2D_ANDROID_BUILDER_ID", "")
WRAP = "a2d-nuc-android-test-wrap-v1"
SEALED = "a2d-nuc-android-test-sealed-v1"


def eligible(cfg):
    return (bool(TEAM and PIPELINE and SOURCE and NUC) and cfg.get("pipeline_id") == PIPELINE and cfg.get("team_id") == TEAM
            and cfg.get("trigger_source") == "webhook" and cfg.get("project_type") == "feige-android"
            and cfg.get("branch") == "dev" and cfg.get("git_ref_type") == "branch"
            and cfg.get("git_url") == SOURCE)


def validate(cfg, record, task, head):
    snap = cfg["ci"]
    check(eligible(cfg) and snap["builder"] == NUC and snap["ref"] == "refs/heads/dev"
          and snap["initial_trigger"] == "webhook" and record["task_id"] == task
          and record["run_id"] == snap["run_id"] and record["team_id"] == TEAM
          and record["pipeline_id"] == PIPELINE and record["project"] == cfg["project_type"]
          and snap["commit"] == cfg["source_commit"] and snap["source_sha256"] == record["source_sha256"]
          and all(record[key] == snap[key] == head[key] for key in
                  ("commit", "builder", "ref", "config_sha256", "project"))
          and record["toolchain"]["image"] == snap["image"] == head["image"],
          "DEBUG 签名拒绝：制品来源、执行器或 dev 最新提交不匹配")


def release(worker, store, artifact, active, preview, command):
    image = os.environ.get("A2D_ANDROID_QA_SIGNER_IMAGE")
    cfg = worker.cfg
    if not image or not eligible(cfg):
        return
    from backend.pipeline_signing import authorize
    run_signer(worker, store, artifact, active, preview, command, image,
               validate, authorize, "DEBUG", "dev")


def run_signer(worker, store, artifact, active, preview, command, image, validate, authorize, channel, branch):
    cfg = worker.cfg
    check(re.fullmatch(r"sha256:[a-f0-9]{64}", image), "签名镜像需要固定摘要")
    name = "a2d-sign-" + str(uuid.UUID(worker.task))
    job = "Android QA · DEBUG" if channel == "DEBUG" else "Android · 正式版"
    with worker.trace.span(job):
        with worker.trace.span(job, f"校验 {branch} 提交和归档"):
            check(active(), "任务已取消")
            record = store.verify(artifact["id"])
            validate(cfg, record, worker.task, preview())
            apk = f"feige-android-{record['version']}-arm64.apk"
            with (worker.directory / "input.apk").open("w+b") as stream:
                store.download(record["id"], apk, stream)
                stream.seek(0)
                payload = json.dumps(record).encode() + b"\n" + stream.read()
        try:
            with worker.trace.span(job, f"固定{channel}证书签名") as step:
                check(active(), "任务已取消")
                command(["docker", "run", "-d", "--rm", "--pull=never", "--name", name,
                         "--network", "bridge", "--memory", "1g", "--cpus", "2", "--pids-limit", "180",
                         "--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges",
                         "--user", "10547:10547", "--tmpfs", "/tmp:rw,noexec,nosuid,nodev,size=256m,mode=1777",
                         *authorize(cfg, worker.task, "use"),
                         "--entrypoint", "sleep", image, "900"])
                cmd = ["docker", "exec", "-i", name, "python3", "/opt/qa/worker.py"]
                signed = json.loads(command(cmd + ["stage"], input=payload, timeout=150))
                if signed.get("status") == "unchanged":
                    step["status"] = "skipped"
                    worker.log(f"版本未递增，保留当前 {channel} 清单")
                    return
                check(signed.get("status") == "signed", f"{channel}签名失败")
                worker.log(f"{channel}签名完成 · {record['version']} ({record['version_code']}) · SHA256 {signed['sha256']}")
            with worker.trace.span(job, f"发布 {channel} 并回读清单"):
                for attempt in range(2):
                    validate(cfg, record, worker.task, preview())
                    check(active(), "任务已取消")
                    authorize(cfg, worker.task, "publish")
                    try:
                        result = json.loads(command(cmd + ["publish"], input=b"", timeout=300))
                        break
                    except ValueError as exc:
                        if attempt or "超时" in str(exc):
                            raise
                        worker.log(f"发布未确认，重查 {branch} 和签名清单后重试同一文件")
                        time.sleep(3)
                check(result.get("status") == "published" and result["sha256"] == signed["sha256"]
                      and result["code"] == int(record["version_code"]) and result["version"] == record["version"],
                      f"{channel} 发布回读不匹配")
                worker.log(f"{channel} 更新中心已核验 · {result['version']} ({result['code']}) · 修订 {result['revision']}")
        finally:
            subprocess.run(["docker", "rm", "-f", name], timeout=30,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
