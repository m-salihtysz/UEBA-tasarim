"""Per-seed calibration (validation-only, label-free): chronic-damping c, poisoning threshold, q re-calibration.

pass 1  unmasked, ECDF0            -> daily max-risk distribution -> poisoning threshold (percentile of the effective
                                      training period); c selected by replaying the stored triggers (no re-scoring)
pass 2  masked (threshold), ECDF0  -> validation anomaly scores of the masked loop -> ECDF1
pass 3  masked (threshold), ECDF1  -> final descriptive numbers (train/validation only)
"""
import copy
import json
import time
from datetime import timedelta

import numpy as np

from ueba.anomaly import iforest
from ueba.common.periods import effective_train, load_periods
from ueba.risk.engine import CHANNELS, RiskEngine
from ueba.risk.offline import run_offline
from ueba.risk.scoring import RULE_CHANNEL, RULE_IDS, evidence_points


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def replay_risk(cfg: dict, trig: np.ndarray, q: np.ndarray, c: float | None) -> np.ndarray:
    """Risk from stored triggers and q with chronic parameter c (same formulas as ScoringCore; unmasked)."""
    U, D = trig.shape[:2]
    cat = cfg["rules"]["catalog"]
    base = np.array([cat[r]["points"] * cat[r]["confidence"] for r in RULE_IDS])[None, :]
    chan_of_rule = np.array([[RULE_CHANNEL[r] == ch for ch in CHANNELS] for r in RULE_IDS])
    win = int(cfg["risk"]["chronic_window_days"])
    eng, buf, ptr = RiskEngine(cfg, U), np.zeros((24, U, len(RULE_IDS)), dtype=bool), 0
    rule_day = np.zeros((U, len(RULE_IDS), D), dtype=bool)
    risk = np.zeros((U, D, 24), dtype=np.float32)
    for d in range(D):
        days = rule_day[:, :, max(0, d - win):d].sum(2).astype(float)
        for s in range(24):
            t = trig[:, d, s]
            buf[ptr] = t
            ptr = (ptr + 1) % 24
            n = buf.sum(0)
            pts_r = evidence_points(t, n, days, base, c)
            rule_day[:, :, d] |= t
            chan = (t[:, :, None] & chan_of_rule[None]).any(1)
            risk[:, d, s] = eng.step(pts_r.sum(1), chan, q[:, d, s])["risk"]
    return risk


def daily_counts(risk: np.ndarray, days: slice, thr: float) -> np.ndarray:
    """Users per day whose daily maximum risk reaches thr."""
    return (np.nanmax(risk[:, days], axis=2) >= thr).sum(0)


def select_c(cfg: dict, trig, q, val: slice) -> tuple[float, list[dict]]:
    """Largest c on the grid (weakest damping) whose validation median daily user count <= the budget.
    Falls back to the strongest damping if none qualifies. The whole table is returned for the report."""
    thr, budget = cfg["risk"]["threshold_medium"], cfg["calibration"]["budget_users_per_day"]
    table = []
    for c in [None] + list(cfg["calibration"]["c_grid"]):
        cnt = daily_counts(replay_risk(cfg, trig, q, c), val, thr)
        table.append({"c": c, "median": float(np.median(cnt)), "p90": float(np.percentile(cnt, 90)),
                      "max": int(cnt.max())})
        log(f"c={c}: median {table[-1]['median']} p90 {table[-1]['p90']}")
    ok = [r["c"] for r in table if r["c"] is not None and r["median"] <= budget]
    return (max(ok) if ok else min(cfg["calibration"]["c_grid"])), table


def _sl(cfg: dict, d0, a, b) -> slice:
    return slice((a - d0).days, (b - d0).days + 1)


