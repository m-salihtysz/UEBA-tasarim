"""Policy engine (docs/TASARIM.md section 4): SHADOW (default) / ASSISTED / AUTONOMOUS, six autonomous conditions,
kill switch, idempotent actions through an ActionAdapter, one case per user, 30-minute analyst timeout (event clock)."""
import hashlib
from dataclasses import dataclass, field
from datetime import datetime, timedelta

MODES = ("SHADOW", "ASSISTED", "AUTONOMOUS")


@dataclass
class Signal:
    """What the scoring side knows about a user at event time t."""
    user: str
    risk: float
    qmax: float                     # highest q over the last 24 hours
    k: int                          # distinct evidence channels over the last 72 hours
    high_conf_24h: bool             # a confidence-1.0 rule fired in the last 24 hours
    rules_72h: set = field(default_factory=set)
    new_rules: set = field(default_factory=set)       # rules that fired in this very hour
    evidence: list = field(default_factory=list)


def idem_key(case_id: int, action: str, t: datetime) -> str:
    """hash(case, action, window) with a one-day window: the same action for the same case is applied once a day."""
    return hashlib.sha256(f"{case_id}|{action}|{t.date()}".encode()).hexdigest()[:32]


class PolicyEngine:
    def __init__(self, cfg: dict, repo, adapter, model_version: str = "unknown", actor: str = "policy-engine"):
        self.cfg, self.repo, self.adapter, self.model_version, self.actor = cfg, repo, adapter, model_version, actor
        p = cfg["policy"]
        self.med, self.crit = p["threshold_medium"], p["threshold_critical"]
        self.timeout = timedelta(minutes=p["assisted_timeout_minutes"])
        self.max_per_hour, self.min_channels, self.q_min = p["autonomous_max_per_hour"], p["autonomous_min_channels"], p["autonomous_q"]
        self.supp_days = p["suppression_days"]
        self.close_after = timedelta(hours=p.get("case_close_hours", 72))
        if repo.get_state("mode") is None:
            repo.set_state("mode", p["mode"])
        if repo.get_state("kill_switch") is None:
            repo.set_state("kill_switch", False)

    # --- state ---
    @property
    def mode(self) -> str:
        return self.repo.get_state("mode")

    @property
    def kill_switch(self) -> bool:
        return bool(self.repo.get_state("kill_switch"))

    def set_mode(self, mode: str, actor: str, role: str, t: datetime | None = None) -> None:
        if mode not in MODES:
            raise ValueError(mode)
        old = self.mode
        self.repo.set_state("mode", mode)
        self.repo.audit(t, actor, role, "set_mode", "policy", {"from": old, "to": mode})

    def set_kill_switch(self, on: bool, actor: str, role: str, t: datetime | None = None) -> None:
        self.repo.set_state("kill_switch", bool(on))
        self.repo.audit(t, actor, role, "kill_switch", "policy", {"on": bool(on)})

    # --- hourly entry point ---
    def on_hour(self, t: datetime, signals: list[Signal]) -> None:
        self.expire_pending(t)
        for s in sorted(signals, key=lambda s: -s.risk):
            self._handle(t, s)
        self._close_stale(t)

    def level_of(self, risk: float) -> str:
        return "critical" if risk >= self.crit else "medium" if risk >= self.med else "none"

    def conditions(self, t: datetime, s: Signal, account_class: str) -> dict:
        """The six autonomous conditions (all must hold)."""
        recent = self.repo.count_blocks_since(t - timedelta(hours=1))
        return {"c1_risk_critical": s.risk >= self.crit,
                "c2_high_conf_rule_and_q99": bool(s.high_conf_24h and s.qmax >= self.q_min),
                "c3_three_channels": s.k >= self.min_channels,
                "c4_normal_account": account_class == "normal",
                "c5_hourly_limit": recent < self.max_per_hour,
                "c6_kill_switch_off": not self.kill_switch}

    def _handle(self, t: datetime, s: Signal) -> None:
        supp = self.repo.active_suppressions(s.user, t)
        if s.rules_72h and not (s.rules_72h - supp):
            return                                                     # every recent rule is suppressed (false-positive feedback)
        level = self.level_of(s.risk)
        if level == "none":
            return
        case = self.repo.open_case(s.user)
        mode = self.mode
        if case is None:
            case = self.repo.new_case(s.user, t, mode, s.risk, level)
            self.repo.audit(t, self.actor, "system", "case_opened", f"case:{case['id']}", {"user": s.user, "risk": s.risk})
        rank = {"none": 0, "medium": 1, "critical": 2}
        upd = {"last_signal_at": t, "max_risk": max(case["max_risk"] or 0, s.risk)}
        escalated = rank[level] > rank.get(case["max_level"], 0)
        if escalated:
            upd["max_level"] = level
        self.repo.update_case(case["id"], **upd)
        last = self.repo.last_alert_ts(case["id"])
        if escalated or last is None or (s.new_rules - supp) and (last is None or last < t):
            self.repo.add_alert(case["id"], s.user, t, s.risk, level, self.model_version,
                                {"rules": sorted(s.rules_72h - supp), "new": sorted(s.new_rules), "qmax": s.qmax,
                                 "channels": s.k, "items": s.evidence[-8:]})
        self._act(t, s, case, level)

    # --- actions ---
    def _act(self, t: datetime, s: Signal, case: dict, level: str) -> None:
        mode, ks = self.mode, self.kill_switch
        cls = self.repo.user_class(s.user)
        cid = case["id"]
        if level == "medium" or level == "critical":
            self._mfa(t, s, cid, mode, ks, shadow_only=(mode == "SHADOW"))
        if level != "critical":
            return
        conds = self.conditions(t, s, cls)
        autonomous_ok = all(conds.values())
        key = idem_key(cid, "disable_account", t)
        if mode == "SHADOW":
            status = "would_apply" if autonomous_ok else "would_request_approval"
            self.repo.add_action(cid, s.user, t, mode, "disable_account", status,
                                 "autonomous (simulated)" if autonomous_ok else "analyst approval (simulated)", conds, True, key)
        elif mode == "AUTONOMOUS" and autonomous_ok:
            if self.repo.add_action(cid, s.user, t, mode, "disable_account", "applied", "autonomous", conds, True, key):
                self.adapter.disable_account(s.user, key, t)
                self.repo.audit(t, self.actor, "system", "disable_account", f"case:{cid}", {"mode": mode, "conditions": conds})
        else:                                                       # ASSISTED, or AUTONOMOUS with a failed condition
            why = "kill switch" if ks else "analyst approval"
            self.repo.add_action(cid, s.user, t, mode, "disable_account", "skipped_kill_switch" if ks else "pending_approval",
                                 why, conds, True, key, expires_at=None if ks else t + self.timeout)

    def _mfa(self, t, s, cid, mode, ks, shadow_only=False) -> None:
        key = idem_key(cid, "require_mfa", t)
        if shadow_only:
            self.repo.add_action(cid, s.user, t, mode, "require_mfa", "would_apply", "shadow", {}, True, key)
        elif ks:
            self.repo.add_action(cid, s.user, t, mode, "require_mfa", "skipped_kill_switch", "kill switch", {}, True, key)
        else:
            if self.repo.add_action(cid, s.user, t, mode, "require_mfa", "applied", "medium risk", {}, True, key):
                self.adapter.require_mfa(s.user, key, t)
                self.repo.audit(t, self.actor, "system", "require_mfa", f"case:{cid}", {"mode": mode})

    def expire_pending(self, t: datetime) -> None:
        """30 minutes (event clock) without an analyst answer: no block, fall back to an MFA request and flag the case."""
        for a in self.repo.pending_expired(t):
            self.repo.set_action(a["id"], "expired", t, "no analyst answer")
            self.repo.update_case(a["case_id"], unanswered_critical=1)
            self.repo.audit(t, self.actor, "system", "approval_expired", f"case:{a['case_id']}", {"action_id": a["id"]})
            key = idem_key(a["case_id"], "require_mfa", t)
            if self.kill_switch:
                self.repo.add_action(a["case_id"], a["user_pseudonym"], t, self.mode, "require_mfa", "skipped_kill_switch",
                                     "fallback", {}, True, key)
            elif self.repo.add_action(a["case_id"], a["user_pseudonym"], t, self.mode, "require_mfa", "applied",
                                      "fallback after unanswered critical", {}, True, key):
                self.adapter.require_mfa(a["user_pseudonym"], key, t)

    def _close_stale(self, t: datetime) -> None:
        for c in self.repo.stale_open_cases(t - self.close_after):
            self.repo.update_case(c["id"], status="closed", closed_at=t)
            self.repo.audit(t, self.actor, "system", "case_closed", f"case:{c['id']}", {"reason": "risk below medium for 72h"})

    # --- analyst decisions ---
    def approve(self, case_id: int, analyst: str, role: str, t: datetime) -> str:
        from ueba.policy.rbac import require
        require(role, "approve")
        pend = [a for a in self.repo.actions_of(case_id) if a["status"] == "pending_approval"]
        if not pend:
            return "nothing_pending"
        a = pend[-1]
        if self.kill_switch:
            self.repo.audit(t, analyst, role, "approve_refused_kill_switch", f"case:{case_id}", {})
            return "kill_switch"
        from ueba.policy.engine import _dt
        if t > _dt(a["expires_at"]):
            self.expire_pending(t)
            return "expired"
        self.adapter.disable_account(a["user_pseudonym"], a["idempotency_key"], t)
        self.repo.set_action(a["id"], "applied", t, f"approved by {analyst}")
        self.repo.audit(t, analyst, role, "approve", f"case:{case_id}", {"action_id": a["id"]})
        return "applied"

    def reject(self, case_id: int, analyst: str, role: str, t: datetime, note: str = "") -> str:
        from ueba.policy.rbac import require
        require(role, "approve")
        pend = [a for a in self.repo.actions_of(case_id) if a["status"] == "pending_approval"]
        if not pend:
            return "nothing_pending"
        self.repo.set_action(pend[-1]["id"], "rejected", t, note or f"rejected by {analyst}")
        self.repo.audit(t, analyst, role, "reject", f"case:{case_id}", {"action_id": pend[-1]["id"], "note": note})
        return "rejected"


def _dt(x):
    from ueba.policy.repo import _dt as f
    return f(x)
