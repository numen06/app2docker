"""AI enrollment tests use isolated accounts, without starting a worker."""
import hashlib
import io
import zipfile
from concurrent.futures import ThreadPoolExecutor

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend import ai_connect as ai, app_key_manager, auth
from backend.models import AppKey, Base, CliCredential, TeamMember, User

URL = "/api/ai-connect/tickets"
CLAIM = "/api/ai-connect/exchange"
FORM = {"team_id": "team", "mode": "api-key", "name": "test", "days": 7}


@pytest.fixture()
def setup(tmp_path, monkeypatch):
    engine = create_engine("sqlite:///" + str(tmp_path / "db"))
    session = sessionmaker(bind=engine)
    Base.metadata.create_all(engine, tables=[m.__table__ for m in
        (User, TeamMember, ai.Ticket, CliCredential, AppKey)])
    with session() as db:
        db.add(User(user_id="uid", username="test", password_hash="unused", enabled=True))
        db.add(TeamMember(team_id="team", user_id="uid"))
        db.commit()
    for m in [ai, app_key_manager]:
        monkeypatch.setattr(m, "get_db_session", session)
    monkeypatch.setattr(ai.OperationLogger, "log", lambda *a: None)
    app = FastAPI()
    app.include_router(ai.router, prefix="/api")
    client = TestClient(app, base_url="https://testserver")
    client.headers["Authorization"] = "Bearer " + auth.create_token("test", "uid")
    yield client, session
    engine.dispose()


def test_ticket_bound_to_login_team_and_expiry(setup):
    client, session = setup
    assert client.post(URL, json=FORM, headers={"Authorization": ""}).status_code == 401
    assert client.post(URL, json=FORM, headers={"Origin": "https://other"}).status_code == 403
    assert client.post(URL, json=dict(FORM, team_id="other")).status_code == 403
    assert client.post(URL, json=dict(FORM, days=999)).status_code == 422
    old = client.post(URL, json=FORM).json()
    current = client.post(URL, json=FORM).json()
    assert client.post(CLAIM, json=dict(mode="api-key", code=old["code"])).status_code == 410
    with session() as db:
        ticket = db.query(ai.Ticket).one()
        assert ticket.digest == hashlib.sha256(current['code'].encode()).hexdigest()
        ticket.deadline = 1
        db.commit()
    assert client.post(CLAIM, json=dict(mode="api-key", code=current["code"])).status_code == 410
    current = client.post(URL, json=FORM).json()
    assert client.delete(URL + "/" + current["id"]).json()["cancelled"]
    assert client.post(CLAIM, json=dict(mode="api-key", code=current["code"])).status_code == 410
    current = client.post(URL, json=FORM).json()
    with session() as db:
        db.query(TeamMember).delete()
        db.commit()
    assert client.post(CLAIM, json=dict(mode="api-key", code=current["code"])).status_code == 403
    with session() as db:
        assert db.query(AppKey).count() == 0


def test_exchange_once_and_revoke(setup):
    client, session = setup
    ticket = client.post(URL, json=FORM).json()
    assert client.post(CLAIM, json=dict(code=ticket["code"], mode="certificate", public_key="x")).status_code == 410
    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(lambda _: client.post(CLAIM, json=dict(code=ticket["code"], mode="api-key")), range(4)))
    assert sorted(r.status_code for r in results) == [200, 410, 410, 410]
    success = next(r for r in results if r.status_code == 200)
    assert success.headers["Cache-Control"] == "no-store"
    key = success.json()["api_key"]
    assert client.get(URL + "/" + ticket["id"]).json() == {"state":"claimed"}
    assert client.post(URL, json=FORM, headers={"Authorization":"Bearer " + key}).status_code == 401
    assert len(app_key_manager.get_user_app_keys("uid")) == 1
    item = app_key_manager.validate_app_key(key)
    assert item["user_id"] == "uid"
    app_key_manager.delete_app_key(item["key_id"], "uid")
    assert not app_key_manager.validate_app_key(key)


def test_cert_and_bundle(setup):
    client, session = setup
    ticket = client.post(URL, json=dict(FORM, mode="certificate")).json()
    raw = client.get("/api/ai-connect/cli.pyz").content
    assert hashlib.sha256(raw).hexdigest() == ticket["sha256"]
    assert set(zipfile.ZipFile(io.BytesIO(raw)).namelist()) == {
        "__main__.py", "cli.py", "SKILL.md", "references/cli.md", "agents/openai.yaml"}
    payload = dict(code=ticket["code"], mode="certificate", public_key="invalid")
    assert client.post(CLAIM, json=payload).status_code == 400
    payload["public_key"] = Ed25519PrivateKey.generate().public_key().public_bytes(
        serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH).decode()
    result = client.post(CLAIM, json=payload).json()
    assert set(result) == {"credential_id", "team_id", "auth_mode"}
    assert client.post(CLAIM, json=payload).status_code == 410
    with session() as db:
        assert db.query(CliCredential).one().credential_id == result["credential_id"]
        assert db.query(AppKey).count() == 0
