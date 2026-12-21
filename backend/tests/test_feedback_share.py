"""Feedback buttons and share links, for signed-in users and guests."""
import os
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
os.environ["FACTCHECK_WARMUP"] = "0"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import auth
import main
from db import Base, get_db
from models import Feedback, SharedResult

RESULT = {"verdict": "Not evaluated", "probability": 0.5, "overall_verdict": "Mostly refuted",
          "plain": {"tone": "fake", "answer": "Likely FAKE", "summary": "Trusted sources contradict this."},
          "claims": [{"claim": "Guyana is in North America.", "label": "REFUTES", "evidence": []}]}
TEXT = {"text": "Guyana is located in North America, next to Canada."}


@pytest.fixture
def client(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False)

    def db():
        with Session() as session:
            yield session

    main.app.dependency_overrides[get_db] = db
    auth._hits.clear()
    main._guest_results.clear()
    monkeypatch.setattr(main.detector, "analyze", Mock(side_effect=lambda *a, **k: dict(RESULT)))
    with TestClient(main.app) as test_client:
        test_client.session = Session
        yield test_client
    main.app.dependency_overrides.clear()
    auth._hits.clear()


def sign_up(client, email="asha@example.com"):
    r = client.post("/api/signup", json={"name": "Asha", "email": email, "password": "correct horse 42"})
    assert r.status_code == 200, r.text


def count(client, model):
    with client.session() as db:
        return db.scalar(select(func.count()).select_from(model))


def test_guest_can_rate_and_change_the_vote(client):
    result = client.post("/api/verify", json=TEXT).json()
    assert result["result_key"]
    r = client.post("/api/feedback", json={"result_key": result["result_key"], "vote": "up"})
    assert r.json() == {"ok": True, "vote": "up"}
    client.post("/api/feedback", json={"result_key": result["result_key"], "vote": "down", "comment": "It is in South America"})
    with client.session() as db:
        rows = list(db.scalars(select(Feedback)))
    assert len(rows) == 1                       # a second vote replaces the first
    assert rows[0].vote == "down" and rows[0].comment == "It is in South America"
    assert rows[0].answer == "Likely FAKE" and rows[0].text.startswith("Guyana is located")


def test_made_up_or_expired_result_keys_are_refused(client):
    assert client.post("/api/feedback", json={"result_key": "not-a-real-key", "vote": "up"}).status_code == 410
    assert client.post("/api/share", json={"result_key": "not-a-real-key"}).status_code == 410


def test_vote_must_be_up_or_down(client):
    key = client.post("/api/verify", json=TEXT).json()["result_key"]
    assert client.post("/api/feedback", json={"result_key": key, "vote": "maybe"}).status_code == 422


def test_shared_result_is_public_frozen_and_private_fields_removed(client):
    key = client.post("/api/verify", json=TEXT).json()["result_key"]
    first = client.post("/api/share", json={"result_key": key}).json()
    assert first["path"] == f"/r/{first['token']}"
    assert client.post("/api/share", json={"result_key": key}).json()["token"] == first["token"]   # same link

    client.cookies.clear()   # anyone with the link, no cookies
    shared = client.get(f"/api/shared/{first['token']}").json()
    assert shared["answer"] == "Likely FAKE" and shared["text"] == TEXT["text"]
    assert not {"id", "guest", "result_key", "timing"} & shared.keys()
    assert shared["shared"]["views"] == 1
    assert client.get(f"/api/shared/{first['token']}").json()["shared"]["views"] == 2
    assert client.get("/api/shared/doesnotexist").status_code == 404


def test_user_can_rate_and_share_only_their_own_checks(client):
    sign_up(client)
    check = client.post("/api/verify", json=TEXT).json()
    assert check["id"] and "result_key" not in check
    assert client.post("/api/feedback", json={"check_id": check["id"], "vote": "down"}).status_code == 200
    assert client.post("/api/share", json={"check_id": check["id"]}).status_code == 200

    client.cookies.clear()
    sign_up(client, "ravi@example.com")
    assert client.post("/api/feedback", json={"check_id": check["id"], "vote": "up"}).status_code == 404
    assert client.post("/api/share", json={"check_id": check["id"]}).status_code == 404


def test_deleting_a_check_or_account_removes_its_share_link_and_feedback(client):
    sign_up(client)
    first = client.post("/api/verify", json=TEXT).json()
    second = client.post("/api/verify", json=TEXT).json()
    for check in (first, second):
        client.post("/api/feedback", json={"check_id": check["id"], "vote": "down"})
    token = client.post("/api/share", json={"check_id": first["id"]}).json()["token"]
    client.post("/api/share", json={"check_id": second["id"]})

    client.delete(f"/api/history/{first['id']}")
    assert client.get(f"/api/shared/{token}").status_code == 404
    assert count(client, Feedback) == 1 and count(client, SharedResult) == 1

    assert client.post("/api/me/delete", json={"password": "correct horse 42"}).status_code == 200
    assert count(client, Feedback) == 0 and count(client, SharedResult) == 0


@pytest.mark.skipif(not main.DIST.exists(), reason="the built site is needed for page responses")
def test_shared_page_carries_the_answer_in_link_preview_tags(client):
    key = client.post("/api/verify", json={"text": 'Guyana is in "North America" <script>alert(1)</script> today.'}).json()["result_key"]
    token = client.post("/api/share", json={"result_key": key}).json()["token"]
    page = client.get(f"/r/{token}").text
    assert '<meta property="og:title" content="Likely FAKE: Guyana is in &quot;North America&quot; &lt;script&gt;' in page
    assert "<script>alert(1)</script>" not in page
    assert '<div id="root">' in page
    assert client.get("/r/unknowntoken1").status_code == 200   # the app shows "not found" itself