def calibrate(cfg: dict, art: dict, Xf, Xb, gids, d0, eps, select: bool, seed: int) -> dict:
    """Runs the 3 passes. Returns the calibration record (artifact meta additions) and the final grid."""
    cal = cfg["calibration"]
    tr_a, tr_b = effective_train(cfg)
    va, vb = load_periods(cfg)["validation"]
    tr, val = _sl(cfg, d0, tr_a, tr_b), _sl(cfg, d0, va, vb)
    days = range(0, val.stop)                                   # nothing beyond the validation period is scored here
    out = {"seed": seed}

    log("pass 1: unmasked scoring (ECDF0)")
    c1 = copy.deepcopy(cfg)
    c1["baseline"]["poison_risk_threshold"] = 1e18
    c1["risk"]["chronic_damping"] = False
    r1 = run_offline(c1, art, Xf, Xb, gids, d0, eps, days=days, keep_trig=True)
    if select:
        c, table = select_c(cfg, r1["trig"], r1["q"], val)
        out["c_table"] = table
    else:
        c = cfg["risk"]["chronic_c"]
    out["chronic_c"] = c
    risk1 = replay_risk(cfg, r1["trig"], r1["q"], c if cfg["risk"]["chronic_damping"] else None)
    dmax = np.nanmax(risk1[:, tr], axis=2)
    thr = float(np.percentile(dmax, cal["poison_percentile"]))
    out["poison_threshold"] = thr
    out["poison_pass1_share_ge_thr"] = float((dmax >= thr).mean())
    log(f"c={c}, poisoning threshold (P{cal['poison_percentile']} of daily max risk) = {thr:.3f}")

    cfg2 = copy.deepcopy(cfg)
    cfg2["baseline"]["poison_risk_threshold"] = thr
    cfg2["risk"]["chronic_c"] = c
    log("pass 2: masked scoring (ECDF0) -> recalibration scores")
    r2 = run_offline(cfg2, art, Xf, Xb, gids, d0, eps, days=days)
    sc = r2["score"][:, val][~np.isnan(r2["score"][:, val])]
    grid1 = iforest.ecdf_grid(sc)
    out["recalibration_rows"] = int(sc.size)
    art1 = {**art, "grid": grid1}

    log("pass 3: masked scoring (ECDF1) -> final numbers")
    r3 = run_offline(cfg2, art1, Xf, Xb, gids, d0, eps, days=days, keep_trig=True)
    out["val_arrays"] = r3
    out["final"] = describe(cfg2, r3, tr, val)
    out["grid"] = grid1
    return out


def describe(cfg: dict, r: dict, tr: slice, val: slice) -> dict:
    """Descriptive numbers for the effective training and validation periods only."""
    thr = cfg["risk"]["threshold_medium"]
    res = {}
    for name, sl in (("train_effective", tr), ("validation", val)):
        risk = r["risk"][:, sl]
        dm = np.nanmax(risk, axis=2)
        cnt = (dm >= thr).sum(0)
        cnt80 = (dm >= cfg["risk"]["threshold_critical"]).sum(0)
        ex = r["exclude"][:, sl]
        hi = risk >= thr
        slow = (0.4 * r["b_slow"][:, sl] > r["b_fast"][:, sl]) & hi
        q = r["q"][:, sl]
        pres = ~np.isnan(r["score"][:, sl])
        res[name] = {
            "users_ge_medium_per_day": {"median": float(np.median(cnt)), "p90": float(np.percentile(cnt, 90)),
                                        "max": int(cnt.max())},
            "users_ge_critical_per_day": {"median": float(np.median(cnt80)), "p90": float(np.percentile(cnt80, 90))},
            "mask_share_user_days": float(ex.mean()),
            "users_masked_over_30pct": int((ex.mean(1) > 0.30).sum()),
            "q_ge_0.99_share": float((q[pres] >= 0.99).mean()), "q_ge_0.95_share": float((q[pres] >= 0.95).mean()),
            "slow_counter_share_of_risk_ge_medium_hours": float(slow.sum() / max(hi.sum(), 1)),
        }
    e = r["evidence"]
    t = e[:, 1].astype(int) // 24
    per_rule = {}
    for rid in RULE_IDS:
        m = (e[:, 2] == rid) & (t >= val.start) & (t < val.stop)
        if m.sum():
            und, dmp = e[m, 5].sum(), e[m, 4].sum()
            per_rule[int(rid)] = {"triggers": int(m.sum()), "points_undamped": float(und), "points_damped": float(dmp),
                                  "reduction_pct": float(100 * (1 - dmp / und)),
                                  "share_triggers_damped_over_half": float((e[m, 6] > cfg["risk"]["chronic_c"]).mean()),
                                  "mad_zero_share": float(e[m, 7].mean()), "peer_fallback_share": float(e[m, 8].mean())}
    res["validation_per_rule"] = per_rule
    return res
