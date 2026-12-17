"""Fixed Android QA identity. The database holds revocable grants, never the vault keys."""
import os
import re
import json

from backend import android_qa_release as qa
from backend.database import engine, get_db_session
from backend.models import Pipeline
from backend.pipeline_credentials import ANDROID, Credential, CredentialEvent, audit, status

PROVIDER = "nuc_android_qa_v1"
EXPECTED = os.environ.get("A2D_ANDROID_QA_FINGERPRINT", "")
DESCRIPTIONS = {
    "android-qa-sign": "Android QA 测试证书与密码 · feige-android-test",
    "android-debug-token": "DEBUG 更新中心专用发布凭证",
}

# Run inside the existing trusted signer, whose filesystem and network are read-only/offline.
VERIFY = r'''import vault, json, android_qa_signer as qa
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.hazmat.primitives import hashes
items = vault.unseal(vault.SEALED.read_bytes(), vault.X25519PrivateKey.from_private_bytes(vault.WRAP.read_bytes()))
bag = pkcs12.load_pkcs12(items["test.p12"], items["store-password"].rstrip(b"\r\n"))
cert = bag.cert.certificate
if (not bag.key or bag.cert.friendly_name != b"feige-android-test" or
        cert.fingerprint(hashes.SHA256()).hex() != qa.SIGNER):
    raise ValueError("Signing identity mismatch")
print(json.dumps({"fingerprint":qa.SIGNER,"expires":cert.not_valid_after_utc.date().isoformat()}))'''


def mounts():
    return ["--mount", f"type=volume,src={qa.WRAP},dst=/wrap,readonly,volume-nocopy",
            "--mount", f"type=volume,src={qa.SEALED},dst=/sealed,readonly,volume-nocopy"]


def inspect_vault(image):
    from backend.ci_runner import command, node
    if not re.fullmatch(r"sha256:[a-f0-9]{64}", image) or node() != qa.NUC:
        raise ValueError("签名镜像或节点身份不匹配")
    command(["docker", "volume", "inspect", qa.WRAP, qa.SEALED], timeout=10)
    result = command(["docker", "run", "--rm", "--pull=never", "--network=none",
                      "--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges",
                      "--user", "10547:10547", *mounts(), "--entrypoint", "python3",
                      image, "-c", VERIFY], timeout=30)
    return json.loads(result)


def register(db, meta):
    from datetime import date
    if not EXPECTED or meta.get("fingerprint") != EXPECTED:
        raise ValueError("测试签名证书与登记身份不符")
    expiry = date.fromisoformat(meta["expires"]).isoformat()
    p = db.query(Pipeline).filter_by(pipeline_id=qa.PIPELINE, team_id=qa.TEAM).one_or_none()
    if not p or p.project_type != "feige-android" or p.git_url != qa.SOURCE:
        raise ValueError("未找到对应的 Android QA 流水线")
    for name, kind in ANDROID.items():
        row = db.query(Credential).filter_by(team_id=qa.TEAM, name=name).first()
        if row:
            if (row.provider != PROVIDER or row.kind != kind or row.shared
                    or row.bindings != [qa.PIPELINE]):
                raise ValueError("既有凭证绑定与签名配置不一致")
            # Idempotent upgrades must never re-enable a disabled credential.
            continue
        row = Credential(team_id=qa.TEAM, name=name, kind=kind, bindings=[qa.PIPELINE],
                         description=DESCRIPTIONS[name], provider=PROVIDER,
                         expires=expiry if kind == "android" else None,
                         fingerprint=EXPECTED if kind == "android" else None)
        db.add(row)
        db.flush()
        audit(db, row, "migrate", pipeline=qa.PIPELINE)
    db.commit()


def initialize():
    # Some legacy modules initialise the database before the API routers are imported.
    for table in (Credential.__table__, CredentialEvent.__table__):
        table.create(bind=engine, checkfirst=True)
    image = os.getenv("A2D_ANDROID_QA_SIGNER_IMAGE")
    if not image:
        return
    with get_db_session() as db:
        if db.query(Credential).filter_by(team_id=qa.TEAM, provider=PROVIDER).count() == 2:
            return
        register(db, inspect_vault(image))


def authorize(cfg, task, action):
    if not qa.eligible(cfg) or cfg["ci"]["builder"] != qa.NUC:
        raise ValueError("未授权的签名任务")
    with get_db_session() as db:
        rows = db.query(Credential).filter_by(team_id=qa.TEAM, provider=PROVIDER).all()
        if {row.name for row in rows} != set(ANDROID):
            raise ValueError("Android QA 凭证未迁移")
        for row in rows:
            if (row.shared or row.bindings != [qa.PIPELINE] or row.kind != ANDROID[row.name]
                    or status(row) not in ("active", "expiring")
                    or (row.kind == "android" and row.fingerprint != EXPECTED)):
                audit(db, row, "denied", pipeline=qa.PIPELINE, task=task)
                db.commit()
                raise ValueError("Android QA 凭证已停用、过期或不匹配")
        for row in rows:
            if action == "use" or row.kind == "text":
                audit(db, row, action, pipeline=qa.PIPELINE, task=task)
        db.commit()
    return mounts()
