"""History detail and re-check, contact form, admin users / share links / messages / system."""
import pytest
from sqlalchemy import func, select

import main
from models import AppSetting, Check, ContactMessage, SharedResult, User, UserSession
from test_feedback_share import TEXT, client, count, sign_up  # noqa: F401  (shared fixture)

PW = "correct horse 42"


def log_in(client, email):
    client.cookies.clear()
    r = client.post("/api/login", json={"email": email, "password": PW})
    assert r.status_code == 200, r.text


@pytest.fixture
def admin(client, monkeypatch):
    monkeypatch.setenv("ADMIN_EMAILS", "boss@example.com")
    sign_up(client, "asha@example.com")
    client.post("/api/verify", json=TEXT)
    client.cookies.clear()
    sign_up(client, "boss@example.com")
    return client


def test_history_detail_paging_and_owner_only(client):
    sign_up(client)
    ids = [client.post("/api/verify", json=TEXT).json()["id"] for _ in range(3)]
    assert [r["id"] for r in client.get("/api/history?limit=2").json()] == ids[::-1][:2]
    assert [r["id"] for r in client.get("/api/history?limit=2&offset=2").json()] == [ids[0]]
    one = client.get(f"/api/history/{ids[0]}").json()
    assert one["checked_text"].startswith("Guyana") and one["link"] is None
    client.cookies.clear()
    sign_up(client, "someone@example.com")
    assert client.get(f"/api/history/{ids[0]}").status_code == 404
    assert client.post(f"/api/history/{ids[0]}/recheck").status_code == 404


def test_recheck_saves_a_new_check(client):
    sign_up(client)
    first = client.post("/api/verify", json=TEXT).json()
    again = client.post(f"/api/history/{first['id']}/recheck")
    assert again.status_code == 200 and again.json()["id"] != first["id"]
    assert again.json()["text"] == first["text"]
    assert count(client, Check) == 2


def test_contact_form_stores_messages_and_ignores_bots(client):
    msg = {"name": "Asha", "email": "asha@example.com", "topic": "wrong-answer",
           "message": "Guyana is in South America, your answer was wrong."}
    assert client.post("/api/contact", json=msg).json() == {"ok": True}
    assert client.post("/api/contact", json={**msg, "website": "http://spam.example"}).json() == {"ok": True}
    assert count(client, ContactMessage) == 1
    assert client.post("/api/contact", json={**msg, "email": "not-an-email"}).status_code == 422
    assert client.post("/api/contact", json={**msg, "topic": "sales"}).status_code == 422


def test_admin_messages_inbox(admin):
    admin.post("/api/contact", json={"name": "Asha", "email": "asha@example.com", "topic": "bug",
                                     "message": "The share button does nothing on my phone."})
    inbox = admin.get("/api/admin/messages").json()
    assert len(inbox) == 1 and inbox[0]["topic"] == "bug" and inbox[0]["signed_in"] is True
    admin.post(f"/api/admin/messages/{inbox[0]['id']}/handled", json={"handled": True})
    assert admin.get("/api/admin/messages").json() == []
    assert len(admin.get("/api/admin/messages?status=handled").json()) == 1
    admin.delete(f"/api/admin/messages/{inbox[0]['id']}")
    assert admin.get("/api/admin/messages?status=all").json() == []


def test_admin_user_list_disable_and_delete(admin):
    listing = admin.get("/api/admin/users").json()
    assert listing["total"] == 2
    asha = next(u for u in listing["users"] if u["email"] == "asha@example.com")
    boss = next(u for u in listing["users"] if u["email"] == "boss@example.com")
    assert asha["checks"] == 1 and boss["is_admin"] is True
    assert admin.get("/api/admin/users?q=ASHA@").json()["total"] == 1
    assert admin.post(f"/api/admin/users/{boss['id']}/disable", json={}).status_code == 400   # not yourself
    assert admin.post(f"/api/admin/users/{asha['id']}/disable", json={"disabled": True}).json()["disabled"] is True
    with admin.session() as db:
        assert db.scalar(select(func.count()).select_from(UserSession).where(UserSession.user_id == asha["id"])) == 0
    admin.cookies.clear()
    r = admin.post("/api/login", json={"email": "asha@example.com", "password": PW})
    assert r.status_code == 403 and "disabled" in r.json()["detail"]
    log_in(admin, "boss@example.com")
    admin.post(f"/api/admin/users/{asha['id']}/disable", json={"disabled": False})
    log_in(admin, "asha@example.com")
    log_in(admin, "boss@example.com")
    assert admin.delete(f"/api/admin/users/{asha['id']}").json() == {"ok": True}
    assert count(admin, User) == 1 and count(admin, Check) == 0


def test_disabled_account_sessions_stop_working(admin):
    asha_id = admin.get("/api/admin/users?q=asha@").json()["users"][0]["id"]
    with admin.session() as db:
        db.get(User, asha_id).disabled = True; db.commit()
    log_in(admin, "boss@example.com")
    admin.cookies.clear()
    assert admin.post("/api/login", json={"email": "asha@example.com", "password": PW}).status_code == 403


def test_admin_share_links_list_and_revoke(admin):
    log_in(admin, "asha@example.com")
    check = admin.get("/api/history").json()[0]
    token = admin.post("/api/share", json={"check_id": check["id"]}).json()["token"]
    log_in(admin, "boss@example.com")
    shares = admin.get("/api/admin/shares").json()
    assert shares[0]["token"] == token and shares[0]["owner"] == "asha@example.com"
    assert shares[0]["answer"] == "Likely FAKE"
    admin.delete(f"/api/admin/shares/{token}")
    assert count(admin, SharedResult) == 0
    assert admin.get(f"/api/shared/{token}").status_code == 404


def test_admin_system_switches(admin, monkeypatch):
    monkeypatch.setattr(main, "SETTINGS", {"web_search": True, "guest_checks": True})
    monkeypatch.setattr(main.detector, "WEB_SEARCH", True)
    s = admin.get("/api/admin/system").json()
    assert s["settings"] == {"web_search": True, "guest_checks": True} and "models" in s
    assert admin.post("/api/admin/settings", json={"web_search": False, "guest_checks": False}).json() == \
        {"web_search": False, "guest_checks": False}
    assert main.detector.WEB_SEARCH is False
    with admin.session() as db:
        assert {r.key: r.value for r in db.scalars(select(AppSetting))} == {"web_search": "0", "guest_checks": "0"}
    admin.cookies.clear()
    status = admin.get("/api/guest").json()
    assert status["remaining"] == 0 and status["paused"] is True
    assert admin.post("/api/verify", json=TEXT).status_code == 403


def test_admin_only(client, monkeypatch):
    monkeypatch.setenv("ADMIN_EMAILS", "boss@example.com")
    sign_up(client)
    for method, path in (("get", "/api/admin/users"), ("get", "/api/admin/shares"), ("get", "/api/admin/messages"),
                         ("get", "/api/admin/system"), ("post", "/api/admin/settings"), ("delete", "/api/admin/users/1")):
        assert getattr(client, method)(path).status_code in (403, 422), path
