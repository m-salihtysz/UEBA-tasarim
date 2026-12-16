"""Fills the dashboard read models from the frozen test run + the replay cases: daily user risk series, hourly risk and
rule-evidence windows around each case, SHAP alert cards and the baseline summary. Pseudonymous data only."""
import json
from datetime import datetime, timedelta

import duckdb
import numpy as np

from ueba.anomaly import iforest
from ueba.baseline.peers import month_groups
from ueba.common.config import path_of
from ueba.explain.shap_explain import alert_card
from ueba.policy.config import load_policy_cfg
from ueba.policy.repo import SqlRepo, _dt
from ueba.risk.run import eps_vector, load_world, log
from ueba.risk.scoring import RULE_IDS


def load_demo(cfg: dict, db_url: str, seed: int | None = None, history_days: int = 60) -> dict:
    cfg = load_policy_cfg(cfg)
    seed = cfg["seed"] if seed is None else seed
    runs = path_of(cfg, "features").parent / "runs" / f"seed{seed}"
    z = {k: v for k, v in np.load(runs / "full.npz").items()}
    users, ndays, d0, Xf, _Xb, _g = load_world(cfg)
    repo = SqlRepo.postgres(db_url) if db_url.startswith("postgres") else SqlRepo.sqlite(db_url)
    for t in ("user_risk_daily", "case_risk_hourly", "case_evidence", "alert_cards", "baseline_summary"):
        repo.q(f"SELECT 1 AS x FROM {t} LIMIT 1")
        repo.conn.cursor().execute(f"DELETE FROM {t}")
    rp = repo.get_replay()
    start = datetime.fromisoformat(str(rp.get("demo_start", "2011-01-01 00:00:00")))
    sday = (start.date() - d0).days
    first = max(0, sday - history_days)
    # --- daily risk series (all users, history + replay period) ---
    risk = np.where(z["present"], z["risk"], np.nan)[:, first:]
    def dmax(a):
        with np.errstate(all="ignore"):
            return np.nanmax(np.where(np.isnan(a), -np.inf, a), axis=2)
    dr, dq, db, da = dmax(risk), dmax(np.where(z["present"], z["q"], np.nan)[:, first:]), None, None
    b_full = np.where(z["present"], np.maximum(z["b_fast"], 0.4 * z["b_slow"]), np.nan)[:, first:]
    db = dmax(b_full)
    rows = []
    for ui, u in enumerate(users):
        for j in range(dr.shape[1]):
            if np.isfinite(dr[ui, j]):
                rows.append((u, (d0 + timedelta(days=first + j)).isoformat(), float(dr[ui, j]), float(dq[ui, j]), float(db[ui, j]), None))
    repo.bulk("INSERT INTO user_risk_daily VALUES (%s,%s,%s,%s,%s,%s)", rows)
    log(f"user_risk_daily: {len(rows)} rows")
    # --- per-case windows ---
    uidx = {u: i for i, u in enumerate(users)}
    ev = duckdb.connect().execute(
        f"SELECT * FROM read_parquet('{path_of(cfg, 'features').parent / 'risk' / f'seed{seed}' / 'evidence.parquet'}')").fetchnumpy()
    ev_user = np.array([uidx[u] for u in ev["user_pseudonym"]])
    ev_t = ((ev["h"].astype("datetime64[h]") - np.datetime64(datetime.combine(d0, datetime.min.time()), "h")).astype(int))
    art = iforest.load_artifact(path_of(cfg, "features").parent / "models" / f"iforest-v1-seed{seed}")
    eps = eps_vector(cfg)
    gids = month_groups(str(path_of(cfg, "parquet") / "ldap.parquet"), users, d0, d0 + timedelta(days=ndays - 1), cfg)
    cases = repo.q("SELECT * FROM cases ORDER BY id")
    n_cards = 0
    for c in cases:
        ui = uidx[c["user_pseudonym"]]
        t_open, t_last = _dt(c["opened_at"]), _dt(c["last_signal_at"])
        i0 = int((t_open - datetime.combine(d0, datetime.min.time())) / timedelta(hours=1)) - 48
        i1 = int((t_last - datetime.combine(d0, datetime.min.time())) / timedelta(hours=1)) + 24
        i0, i1 = max(i0, 0), min(i1, ndays * 24 - 1)
        flat = lambda a: a[ui].reshape(-1)
        rk, qq, bf, bs = flat(z["risk"]), flat(z["q"]), flat(z["b_fast"]), flat(z["b_slow"])
        hrs = []
        for t in range(i0, i1 + 1):
            ts = datetime.combine(d0, datetime.min.time()) + timedelta(hours=t)
            hrs.append((c["id"], ts.isoformat(sep=" "), float(rk[t]), float(qq[t]), float(max(bf[t], 0.4 * bs[t])), None, None, None))
        repo.bulk("INSERT INTO case_risk_hourly VALUES (%s,%s,%s,%s,%s,%s,%s,%s)", hrs)
        m = (ev_user == ui) & (ev_t >= i0) & (ev_t <= i1)
        evrows = [(c["id"], (datetime.combine(d0, datetime.min.time()) + timedelta(hours=int(t))).isoformat(sep=" "), int(r), int(n),
                   float(p), float(pu), int(cd))
                  for t, r, n, p, pu, cd in zip(ev_t[m], ev["rule_id"][m], ev["n"][m], ev["points"][m],
                                                ev["points_undamped"][m], ev["chronic_days"][m])]
        repo.bulk("INSERT INTO case_evidence VALUES (%s,%s,%s,%s,%s,%s,%s)", evrows)
        # alert card at the peak-risk hour of the case window (SHAP on the forest; numbers from the baseline)
        win = rk[i0:i1 + 1]
        tp = i0 + int(np.argmax(win))
        d, s = divmod(tp, 24)
        evid = [{"rule": e[2], "time": e[1], "points": round(e[4], 2)} for e in evrows if e[1] <= (datetime.combine(d0, datetime.min.time()) + timedelta(hours=tp)).isoformat(sep=" ")][-8:]
        gid = gids[(d0 + timedelta(days=d)).strftime("%Y-%m")]
        card = alert_card(cfg, art, Xf, eps, gid, d, s, ui, evid, z["exclude"])
        card["peak_hour"] = (datetime.combine(d0, datetime.min.time()) + timedelta(hours=tp)).isoformat(sep=" ")
        card["peak_risk"] = float(rk[tp])
        repo.bulk("INSERT INTO alert_cards (case_id, ts, card) VALUES (%s,%s,%s)", [(c["id"], card["peak_hour"], json.dumps(card, default=str))])
        repo.bulk("INSERT INTO baseline_summary VALUES (%s,%s,%s,%s,%s,%s,%s)",
                  [(c["id"], t["feature"], t["actual"], t["personal_median"], t["peer_median"], t["times_personal"], t["shap"])
                   for t in card["top_features"]])
        n_cards += 1
        if n_cards % 25 == 0:
            log(f"cases {n_cards}/{len(cases)}")
    repo.set_replay("demo_start", start.isoformat(sep=" "))
    repo.commit()
    return {"user_risk_rows": len(rows), "cases": len(cases), "cards": n_cards}
