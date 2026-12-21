"""Admin overview and feedback inbox; password reset by email link."""
import json
import re

import pytest
from sqlalchemy import create_engine, inspect, select, text

import main
import mailer
from models import CheckEvent, Feedback, PasswordReset, UserSession
from test_feedback_share import TEXT, client, sign_up  # noqa: F401  (shared fixture)


@pytest.fixture
def admin(client, monkeypatch):
    monkeypatch.setenv("ADMIN_EMAILS", "boss@example.com, other@example.com")
    sign_up(client, "boss@example.com")
    return client


def test_admin_pages_need_an_admin(client, monkeypatch):
    monkeypatch.setenv("ADMIN_EMAILS", "boss@example.com")
    assert client.get("/api/admin/overview").status_code == 401
    sign_up(client)
    assert client.get("/api/me").json()["is_admin"] is False
    assert client.get("/api/admin/overview").status_code == 403
    assert client.get("/api/admin/feedback").status_code == 403
    assert client.get("/api/admin/feedback/export").status_code == 403


def test_overview_counts_checks_without_storing_text(admin):
    assert admin.get("/api/me").json()["is_admin"] is True
    admin.post("/api/verify", json=TEXT)
    admin.cookies.clear()
    admin.post("/api/verify", json=TEXT)           # as a guest
    with admin.session() as db:
        events = list(db.scalars(select(CheckEvent)))
    assert sorted(e.guest for e in events) == [False, True]
    assert all(e.ok and e.kind == "text" and e.tone == "fake" for e in events)
    assert "Guyana" not in json.dumps([vars(e) for e in events], default=str)
    admin.post("/api/login", json={"email": "boss@example.com", "password": "correct horse 42"})
    o = admin.get("/api/admin/overview?days=7").json()
    assert o["checks"] == {"total": 2, "ok": 2, "errors": 0, "guests": 1, "users": 1, "active_users": 1}
    assert o["kinds"] == {"text": 2} and o["answers"] == {"fake": 2}
    assert len(o["per_day"]) == 7 and o["per_day"][-1]["users"] == 1 and o["per_day"][-1]["guests"] == 1
    assert o["users"]["total"] == 1 and "system" not in o


def test_failed_checks_count_as_errors(admin, monkeypatch):
    monkeypatch.setattr(main, "analyze_text", lambda text: 1 / 0)
    assert admin.post("/api/verify", json=TEXT).status_code == 503
    assert admin.get("/api/admin/overview").json()["checks"]["errors"] == 1


def test_feedback_inbox_review_and_export(admin):
    result = admin.post("/api/verify", json=TEXT).json()
    admin.post("/api/feedback", json={"check_id": result["id"], "vote": "down", "comment": "It's in South America"})
    inbox = admin.get("/api/admin/feedback").json()
    assert len(inbox) == 1 and inbox[0]["comment"] == "It's in South America" and inbox[0]["kind"] == "text"
    assert inbox[0]["claims"] == [{"claim": "Guyana is in North America.", "label": "REFUTES"}]
    assert admin.post(f"/api/admin/feedback/{inbox[0]['id']}/review", json={"reviewed": True}).json()["reviewed"]
    assert admin.get("/api/admin/feedback").json() == []
    assert len(admin.get("/api/admin/feedback?status=reviewed").json()) == 1
    export = admin.get("/api/admin/feedback/export")
    assert export.headers["content-type"].startswith("application/x-ndjson")
    line = json.loads(export.text.strip())
    assert line["text"].startswith("Guyana") and line["vote"] == "down"
    assert admin.post("/api/admin/feedback/999/review", json={}).status_code == 404


def _reset_link(caplog):
    return re.search(r"/reset#([A-Za-z0-9_-]+)", caplog.text).group(1)


def test_password_reset_flow(client, monkeypatch, caplog):
    monkeypatch.delenv("SMTP_HOST", raising=False)
    sign_up(client)
    client.post("/api/logout")
    assert client.post("/api/password/forgot", json={"email": "nobody@example.com"}).json() == {"ok": True}
    assert "/reset#" not in caplog.text                     # unknown address: nothing happens, same answer
    assert client.post("/api/password/forgot", json={"email": "Asha@Example.com"}).json() == {"ok": True}
    token = _reset_link(caplog)
    with client.session() as db:
        assert db.scalar(select(PasswordReset)).token_hash != token     # only the hash is stored
    assert client.post("/api/password/reset", json={"token": "x" * 30, "password": "new password 1"}).status_code == 400
    r = client.post("/api/password/reset", json={"token": token, "password": "new password 1"})
    assert r.status_code == 200 and r.json()["email"] == "asha@example.com"
    assert client.get("/api/me").status_code == 200                       # logged in on this device
    assert client.post("/api/password/reset", json={"token": token, "password": "another one 2"}).status_code == 400
    client.post("/api/logout")
    assert client.post("/api/login", json={"email": "asha@example.com", "password": "correct horse 42"}).status_code != 200
    assert client.post("/api/login", json={"email": "asha@example.com", "password": "new password 1"}).status_code == 200


def test_reset_logs_out_other_devices_and_expires(client, monkeypatch, caplog):
    sign_up(client)
    client.post("/api/password/forgot", json={"email": "asha@example.com"})
    token = _reset_link(caplog)
    with client.session() as db:
        assert db.scalar(select(UserSession)) is not None
        row = db.scalar(select(PasswordReset)); row.expires = 0; db.commit()
    assert client.post("/api/password/reset", json={"token": token, "password": "new password 1"}).status_code == 400
    caplog.clear()
    client.post("/api/password/forgot", json={"email": "asha@example.com"})
    client.post("/api/password/reset", json={"token": _reset_link(caplog), "password": "new password 1"})
    with client.session() as db:
        assert len(list(db.scalars(select(UserSession)))) == 1           # only the new session


def test_reset_email_is_sent_when_smtp_is_set_up(client, monkeypatch, caplog):
    sent = []
    monkeypatch.setattr(mailer, "send", lambda to, subject, body: sent.append((to, subject, body)) or True)
    monkeypatch.setenv("PUBLIC_URL", "https://verify.example")
    sign_up(client)
    client.post("/api/password/forgot", json={"email": "asha@example.com"})
    assert sent and sent[0][0] == "asha@example.com" and "https://verify.example/reset#" in sent[0][2]
    assert "/reset#" not in caplog.text


def test_new_columns_are_added_to_old_tables(tmp_path):
    import db as database
    engine = create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    with engine.begin() as c:
        c.execute(text("CREATE TABLE feedback (id INTEGER PRIMARY KEY, vote VARCHAR(4), answer VARCHAR(60), "
                       "text TEXT, created FLOAT, check_id INTEGER, result_key VARCHAR(64), user_id INTEGER, comment TEXT)"))
    database.add_missing_columns(engine)
    assert "reviewed" in {col["name"] for col in inspect(engine).get_columns("feedback")}
    database.add_missing_columns(engine)          # running again changes nothing
