"""Guest mode: two free checks without an account, then a sign-up prompt (HTTP 403)."""
import os
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
os.environ["FACTCHECK_WARMUP"] = "0"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import auth
import main
from db import Base, get_db

RESULT = {"verdict": "Not evaluated", "probability": 0.5, "claims": [], "overall_verdict": "Not enough evidence"}
TEXT = {"text": "The Eiffel Tower is located in Paris, France."}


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
    analyze = Mock(return_value=dict(RESULT))
    monkeypatch.setattr(main.detector, "analyze", analyze)
    with TestClient(main.app) as test_client:
        test_client.analyze = analyze
        yield test_client
    main.app.dependency_overrides.clear()
    auth._hits.clear()


def test_guest_gets_two_free_checks_then_a_sign_up_prompt(client):
    assert client.get("/api/guest").json() == {"limit": 2, "used": 0, "remaining": 2, "paused": False}

    first = client.post("/api/verify", json=TEXT)
    assert first.status_code == 200
    assert first.json()["guest"] == {"limit": 2, "used": 1, "remaining": 1}
    assert first.json()["id"] is None  # not saved to any history

    second = client.post("/api/verify", json=TEXT)
    assert second.json()["guest"]["remaining"] == 0

    third = client.post("/api/verify", json=TEXT)
    assert third.status_code == 403
    assert "Create a free account or log in" in third.json()["detail"]
    assert client.analyze.call_count == 2
    assert client.get("/api/guest").json()["remaining"] == 0


def test_failed_guest_check_does_not_use_a_free_check(client, monkeypatch):
    monkeypatch.setattr(main.articles, "fetch_article", Mock(
        side_effect=main.articles.ArticleError("The page could not be opened (HTTP 404).")
    ))
    assert client.post("/api/verify", json={"url": "https://news.example/missing"}).status_code == 422
    assert client.get("/api/guest").json()["remaining"] == 2


def test_new_browser_on_the_same_ip_is_capped_per_day(client, monkeypatch):
    monkeypatch.setattr(main, "GUEST_IP_DAILY", 3)
    for _ in range(2):
        assert client.post("/api/verify", json=TEXT).status_code == 200
    client.cookies.clear()  # a "new" browser (or cleared cookies)
    assert client.post("/api/verify", json=TEXT).status_code == 200
    assert client.get("/api/guest").json()["remaining"] == 0
    assert client.post("/api/verify", json=TEXT).status_code == 403


def test_logged_in_users_have_no_guest_limit(client):
    signup = client.post("/api/signup", json={
        "name": "Test User", "email": "test@example.test", "password": "a-long-test-password",
    })
    assert signup.status_code == 200
    for _ in range(3):
        response = client.post("/api/verify", json=TEXT)
        assert response.status_code == 200
        assert "guest" not in response.json() and response.json()["id"]
    assert len(client.get("/api/history").json()) == 3


def test_health_page_and_security_headers(client):
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert set(response.json()) >= {"models_loaded", "wikipedia_local", "uptime_seconds"}
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "DENY"


def _plain(tone, answer):
    return {**RESULT, "overall_verdict": "Mostly refuted", "plain": {"tone": tone, "answer": answer, "summary": ""}}


def test_history_and_dashboard_show_the_answer_the_user_saw(client):
    client.post("/api/signup", json={"name": "Test User", "email": "answers@example.test", "password": "a-long-test-password"})
    for result in (_plain("fake", "SATIRE: not real news"), _plain("real", "Likely REAL"),
                   {**RESULT, "overall_verdict": "Mixed"}):   # an older check saved without a plain answer
        client.analyze.return_value = dict(result)
        shown = client.post("/api/verify", json=TEXT).json()
        assert shown["answer"] and shown["timing"]["seconds"] >= 0

    rows = client.get("/api/history").json()
    assert [(r["answer"], r["answer_tone"]) for r in rows] == [
        ("Partly FALSE", "mixed"), ("Likely REAL", "real"), ("SATIRE: not real news", "fake")]
    stats = client.get("/api/stats").json()
    assert stats["total"] == 3
    assert stats["answers"] == {"real": 1, "fake": 1, "mixed": 1, "unclear": 0}
    assert stats["recent"][0]["answer"] == "Partly FALSE"


def test_guest_result_carries_answer_and_timing(client):
    body = client.post("/api/verify", json=TEXT).json()
    assert body["answer"] == "Can't tell" and body["answer_tone"] == "unclear"
    assert body["timing"]["seconds"] >= 0
