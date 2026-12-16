from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from ueba.api import app as appmod
from ueba.policy.adapter import MockAdapter
from ueba.policy.engine import PolicyEngine, Signal
from ueba.policy.repo import SqlRepo

T0 = datetime(2011, 2, 1, 10, 0)


@pytest.fixture
def client():
    repo = SqlRepo.sqlite()
    appmod._state.update({"repo": repo, "cfg": None})
    repo.upsert_user("u1", "Clerk", "D", "normal")
    eng = PolicyEngine(appmod.get_cfg(), repo, MockAdapter(repo), "m1")
    eng.set_mode("ASSISTED", "root", "admin", T0)
    eng.on_hour(T0, [Signal("u1", 95.0, 1.0, 3, True, {5, 1}, {5}, [])])
    repo.commit()
    return TestClient(appmod.app), repo


def H(role, actor="x", t=None):
    h = {"X-Role": role, "X-Actor": actor}
    if t:
        h["X-Event-Time"] = t.isoformat()
    return h


def test_health_and_default_mode():
    appmod._state.update({"repo": SqlRepo.sqlite(), "cfg": None})
    c = TestClient(appmod.app)
    assert c.get("/health").json() == {"status": "ok"}
    assert c.get("/policy/mode").json()["mode"] == "SHADOW"


def test_mode_and_kill_switch_need_admin_and_are_audited(client):
    c, repo = client
    assert c.put("/policy/mode", json={"mode": "AUTONOMOUS"}, headers=H("analyst")).status_code == 403
    assert c.put("/policy/mode", json={"mode": "AUTONOMOUS"}, headers=H("admin", "root")).json() == {"mode": "AUTONOMOUS"}
    assert c.put("/policy/mode", json={"mode": "BOGUS"}, headers=H("admin")).status_code == 400
    assert c.post("/policy/kill-switch", json={"on": True}, headers=H("admin", "root")).json() == {"kill_switch": True}
    log = c.get("/audit", headers=H("auditor")).json()
    assert log["chain_ok"] and {"set_mode", "kill_switch"} <= {e["action"] for e in log["entries"]}
    assert c.get("/audit", headers=H("analyst")).status_code == 403


def test_case_approve_appeal_review_flow(client):
    c, repo = client
    cases = c.get("/cases", headers=H("analyst")).json()
    assert len(cases) == 1
    cid = cases[0]["id"]
    detail = c.get(f"/cases/{cid}", headers=H("analyst")).json()
    assert detail["actions"] and detail["alerts"][0]["model_version"] == "m1"
    assert c.post(f"/cases/{cid}/approve", headers=H("auditor", t=T0 + timedelta(minutes=5))).status_code == 403
    assert c.post(f"/cases/{cid}/approve", headers=H("analyst", "ann", T0 + timedelta(minutes=5))).json() == {"result": "applied"}
    ap = c.post(f"/cases/{cid}/appeal", json={"reason": "not me"}, headers=H("analyst", "ann", T0 + timedelta(hours=1))).json()
    assert ap["evidence"]
    assert c.post(f"/appeals/{ap['appeal_id']}/review", json={"decision": "overturn", "note": "ok"},
                  headers=H("admin", "root", T0 + timedelta(hours=2))).json() == {"result": "overturn"}
    assert c.get("/audit", headers=H("auditor")).json()["chain_ok"]
    assert c.get("/policy/blast-radius").json()["blocked_accounts"] == 0
    assert c.post(f"/cases/{cid}/feedback", json={"label": "true_positive"}, headers=H("analyst")).status_code == 200
    assert c.get("/cases/999", headers=H("analyst")).status_code == 404


def test_demo_replay_cursor_and_stream(client):
    c, repo = client
    repo.set_replay("last_event_time", "2011-02-02 00:00:00")
    repo.set_replay("demo_start", "2011-02-01 00:00:00")
    st = c.post("/replay/start", json={"speed": "max"}).json()
    assert st["speed"] == "max" and st["event_time"] == "2011-02-02 00:00:00"      # max jumps to the end
    assert c.post("/replay/seek", json={"to": "2011-02-01 09:00:00"}).json()["event_time"].startswith("2011-02-01 09:00")
    assert c.post("/replay/pause").json()["running"] is False
    assert c.post("/replay/start", json={"speed": "7x"}).status_code == 400
    clock = c.get("/replay/clock").json()
    assert {"event_time", "system_time"} <= set(clock)
    assert c.get("/cases?as_of=cursor", headers=H("analyst")).json() == []            # case opens at 10:00, cursor is 09:00
    c.post("/replay/seek", json={"to": "2011-02-01 11:00:00"})
    assert len(c.get("/cases?as_of=cursor", headers=H("analyst")).json()) == 1
    r = c.get("/stream?once=true")
    assert r.headers["content-type"].startswith("text/event-stream") and "event: clock" in r.text
    assert c.get("/appeals", headers=H("analyst")).json() == []
    assert c.get("/users/u1/risk", headers=H("analyst")).json() == []
    assert c.get("/cases/1/card", headers=H("analyst")).status_code == 404
    assert "risk" in c.get("/cases/1/timeline", headers=H("analyst")).json()
