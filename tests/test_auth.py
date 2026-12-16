import time

from test_api import H, T0, client  # noqa: F401  (fixture)
from test_keycloak import _use
from ueba.api import app as appmod
from ueba.api import auth


def _login(c, username, role):
    auth.sessions[username] = {"username": username, "name": username, "role": role, "id_token": "",
                               "expires": time.time() + 60}
    c.cookies.set(auth.COOKIE, username)


def test_login_required_and_headers_ignored(client, monkeypatch):  # noqa: F811
    c, _ = client
    monkeypatch.setenv("UEBA_AUTH", "keycloak")
    assert c.get("/health").status_code == 200
    assert c.get("/cases", headers=H("admin")).status_code == 401 and c.get("/replay/clock").status_code == 401
    _login(c, "analist", "analyst")
    assert c.get("/cases").status_code == 200
    assert c.put("/policy/mode", json={"mode": "AUTONOMOUS"}, headers=H("admin", "root")).status_code == 403
    auth.sessions.clear()


def test_privileged_accounts_and_separation_of_duties(client, monkeypatch):  # noqa: F811
    c, repo = client
    repo.upsert_user("u1", "ITAdmin", "D", "admin")
    repo.commit()
    _use(repo)
    monkeypatch.setenv("UEBA_AUTH", "keycloak")
    try:
        url = "/cases/1/account"
        _login(c, "analist", "analyst")
        assert c.post(url, json={"action": "freeze"}).status_code == 403
        assert c.post("/cases/1/approve").status_code == 403
        _login(c, "yonetici", "admin")
        assert c.post(url, json={"action": "freeze"}).status_code == 200
        _login(c, "analist", "analyst")
        aid = c.post("/cases/1/appeal", json={"reason": "ben degildim"}).json()["appeal_id"]
        _login(c, "yonetici", "admin")
        assert c.post(f"/appeals/{aid}/review", json={"decision": "overturn"}).status_code == 403
        _login(c, "yonetici2", "admin")
        assert c.post(f"/appeals/{aid}/review", json={"decision": "overturn"}).status_code == 200
        _login(c, "denetci", "auditor")
        assert c.post(url, json={"action": "freeze"}).status_code == 403 and c.get("/audit").status_code == 200
        assert "password" not in c.get(url).json()
    finally:
        appmod.app.dependency_overrides.clear()
        auth.sessions.clear()


def test_auditor_cannot_write_and_analyst_cannot_undo_a_manager(client, monkeypatch):  # noqa: F811
    c, repo = client
    _use(repo)
    monkeypatch.setenv("UEBA_AUTH", "keycloak")
    try:
        url = "/cases/1/account"
        _login(c, "denetci", "auditor")
        assert c.post("/replay/pause").status_code == 403 and c.post(url, json={"action": "create"}).status_code == 403
        _login(c, "yonetici", "admin")
        repo.audit(None, "yonetici", "admin", "login", "session", {})
        assert c.post(url, json={"action": "freeze"}).status_code == 200
        _login(c, "analist", "analyst")
        assert c.post(url, json={"action": "restore"}).status_code == 403
        aid = c.post("/cases/1/appeal", json={"reason": "ben degildim"}).json()["appeal_id"]
        assert repo.audit_log(1)[0]["actor"] == "analist"
        _login(c, "yonetici", "admin")
        assert c.post(url, json={"action": "restore"}).status_code == 400          # open appeal
        assert c.get("/appeals").json()[0]["own_block"] is True
        _login(c, "yonetici2", "admin")
        assert c.get("/appeals").json()[0]["own_block"] is False
        assert c.post(f"/appeals/{aid}/review", json={"decision": "overturn"}).status_code == 200
    finally:
        appmod.app.dependency_overrides.clear()
        auth.sessions.clear()
