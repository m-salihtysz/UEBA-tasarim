"""Shadow-mode report: what the policy engine would have done in the test replay, compared with the answer key.
Labels are touched only here (ueba.evaluation)."""
import csv
import json
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

import pyarrow.parquet as pq

from ueba.common.config import ROOT, path_of
from ueba.common.periods import load_periods
from ueba.evaluation import protocol as pr
from ueba.evaluation.runner import _meta, _write

MODES = ("shadow", "assisted", "autonomous")
COND = ["c1_risk_critical", "c2_high_conf_rule_and_q99", "c3_three_channels", "c4_normal_account", "c5_hourly_limit",
        "c6_kill_switch_off"]


def _rows(path: Path):
    t = pq.read_table(path)
    return t.to_pylist() if t.num_rows else []


def _dt(x):
    return x if isinstance(x, datetime) else datetime.fromisoformat(str(x))


def shadow_report(cfg: dict) -> dict:
    users, d0, D = _meta(cfg)
    labels = pr.build_labels(cfg, users, d0, D)
    by_user = {users[i.ui]: i for i in labels.insiders}
    a, b = load_periods(cfg)["test"]
    rep = path_of(cfg, "features").parent / "replay"
    stats = json.loads((rep / "stats.json").read_text())

    def cls(user: str, t) -> str:
        i = by_user.get(user)
        if i is None:
            return "normal"
        day = (_dt(t).date() - d0).days
        return "insider_in_window" if i.start <= day <= i.end else "insider_outside_window"

    out, summary = {}, {}
    test_home = {users[i.ui] for i in labels.home("test")}
    for m in MODES:
        cases = _rows(rep / m / "cases.parquet")
        acts = _rows(rep / m / "incident_actions.parquet")
        alerts = _rows(rep / m / "alerts.parquet")
        S = {}
        S["cases_opened"] = Counter(cls(c["user_pseudonym"], c["opened_at"]) for c in cases)
        S["alerts"] = len(alerts)
        for name, pred in (("mfa", lambda x: x["action"] == "require_mfa" and x["status"] in ("applied", "would_apply")),
                           ("block_proposals", lambda x: x["action"] == "disable_account"),
                           ("conditions_met_or_applied", lambda x: x["action"] == "disable_account"
                            and x["status"] in ("would_apply", "applied") and "approved" not in (x["reason"] or "")),
                           ("pending_or_would_request", lambda x: x["action"] == "disable_account"
                            and x["status"] in ("pending_approval", "would_request_approval", "expired"))):
            sel = [x for x in acts if pred(x)]
            S[name] = Counter(cls(x["user_pseudonym"], x["ts"]) for x in sel)
            S[name + "_users"] = {k: len({x["user_pseudonym"] for x in sel if cls(x["user_pseudonym"], x["ts"]) == k})
                                  for k in ("insider_in_window", "insider_outside_window", "normal")}
        fails = Counter()
        crit = [x for x in acts if x["action"] == "disable_account"]
        for x in crit:
            c = json.loads(x["conditions"] or "{}")
            for k in COND:
                if k in c and not c[k]:
                    fails[k] += 1
        S["critical_decisions"] = len(crit)
        S["condition_failures"] = dict(fails)
        S["unanswered_critical_cases"] = sum(1 for c in cases if c["unanswered_critical"])
        # insider coverage (home = test)
        cov = {"insiders": len(test_home), "with_case": 0, "with_block_proposal": 0, "with_conditions_met": 0}
        first = {}
        for u in test_home:
            i = by_user[u]
            def hit(rows, key, pred=lambda x: True):
                ts = [(_dt(x[key]).date() - d0).days for x in rows if x["user_pseudonym"] == u and pred(x)]
                return [d for d in ts if i.start <= d <= i.end]
            c1 = hit(cases, "opened_at")
            p1 = hit(acts, "ts", lambda x: x["action"] == "disable_account")
            m1 = hit(acts, "ts", lambda x: x["action"] == "disable_account" and x["status"] in ("would_apply", "applied"))
            cov["with_case"] += bool(c1); cov["with_block_proposal"] += bool(p1); cov["with_conditions_met"] += bool(m1)
            if m1:
                first[u] = min(m1) - i.start
        cov["median_days_to_first_conditions_met"] = float(sorted(first.values())[len(first) // 2]) if first else None
        S["coverage"] = cov
        # blast radius (distinct accounts blocked / would be blocked)
        blocked = [x for x in acts if x["action"] == "disable_account" and x["status"] in ("would_apply", "applied")]
        S["distinct_accounts_blocked"] = len({x["user_pseudonym"] for x in blocked})
        S["blast_radius_share"] = S["distinct_accounts_blocked"] / len(users)
        # per-mode false-block rate
        n_b = sum(S["conditions_met_or_applied"].values())
        S["wrong_block_rate"] = (S["conditions_met_or_applied"].get("normal", 0) / n_b) if n_b else None
        out[m] = S
        summary[m] = S
    rows = []
    for m, S in out.items():
        for k in ("cases_opened", "mfa", "block_proposals", "conditions_met_or_applied", "pending_or_would_request"):
            for c in ("insider_in_window", "insider_outside_window", "normal"):
                rows.append({"mode": m, "measure": k, "target": c, "count": S[k].get(c, 0),
                             "distinct_users": S.get(k + "_users", {}).get(c, "")})
        for k, v in S["condition_failures"].items():
            rows.append({"mode": m, "measure": "condition_failed_on_critical", "target": k, "count": v, "distinct_users": ""})
    _write(ROOT / "reports" / "faz5" / "tablo_golge_mod.csv", rows)
    (ROOT / "reports" / "faz5" / "golge_mod.json").write_text(json.dumps({"stats": stats, "modes": summary}, indent=1, default=str))
    return {"stats": stats, "modes": summary}
