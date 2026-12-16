"""Measures the departure-risk watch list per period and scenario. Labels are used only to count."""
import json

from ueba.common.config import path_of
from ueba.common.periods import load_periods
from ueba.evaluation import protocol as pr
from ueba.watch import leave_risk


def evaluate(cfg: dict) -> dict:
    users, d0, hit, entries = leave_risk.run(cfg)
    lab = pr.build_labels(cfg, users, d0, hit.shape[1])
    insiders = {i.ui for i in lab.insiders}
    idx = {u: i for i, u in enumerate(users)}
    out = {}
    for name in load_periods(cfg):
        a, b = lab.periods[name]
        if name == "train":
            a = cfg["periods"]["warmup_days"]
        res = {"days": b - a + 1, "scenario": {}}
        for k in (1, 2, 3):
            ins = [i for i in lab.home(name) if i.scenario == k]
            res["scenario"][k] = {"listed": sum(bool(hit[i.ui, max(i.start, a):min(i.end, b) + 1].any()) for i in ins),
                                  "insiders": len(ins)}
        res["other_users_listed"] = sum(bool(hit[u, a:b + 1].any()) for u in range(len(users)) if u not in insiders)
        other = [e for e in entries if idx[e["user"]] not in insiders and a <= (e["ts"].date() - d0).days <= b]
        res["other_entries_per_day"] = round(len(other) / res["days"], 3)
        out[name] = res
    rep = path_of(cfg, "reports") / "faz4" / "izleme_listesi.json"
    rep.write_text(json.dumps(out, indent=2))
    return out
