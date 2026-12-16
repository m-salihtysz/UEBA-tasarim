import json
from datetime import datetime, timedelta

import pytest

from ueba.common.config import load_config
from ueba.policy import appeals
from ueba.policy.adapter import MockAdapter
from ueba.policy.config import account_class, load_policy_cfg
from ueba.policy.engine import PolicyEngine, Signal, idem_key
from ueba.policy.rbac import Forbidden
from ueba.policy.repo import SqlRepo

CFG = load_policy_cfg(load_config())
T0 = datetime(2011, 2, 1, 10, 0)


def make(mode="AUTONOMOUS", admin=()):
    repo = SqlRepo.sqlite()
    repo.set_state("mode", mode)
    for u in ("u1", "u2", "u3", "u4"):
        repo.upsert_user(u, "ITAdmin" if u in admin else "Clerk", "D", "admin" if u in admin else "normal")
    ad = MockAdapter(repo)
    return PolicyEngine(CFG, repo, ad, "iforest-test"), repo, ad


def sig(user="u1", risk=90.0, qmax=1.0, k=3, hc=True, rules=(5, 1, 4), new=(5,)):
    return Signal(user, risk, qmax, k, hc, set(rules), set(new), [{"rule": r} for r in rules])


def status(repo, action="disable_account"):
    return [a["status"] for a in repo.export("incident_actions") if a["action"] == action]


def test_shadow_is_the_default_mode_and_applies_nothing():
    repo = SqlRepo.sqlite()
    eng = PolicyEngine(CFG, repo, MockAdapter(repo))
    assert eng.mode == "SHADOW" and not eng.kill_switch
    eng.on_hour(T0, [sig()])
    assert status(repo) == ["would_apply"] and status(repo, "require_mfa") == ["would_apply"]
    assert eng.adapter.calls == 0


def test_autonomous_blocks_only_when_all_six_conditions_hold():
    eng, repo, ad = make("AUTONOMOUS")
    eng.on_hour(T0, [sig()])
    assert status(repo) == ["applied"] and ad.calls == 2                      # MFA + block
    c = json.loads(repo.export("incident_actions")[-1]["conditions"])
    assert len(c) == 6 and all(c.values())


@pytest.mark.parametrize("name,kw", [
    ("c1 risk below critical", {"risk": CFG["policy"]["threshold_critical"] - 1}),
    ("c2 no high-confidence rule", {"hc": False}),
    ("c2 q below 0.99", {"qmax": 0.98}),
    ("c3 fewer than 3 channels", {"k": 2}),
])
def test_each_missing_condition_stops_the_autonomous_block(name, kw):
    eng, repo, ad = make("AUTONOMOUS")
    eng.on_hour(T0, [sig(**kw)])
    assert "applied" not in status(repo), name
    assert ad.repo.q("SELECT count(*) AS n FROM adapter_calls WHERE action = 'disable_account'")[0]["n"] == 0


def test_admin_account_never_blocked_autonomously():
    eng, repo, ad = make("AUTONOMOUS", admin=("u1",))
    eng.on_hour(T0, [sig("u1")])
    assert status(repo) == ["pending_approval"]                               # c4: analyst approval always


def test_hourly_limit_of_two_autonomous_blocks():
    eng, repo, ad = make("AUTONOMOUS")
    eng.on_hour(T0, [sig("u1", risk=99), sig("u2", risk=95), sig("u3", risk=91)])
    st = {a["user_pseudonym"]: a["status"] for a in repo.export("incident_actions") if a["action"] == "disable_account"}
    assert st == {"u1": "applied", "u2": "applied", "u3": "pending_approval"}   # c5: third one goes to the analyst
    eng.on_hour(T0 + timedelta(hours=2), [sig("u4", risk=99)])
    assert [a["status"] for a in repo.export("incident_actions") if a["user_pseudonym"] == "u4" and a["action"] == "disable_account"] == ["applied"]


