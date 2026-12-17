import base64
import json
import subprocess

from cryptography.exceptions import InvalidTag
from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend import pipeline_credentials as cred, pipeline_signing as signing, android_qa_release as qa
from backend.ci_workflow import compile_workflow
from backend.models import Pipeline, TeamMember

API = "/api/pipeline-credentials"
CFG = dict(team_id="a", pipeline_id="build", project_type="github_actions", git_url="https://example.org/app",
           branch="dev", workflow_path=".github/workflows/test.yml", git_ref_type="branch")
DATA = dict(name="PRIVATE", kind="text", pipelines=["build"], material={"value": "test'$(exit 42)word"})
ANDROID = dict(team_id="team", pipeline_id="qa", project_type="feige-android",
               git_url="https://example.org/app.git", branch="dev", trigger_source="webhook", git_ref_type="branch", ci={"builder": "worker"})


@pytest.fixture
def client(tmp_path, monkeypatch):
    for attr, val in {"TEAM": "team", "PIPELINE": "qa", "SOURCE": "https://example.org/app.git", "NUC": "worker"}.items():
        monkeypatch.setattr(qa, attr, val)
    monkeypatch.setattr(signing, "EXPECTED", "b" * 64)
    engine = create_engine(f"sqlite:///{tmp_path}/test.db", connect_args={"check_same_thread": False})
    for table in (TeamMember, Pipeline, cred.Credential, cred.CredentialEvent):
        table.__table__.create(engine)
    factory = sessionmaker(bind=engine)
    for module in (cred, signing):
        monkeypatch.setattr(module, "get_db_session", factory)
    monkeypatch.setattr(cred, "identity", lambda r: r.headers.get("actor", "admin"))
    with factory() as db:
        db.add_all([TeamMember(team_id="a", user_id="admin", role="admin"),
                    TeamMember(team_id="a", user_id="reader", role="member"),
                    TeamMember(team_id=qa.TEAM, user_id="admin", role="owner")])
        for cfg in (CFG, ANDROID):
            p = cfg["pipeline_id"]
            db.add(Pipeline(name=p, webhook_token=p, **{k: v for k, v in cfg.items() if hasattr(Pipeline, k)}))
        db.commit()
    app = FastAPI()
    app.include_router(cred.router, prefix="/api")
    with TestClient(app) as session:
        session.params = {"team_id": "a"}
        yield session
    engine.dispose()


