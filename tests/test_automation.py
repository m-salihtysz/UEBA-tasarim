from datetime import datetime, timedelta

from test_api import H, client  # noqa: F401  (fixture)
from test_keycloak import FakeKC
from ueba.api import app as appmod
from ueba.api import automation
from ueba.policy.engine import PolicyEngine
from ueba.policy.keycloak import KeycloakAdapter

T = datetime(2011, 2, 1, 12, 0)


def _world(repo, risk):
    repo.upsert_user("u1", "Clerk", "D", "normal")
    repo.x("UPDATE cases SET last_signal_at = '2011-02-02 00:00:00'")
    for t in ("incident_actions", "case_risk_hourly", "case_evidence"):
        repo.x(f"DELETE FROM {t}")
    repo.x("INSERT INTO case_risk_hourly VALUES (1,%s,%s,0.999,0,0,0,0)", (str(T), risk))
    for rule in (1, 4, 5):                                   # three channels, rule 5 has confidence 1.0
        repo.x("INSERT INTO case_evidence VALUES (1,%s,%s,1,10,10,0)", (str(T - timedelta(hours=1)), rule))
    repo.commit()
    kc = FakeKC()
    return kc, PolicyEngine(appmod.get_cfg(), repo, KeycloakAdapter(repo, kc), "m1", actor="api")


def _step(eng):
    return automation.step(eng, appmod.get_cfg(), T - timedelta(hours=2), T)


def test_critical_risk_asks_mfa_only(client):  # noqa: F811
    _, repo = client
    kc, eng = _world(repo, 75)
    assert _step(eng) == 1 and kc.calls == [("otp", "u1")]
    assert _step(eng) == 0                                   # once a day per case


def test_extreme_risk_freezes_temporarily_and_a_manager_reviews(client):  # noqa: F811
    c, repo = client
    kc, eng = _world(repo, 95)
    assert _step(eng) == 2 and ("update", "u1", {"enabled": False}) in kc.calls
    appmod.app.dependency_overrides[appmod.get_engine] = lambda: eng
    try:
        assert len(c.get("/reviews", headers=H("analyst")).json()) == 1
        url = "/cases/1/account"
        assert c.post(url, json={"action": "restore"}, headers=H("analyst", "ann", T)).status_code == 403
        assert c.post(url, json={"action": "confirm"}, headers=H("analyst", "ann", T)).status_code == 403
        assert c.post(url, json={"action": "confirm"}, headers=H("admin", "boss", T)).status_code == 200
        assert c.get("/reviews", headers=H("analyst")).json() == []
    finally:
        appmod.app.dependency_overrides.clear()


def test_any_missing_condition_or_stop_button_prevents_the_freeze(client):  # noqa: F811
    _, repo = client
    kc, eng = _world(repo, 95)
    repo.upsert_user("u1", "ITAdmin", "D", "admin")          # privileged: MFA only
    assert _step(eng) == 1
    kc, eng = _world(repo, 95)
    eng.set_kill_switch(True, "boss", "admin")
    assert _step(eng) == 0 and kc.calls == []


def test_false_positive_feedback_stops_automation_and_new_actions_reach_the_feed(client):  # noqa: F811
    c, repo = client
    kc, eng = _world(repo, 95)
    for rule in (1, 4, 5):
        repo.add_suppression("u1", rule, T - timedelta(days=1), T + timedelta(days=7), 1)
    assert _step(eng) == 0 and kc.calls == []
    repo.x("DELETE FROM suppressions")
    assert "event: action" not in c.get("/stream?once=true").text      # nothing new since the stream opened
    assert _step(eng) == 2


def test_reopened_account_is_not_frozen_again(client):  # noqa: F811
    c, repo = client
    kc, eng = _world(repo, 95)
    assert _step(eng) == 2
    appmod.app.dependency_overrides[appmod.get_engine] = lambda: eng
    try:
        assert c.post("/cases/1/account", json={"action": "restore"}, headers=H("admin", "boss", T)).status_code == 200
    finally:
        appmod.app.dependency_overrides.clear()
    before = len(kc.calls)
    repo.x("INSERT INTO case_risk_hourly VALUES (1,%s,95,0.999,0,0,0,0)", (str(T + timedelta(hours=1)),))
    assert automation.step(eng, appmod.get_cfg(), T, T + timedelta(hours=1)) == 0 and len(kc.calls) == before