def test_kill_switch_stops_everything_and_is_audited():
    eng, repo, ad = make("AUTONOMOUS")
    eng.set_kill_switch(True, "root", "admin", T0)
    eng.on_hour(T0, [sig()])
    assert set(status(repo) + status(repo, "require_mfa")) == {"skipped_kill_switch"} and ad.calls == 0
    eng.set_kill_switch(False, "root", "admin", T0 + timedelta(hours=1))
    assert [a for a in repo.audit_log() if a["action"] == "kill_switch"].__len__() == 2
    eng.set_kill_switch(True, "root", "admin", T0)
    ASSISTED, r2, _ = make("ASSISTED")
    ASSISTED.on_hour(T0, [sig()])
    ASSISTED.set_kill_switch(True, "root", "admin", T0)
    assert ASSISTED.approve(1, "ann", "analyst", T0 + timedelta(minutes=5)) == "kill_switch"


def test_idempotency_same_window_applies_once():
    eng, repo, ad = make("AUTONOMOUS")
    eng.on_hour(T0, [sig()])
    n = ad.calls
    eng.on_hour(T0 + timedelta(hours=1), [sig()])                             # same case, same day, same action
    assert ad.calls == n and len(status(repo)) == 1
    assert idem_key(1, "disable_account", T0) == idem_key(1, "disable_account", T0 + timedelta(hours=5))
    assert idem_key(1, "disable_account", T0) != idem_key(1, "disable_account", T0 + timedelta(days=1))
    assert ad.disable_account("u1", status and repo.export("incident_actions")[-1]["idempotency_key"], T0).duplicate


def test_assisted_pending_approval_timeout_and_fallback_to_mfa():
    eng, repo, ad = make("ASSISTED")
    eng.on_hour(T0, [sig()])
    a = [x for x in repo.export("incident_actions") if x["action"] == "disable_account"][0]
    assert a["status"] == "pending_approval" and a["expires_at"] == (T0 + timedelta(minutes=30)).isoformat(sep=" ")
    assert status(repo, "require_mfa") == ["applied"]
    eng.on_hour(T0 + timedelta(hours=1), [])                                  # 30 min (event clock) passed, nobody answered
    assert status(repo) == ["expired"] and repo.get_case(1)["unanswered_critical"] == 1
    assert ad.repo.q("SELECT count(*) AS n FROM adapter_calls WHERE action = 'disable_account'")[0]["n"] == 0


def test_assisted_approve_in_time_and_rbac():
    eng, repo, ad = make("ASSISTED")
    eng.on_hour(T0, [sig()])
    with pytest.raises(Forbidden):
        eng.approve(1, "mallory", "auditor", T0 + timedelta(minutes=5))
    assert eng.approve(1, "ann", "analyst", T0 + timedelta(minutes=10)) == "applied"
    assert status(repo) == ["applied"] and [x for x in repo.audit_log() if x["action"] == "approve"]
    eng2, repo2, _ = make("ASSISTED")
    eng2.on_hour(T0, [sig()])
    assert eng2.approve(1, "ann", "analyst", T0 + timedelta(minutes=45)) == "expired"
    eng3, repo3, _ = make("ASSISTED")
    eng3.on_hour(T0, [sig()])
    assert eng3.reject(1, "ann", "analyst", T0 + timedelta(minutes=3)) == "rejected" and status(repo3) == ["rejected"]


def test_one_case_per_user_and_assisted_medium_gets_mfa_only():
    eng, repo, ad = make("ASSISTED")
    eng.on_hour(T0, [sig("u1", risk=50, k=1, hc=False, rules=(1,), new=(1,))])
    eng.on_hour(T0 + timedelta(hours=1), [sig("u1", risk=55, k=1, hc=False, rules=(1,), new=(1,))])
    eng.on_hour(T0 + timedelta(hours=2), [sig("u1", risk=95)])
    assert len(repo.export("cases")) == 1 and len(repo.export("alerts")) >= 2
    assert status(repo, "require_mfa") == ["applied"] and status(repo) == ["pending_approval"]
    assert all(a["model_version"] == "iforest-test" for a in repo.export("alerts"))


def test_case_closes_after_72_quiet_hours():
    eng, repo, ad = make("ASSISTED")
    eng.on_hour(T0, [sig("u1", risk=50, rules=(1,), new=(1,), hc=False, k=1)])
    eng.on_hour(T0 + timedelta(hours=73), [])
    assert repo.get_case(1)["status"] == "closed"