def test_api(client):
    assert client.post(API, json=DATA, headers={"actor": "reader"}).status_code == 403
    assert client.get(API, params={"team_id": "b"}).status_code == 403
    assert client.post(API, json=DATA, headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert client.post(API, json={**DATA, "pipelines": [qa.PIPELINE]}).status_code == 422
    created = client.post(API, json=DATA)
    assert created.status_code == 200 and DATA["material"]["value"] not in created.text
    url = API + "/" + created.json()["id"]
    assert client.post(API, json=DATA).status_code == 409
    assert client.get(url + "/history", headers={"actor": "reader"}).status_code == 403
    assert client.get(url + "/history", params={"team_id": qa.TEAM}).status_code == 404
    assert "ciphertext" not in client.get(API).text
    with cred.get_db_session() as db:
        saved = db.query(cred.Credential).one()
        assert DATA["material"]["value"] not in saved.ciphertext
        assert cred.decode(saved) == DATA["material"]
        saved.name = "OTHER"
        with pytest.raises(InvalidTag):
            cred.decode(saved)
    assert client.delete(url, params={"revision": 1}).status_code == 409
    assert client.put(url, json=dict(revision=1, material={"value": "other"}, shared=True)).json()["revision"] == 2
    assert client.put(url, json=dict(revision=1, enabled=False)).status_code == 409
    assert client.put(url, json=dict(revision=2, enabled=False)).json()["status"] == "disabled"
    assert [e["action"] for e in client.get(url + "/history").json()] == ["disable", "rotate", "create"]
    assert client.delete(url, params={"revision": 3}).status_code == 200
    assert not client.get(API).json()["items"]


def test_step(client, tmp_path):
    client.post(API, json=DATA).raise_for_status()
    client.post(API, json=dict(name="CERT", kind="file", pipelines=["build"],
                               material=dict(file=base64.b64encode(b"mock cert").decode()))).raise_for_status()
    source = """on: [push]
jobs:
  build:
    runs-on: linux
    steps:
      - run: test -f "$FILE"
        env:
          MY_KEY: ${{ secrets.PRIVATE }}
          FILE: ${{ secrets.CERT }}
"""
    plan = compile_workflow(source, CFG["workflow_path"], {"linux": "test"}, "push", "refs/heads/dev")
    cred.validate_plan(CFG, plan)
    assert DATA["material"]["value"] not in json.dumps(plan)
    for changes in [dict(team_id="b"), dict(branch="main"), dict(git_ref_type="tag"),
                    dict(workflow_path="changed"), dict(git_url="changed")]:
        with pytest.raises(ValueError):
            cred.validate_plan({**CFG, **changes}, plan)
    env = plan["jobs"]["build"]["steps"][0]["env"]
    script = cred.secret_script(CFG, "task", 'printf %s "$MY_KEY"; cat "$FILE"', env)
    directory = tmp_path / "step"
    directory.mkdir()
    assert subprocess.check_output(["sh", "-se"], input=script.replace(b"/run/a2d", bytes(directory))) == (
        DATA["material"]["value"] + "mock cert").encode()
    assert not list(directory.iterdir())
    row = client.get(API).json()["items"][0]
    assert row["uses"] == 1
    client.put(API + "/" + row["id"], json={"revision": 1, "enabled": False}).raise_for_status()
    with pytest.raises(ValueError):
        cred.secret_script(CFG, "task", "true", env)


@pytest.mark.parametrize("kind,material,key", [
    ("password", {"username": "user", "password": "private"}, "password"),
    ("access_key", {"id": "key", "secret": "private"}, "secret")])
def test_fields(client, kind, material, key):
    payload = dict(name="PAIR", kind=kind, material=material, pipelines=["build"])
    row = client.post(API, json=payload).json()
    env = {"TEST": "$" + "{{ secrets.PAIR." + key + " }}"}
    assert b"private" in cred.secret_script(CFG, "task", "true", env)
    with pytest.raises(ValueError):
        cred.secret_script(CFG, "task", "true", {"TEST": "${{ secrets.PAIR }}"})
    with cred.get_db_session() as db:
        db.query(Pipeline).filter_by(pipeline_id="build").one().branch = "other"
        db.commit()
    with pytest.raises(ValueError):
        cred.secret_script(dict(CFG, branch="other"), "task", "true", env)
    expired = client.put(API + "/" + row["id"], json=dict(revision=1, shared=True, expires="2000-01-01"))
    assert expired.json()["status"] == "expired"
    with pytest.raises(ValueError):
        cred.secret_script(dict(CFG, branch="other"), "task", "true", env)


def test_android(client):
    client.params = {"team_id": qa.TEAM}
    meta = {"fingerprint": signing.EXPECTED, "expires": "2054-04-03"}
    with cred.get_db_session() as db:
        with pytest.raises(ValueError):
            signing.register(db, dict(meta, fingerprint="wrong"))
        signing.register(db, meta)
        assert all(not row.ciphertext for row in db.query(cred.Credential))
    assert signing.authorize(ANDROID, "test", "use") == signing.mounts()
    signing.authorize(ANDROID, "test", "publish")
    with pytest.raises(ValueError):
        signing.authorize(dict(ANDROID, branch="master"), "test", "use")
    items = client.get(API).json()["items"]
    assert len(items) == 2 and {i["name"] for i in items} == set(cred.ANDROID)
    url = API + "/" + items[0]["id"]
    assert client.put(url, json=dict(revision=1, shared=True)).status_code == 422
    assert client.put(url, json=dict(revision=1, enabled=False)).is_success
    assert client.delete(url, params={"revision": 2}).status_code == 409
    with cred.get_db_session() as db:
        signing.register(db, meta)
    for action in ["use", "publish"]:
        with pytest.raises(ValueError):
            signing.authorize(ANDROID, "test", action)
    assert [e["action"] for e in client.get(url + "/history").json()] == [
        "denied", "denied", "disable", "publish", "use", "migrate"]


def test_p12_storage(client):
    from datetime import datetime, timedelta, timezone
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.serialization import pkcs12
    key = ec.generate_private_key(ec.SECP256R1())
    now = datetime.now(timezone.utc)
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "mock")])
    cert = (x509.CertificateBuilder().issuer_name(name).subject_name(name)
            .public_key(key.public_key()).serial_number(1).not_valid_before(now)
            .not_valid_after(now + timedelta(days=5)).sign(key, hashes.SHA256()))
    data = pkcs12.serialize_key_and_certificates(b"mock", key, cert, None,
                                                serialization.BestAvailableEncryption(b"fake"))
    material = dict(file=base64.b64encode(data).decode(), password="fake", alias="wrong")
    payload = dict(name="STORE", kind="android", material=material, pipelines=["build"])
    rejected = client.post(API, json=payload)
    assert rejected.status_code == 422 and "fake" not in rejected.text
    material["alias"] = "mock"
    row = client.post(API, json=payload).json()
    assert row["status"] == "expiring" and row["fingerprint"] == cert.fingerprint(hashes.SHA256()).hex()
    with pytest.raises(ValueError):
        cred.secret_script(CFG, "task", "true", {"CERT": "$" + "{{ secrets.STORE }}"})
