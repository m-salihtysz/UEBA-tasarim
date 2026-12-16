"""Ablation variants (docs/TASARIM.md section 7). All variants are replays over the stored arrays of the single,
frozen main run (features, baselines, poisoning mask, rule triggers, q); they re-combine, never re-score."""
import copy
from datetime import datetime, timedelta

import duckdb
import numpy as np

from ueba.common.config import path_of
from ueba.features.spec import load_categories
from ueba.risk.calibrate import replay_risk
from ueba.risk.scoring import RULE_IDS, evidence_points

# id -> (name used in the TASARIM list, short key)
VARIANTS = {
    "z_baseline": "(1) yalnızca robust z eşiği tabanı",
    "rules_only": "(2) yalnızca kurallar",
    "if_only": "(3) yalnızca Isolation Forest",
    "weighted_sum": "(4) hibrit, basit ağırlıklı toplam",
    "lambda0": "(5) hibrit, yalnızca hızlı sayaç (λ = 0)",
    "full": "(6) tam tasarım",
    "oracle_hr": "(8) tam tasarım + oracle İK sinyali (sızıntılı)",
    "rule6_cloud": "(9) kural 6 yalnızca bulut/uzaktan erişim kategorileriyle",
    "damping_off": "(10) kronik sönüm kapalı (açık = tam tasarım)",
}
NOT_RUN = {"content": "(7) tam tasarım + içerik öznitelikleri — ÇALIŞTIRILMADI: öznitelik tanımı yok, content ana hatta yok"}


def build_extras(cfg: dict, users: list[str], d0, D: int, events_glob: str, ldap_parquet: str) -> dict:
    """Label-free helper arrays: rule-6 trigger of the cloud/remote-only variant, and the oracle HR exit day."""
    sub = set(cfg["rules"]["rule6_categories_ablation"])
    cats = {d: c for d, c in load_categories(cfg).items() if c in sub}
    con = duckdb.connect()
    con.register("dc", __import__("pyarrow").table({"domain": list(cats), "cat": list(cats.values())}))
    rows = con.execute(f"""
        SELECT user_pseudonym, date_diff('hour', TIMESTAMP '{d0} 00:00:00',
               date_trunc('hour', min(ts) - INTERVAL 1 MICROSECOND) + INTERVAL 1 HOUR) AS t
        FROM (SELECT user_pseudonym, json_extract_string(details, '$.domain') AS dom, ts
              FROM read_parquet('{events_glob}', hive_partitioning=true) WHERE channel = 'http') e
        JOIN dc ON dc.domain = e.dom GROUP BY user_pseudonym, dom""").fetchall()
    uidx = {u: i for i, u in enumerate(users)}
    r6 = np.zeros((len(users), D * 24), dtype=bool)
    for u, t in rows:
        if u in uidx and t < D * 24:
            r6[uidx[u], t] = True
    last = dict(con.execute(f"SELECT user_pseudonym, max(snapshot) FROM read_parquet('{ldap_parquet}') GROUP BY 1").fetchall())
    final = max(last.values())
    exit_day = np.full(len(users), 10**6, dtype=np.int64)
    for u, snap in last.items():
        if u in uidx and snap != final:
            y, m = int(snap[:4]), int(snap[5:])
            nxt = datetime(y + m // 12, m % 12 + 1, 1).date()               # first day after the last snapshot month
            exit_day[uidx[u]] = (nxt - d0).days
    return {"rule6_cloud": r6.reshape(len(users), D, 24), "exit_day": exit_day}


def _evidence_series(cfg: dict, trig: np.ndarray) -> np.ndarray:
    """Hourly evidence points p_e = base x confidence / n (no chronic damping), summed over rules."""
    U, D = trig.shape[:2]
    cat = cfg["rules"]["catalog"]
    base = np.array([cat[r]["points"] * cat[r]["confidence"] for r in RULE_IDS])[None, :]
    buf, ptr = np.zeros((24, U, len(RULE_IDS)), dtype=bool), 0
    out = np.zeros((U, D, 24), dtype=np.float32)
    for d in range(D):
        for s in range(24):
            buf[ptr] = trig[:, d, s]
            ptr = (ptr + 1) % 24
            out[:, d, s] = evidence_points(trig[:, d, s], buf.sum(0), 0.0, base, None).sum(1)
    return out


def _rolling(a: np.ndarray, w: int, how: str) -> np.ndarray:
    """Trailing window over the flattened (day, hour) time axis, including the current hour."""
    U, D, H = a.shape
    flat = a.reshape(U, D * H)
    if how == "sum":
        c = np.cumsum(np.concatenate([np.zeros((U, 1)), flat], axis=1), axis=1)
        idx = np.arange(1, D * H + 1)
        return (c[:, idx] - c[:, np.maximum(idx - w, 0)]).reshape(U, D, H)
    out = flat.copy()
    for k in range(1, w):
        out[:, k:] = np.maximum(out[:, k:], flat[:, :-k])
    return out.reshape(U, D, H)


def variant_hourly(name: str, cfg: dict, arr: dict, extras: dict) -> np.ndarray:
    """Hourly score (U, D, 24) of an ablation variant; absent users are masked by the caller."""
    trig, q = arr["trig"], arr["q"]
    c = cfg["risk"]["chronic_c"] if cfg["risk"]["chronic_damping"] else None
    if name == "full":
        return arr["risk"]
    if name == "damping_off":
        return replay_risk(cfg, trig, q, None)
    if name == "rules_only":
        return replay_risk(cfg, trig, np.zeros_like(q), c)
    if name == "lambda0":
        c0 = copy.deepcopy(cfg)
        c0["risk"]["lambda_slow"] = 0.0
        return replay_risk(c0, trig, q, c)
    if name == "if_only":
        return arr["score"]
    if name == "z_baseline":
        return arr["zmax"]
    if name == "weighted_sum":
        w = cfg["evaluation"]["weighted_sum"]
        pts = _rolling(_evidence_series(cfg, trig), int(w["rule_window_hours"]), "sum")
        qmax = _rolling(np.nan_to_num(q), 24, "max")
        return w["rule"] * np.minimum(100.0, pts) + w["anomaly"] * 100.0 * qmax
    if name == "rule6_cloud":
        t2 = trig.copy()
        j = RULE_IDS.index(6)
        t2[..., j] = extras["rule6_cloud"] & arr["present"]
        return replay_risk(cfg, t2, q, c)
    if name == "oracle_hr":
        h = cfg["evaluation"]["oracle_hr"]
        U, D = trig.shape[:2]
        t = (np.arange(D)[:, None] * 24 + np.arange(24)[None, :])[None]          # hours since d0
        left = extras["exit_day"][:, None, None] * 24 - t
        f = np.where((left > 0) & (left <= h["horizon_days"] * 24), h["factor"], 1.0)
        return np.minimum(100.0, arr["risk"] * f)
    raise KeyError(name)