def test_appeal_overturn_restores_account_and_suppresses_rules():
    eng, repo, ad = make("AUTONOMOUS")
    eng.on_hour(T0, [sig()])
    out = appeals.submit_appeal(repo, 1, "u1", "analyst", "I was on a business trip", T0 + timedelta(hours=2))
    assert out["evidence"] and {"rules", "model_version"} <= set(out["evidence"][0])
    with pytest.raises(Forbidden):
        appeals.review_appeal(repo, ad, out["appeal_id"], "ann", "analyst", "overturn", "", T0, 7)
    assert appeals.review_appeal(repo, ad, out["appeal_id"], "rev", "admin", "overturn", "ok", T0 + timedelta(hours=3), 7) == "overturn"
    assert status(repo) == ["reverted"] and repo.get_appeal(out["appeal_id"])["status"] == "overturned"
    assert repo.export("feedback_labels")[0]["label"] == "false_positive"
    assert repo.active_suppressions("u1", T0 + timedelta(days=3)) == {1, 4, 5}
    assert repo.active_suppressions("u1", T0 + timedelta(days=8)) == set()       # 7 days only
    n = len(repo.export("incident_actions"))
    eng.on_hour(T0 + timedelta(days=1), [sig()])                                  # all recent rules suppressed
    assert len(repo.export("incident_actions")) == n
    assert appeals.review_appeal(repo, ad, out["appeal_id"], "rev", "admin", "uphold", "", T0, 7) == "already_decided"


def test_appeal_uphold_and_requires_an_applied_block():
    eng, repo, ad = make("ASSISTED")
    eng.on_hour(T0, [sig()])
    with pytest.raises(ValueError):
        appeals.submit_appeal(repo, 1, "u1", "analyst", "why", T0)                  # only pending approval, nothing blocked
    eng.approve(1, "ann", "analyst", T0 + timedelta(minutes=5))
    ap = appeals.submit_appeal(repo, 1, "u1", "analyst", "why", T0 + timedelta(hours=1))["appeal_id"]
    assert appeals.review_appeal(repo, ad, ap, "rev", "admin", "uphold", "evidence stands", T0, 7) == "uphold"
    assert status(repo) == ["applied"] and repo.get_appeal(ap)["status"] == "upheld"


def test_feedback_creates_label_and_time_limited_suppression_not_a_global_threshold():
    eng, repo, ad = make("ASSISTED")
    eng.on_hour(T0, [sig()])
    thr = (eng.med, eng.crit)
    appeals.submit_feedback(repo, 1, "ann", "analyst", "false_positive", "benign", T0, 7)
    assert (eng.med, eng.crit) == thr and repo.export("suppressions")
    with pytest.raises(Forbidden):
        appeals.submit_feedback(repo, 1, "x", "auditor", "false_positive", "", T0, 7)


def test_audit_trail_is_hash_chained_and_detects_tampering():
    eng, repo, ad = make("AUTONOMOUS")
    eng.set_mode("ASSISTED", "root", "admin", T0)
    eng.on_hour(T0, [sig()])
    assert len(repo.audit_log()) >= 3 and repo.verify_audit_chain()
    repo.x("UPDATE audit_log SET actor = 'mallory' WHERE id = 1")
    repo.x("UPDATE audit_log SET details = replace(details, 'ASSISTED', 'SHADOW') WHERE id = 1")
    assert not repo.verify_audit_chain()


def test_audit_detects_edits_to_the_displayed_columns():
    for edit in ("actor = 'mallory'", "role = 'analyst'", "action = 'nothing'", "target = 'case:99'",
                 "ts_event = NULL", "ts_system = '2000-01-01 00:00:00'"):
        eng, repo, ad = make("AUTONOMOUS")
        eng.set_mode("ASSISTED", "root", "admin", T0)
        assert repo.verify_audit_chain()
        repo.x(f"UPDATE audit_log SET {edit} WHERE id = 1")
        assert not repo.verify_audit_chain(), edit


def test_blast_radius_counts_applied_blocks_only():
    eng, repo, ad = make("AUTONOMOUS")
    repo.set_state("total_users", 4)
    eng.on_hour(T0, [sig("u1"), sig("u2")])
    br = repo.blast_radius()
    assert br["blocked_accounts"] == 2 and br["mfa_required"] == 2 and br["blocked_share"] == 0.5


def test_account_class_mapping():
    assert account_class("ITAdmin", CFG["policy"]["account_classes"]) == "admin"
    assert account_class("Salesman", CFG["policy"]["account_classes"]) == "normal"
