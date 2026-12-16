
from test_api import H, T0, client  # noqa: F401  (fixture)
from ueba.api import app as appmod
from ueba.policy.engine import PolicyEngine
from ueba.policy.keycloak import KeycloakAdapter, KeycloakError


class FakeKC:
    demo_password, login_url = "pw", "http://login"

    def __init__(self):
        self.calls, self.down = [], False

    def _call(self, *c):
        if self.down:
            raise KeycloakError("down")
        self.calls.append(c)

    def ensure_user(self, u): self._call("ensure", u)
    def update(self, u, **kw): self._call("update", u, kw)
    def require_otp(self, u): self._call("otp", u)
    def logout(self, u): self._call("logout", u)
    def restore(self, u): self._call("restore", u)
    def status(self, u): return {"exists": True, "enabled": True}


def _use(repo):
    kc = FakeKC()
    appmod.app.dependency_overrides[appmod.get_engine] = lambda: PolicyEngine(
        appmod.get_cfg(), repo, KeycloakAdapter(repo, kc), "m1", actor="api")
    return kc


def test_freeze_and_restore_reach_the_identity_system(client):  # noqa: F811
    c, repo = client
    kc = _use(repo)
    try:
        url = "/cases/1/account"
        for _ in range(2):                                  # repeatable within the same event time
            assert c.post(url, json={"action": "freeze"}, headers=H("analyst", "ann", T0)).status_code == 200
            assert c.get("/policy/blast-radius").json()["blocked_accounts"] == 1
            assert c.post(url, json={"action": "restore"}, headers=H("analyst", "ann", T0)).status_code == 200
        assert kc.calls[:3] == [("update", "u1", {"enabled": False}), ("logout", "u1"), ("restore", "u1")]
        assert c.get("/policy/blast-radius").json()["blocked_accounts"] == 0
        assert repo.verify_audit_chain()
        assert c.post(url, json={"action": "freeze"}, headers=H("auditor")).status_code == 403
    finally:
        appmod.app.dependency_overrides.clear()


def test_mfa_request_also_ends_sessions(client):  # noqa: F811
    c, repo = client
    kc = _use(repo)
    try:
        assert c.post("/cases/1/account", json={"action": "require_mfa"}, headers=H("analyst", "ann", T0)).status_code == 200
        assert kc.calls == [("otp", "u1"), ("logout", "u1")]
    finally:
        appmod.app.dependency_overrides.clear()


def test_outage_applies_nothing_and_automation_settings_do_not_block_people(client):  # noqa: F811
    c, repo = client
    kc = _use(repo)
    try:
        url = "/cases/1/account"
        c.put("/policy/mode", json={"mode": "SHADOW"}, headers=H("admin"))
        c.post("/policy/kill-switch", json={"on": True}, headers=H("admin"))
        kc.down = True
        assert c.post(url, json={"action": "freeze"}, headers=H("analyst", "ann", T0)).status_code == 502
        assert c.get("/policy/blast-radius").json()["blocked_accounts"] == 0
        kc.down = False
        assert c.post(url, json={"action": "freeze"}, headers=H("analyst", "ann", T0)).status_code == 200
    finally:
        appmod.app.dependency_overrides.clear()
