"""Departure-risk watch list from the pseudonymous event store: hits per user-day and the list entries."""
from datetime import date, datetime, timedelta

import duckdb
import numpy as np
import yaml

from ueba.common.config import ROOT, path_of
from ueba.watch.surge import SurgeState

BK = "date_trunc('hour', ts - INTERVAL 1 MICROSECOND) + INTERVAL 1 HOUR"      # ceil to the full hour, as the features


def load_params() -> dict:
    return yaml.safe_load((ROOT / "config" / "watchlist.yaml").read_text())


def scan(params: dict, career: np.ndarray, usb: np.ndarray) -> tuple[np.ndarray, list[dict]]:
    """career, usb: (U, D, 24) counts. Returns hit (U, D) and one entry per episode (quiet_days apart)."""
    U, D = career.shape[:2]
    state = SurgeState(params, U, D)
    hit = np.zeros((U, D), dtype=bool)
    last = np.full(U, -10**6)
    entries = []
    for d in range(D):
        for s in range(24):
            run, recent = state.step(d, career[:, d, s], usb[:, d, s])
            now = (usb[:, d, s] > 0) & run & recent
            for u in np.nonzero(now & ~hit[:, d])[0]:
                if d - last[u] > params["quiet_days"]:
                    lo = max(0, d - params["surge_lookback_days"] + 1)
                    sd = lo + int(np.nonzero(state.surged[u, lo:d + 1])[0][-1])            # latest surge day
                    entries.append({"u": int(u), "d": d, "h": s, "surge_day": sd,
                                    "visits": int(state.career[u, max(0, sd - state.win + 1):sd + 1].sum()),
                                    "usual": round(float(state.usual[u, sd]), 1), "usb_days": state.run})
                last[u] = d
            hit[:, d] |= now
    return hit, entries


def load_counts(cfg: dict, params: dict, until: date | None = None) -> tuple[list[str], date, np.ndarray, np.ndarray]:
    """(users, d0, career, usb) from the events parquet; `until` (exclusive) limits what is read."""
    con = duckdb.connect()
    con.execute(f"SET memory_limit='{cfg['duckdb']['memory']}'; SET threads={cfg['duckdb']['threads']}")
    con.execute(f"SET temp_directory='{path_of(cfg, 'tmp')}'")
    ev = f"read_parquet('{path_of(cfg, 'parquet') / 'events' / '*' / '*.parquet'}')"
    where = f"ts < TIMESTAMP '{until} 00:00:00'" if until else "true"
    users = [r[0] for r in con.execute(f"SELECT DISTINCT user_pseudonym FROM {ev} WHERE {where} ORDER BY 1").fetchall()]
    d0, d1 = con.execute(f"SELECT min(ts)::DATE, max(ts)::DATE FROM {ev} WHERE {where}").fetchone()
    D = (d1 - d0).days + 1
    idx = {u: i for i, u in enumerate(users)}
    t0 = datetime.combine(d0, datetime.min.time())
    domains = ", ".join(f"'{x}'" for x in params["career_domains"])
    out = []
    for cond in (f"channel = 'http' AND json_extract_string(details, '$.domain') IN ({domains})",
                 "channel = 'device' AND event_type = 'Connect'"):
        a = np.zeros((len(users), D, 24), dtype=np.float32)
        for u, h, n in con.execute(f"SELECT user_pseudonym, {BK} AS h, count(*) FROM {ev} "
                                   f"WHERE {where} AND {cond} GROUP BY ALL").fetchall():
            t = (h - t0) // timedelta(hours=1)
            if t < D * 24:
                a[idx[u], t // 24, t % 24] = n
        out.append(a)
    return users, d0, out[0], out[1]


def run(cfg: dict, until: date | None = None):
    params = load_params()
    users, d0, career, usb = load_counts(cfg, params, until)
    hit, entries = scan(params, career, usb)
    t0 = datetime.combine(d0, datetime.min.time())
    for e in entries:
        e["user"] = users[e.pop("u")]
        e["ts"] = t0 + timedelta(days=e.pop("d"), hours=e.pop("h"))
        e["surge_day"] = t0 + timedelta(days=e["surge_day"])
    return users, d0, hit, entries


def store(repo, entries: list[dict], since: date) -> int:
    rows = [(e["user"], repo._ts(e["ts"]), repo._ts(e["surge_day"]), e["visits"], e["usual"], e["usb_days"])
            for e in entries if e["ts"].date() >= since]
    repo.conn.cursor().execute("DELETE FROM watchlist")
    repo.bulk("INSERT INTO watchlist VALUES (%s, %s, %s, %s, %s, %s)", rows)
    repo.commit()
    return len(rows)
