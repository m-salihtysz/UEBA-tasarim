"""Peer groups from LDAP: chain of levels, first level with >= min_size members; previous month's snapshot."""
from datetime import date

import duckdb
import numpy as np


def _month_shift(ym: str, k: int) -> str:
    y, m = int(ym[:4]), int(ym[5:])
    t = y * 12 + (m - 1) - k
    return f"{t // 12}-{t % 12 + 1:02d}"


def assign_groups(rows: list[dict], chain: list[list[str]], min_size: int) -> dict[str, tuple]:
    """rows: LDAP snapshot dicts with user_pseudonym + attribute columns. Returns user -> group key."""
    out = {}
    counts = [{} for _ in chain]
    for r in rows:
        for i, cols in enumerate(chain):
            k = tuple(r[c] for c in cols)
            counts[i][k] = counts[i].get(k, 0) + 1
    for r in rows:
        for i, cols in enumerate(chain):
            k = tuple(r[c] for c in cols)
            if counts[i][k] >= min_size or i == len(chain) - 1:
                out[r["user_pseudonym"]] = (i, k)
                break
    return out


def month_groups(ldap_parquet: str, users: list[str], first: date, last: date, cfg: dict) -> dict[str, np.ndarray]:
    """month 'YYYY-MM' -> int group id per user (-1: user absent from the lagged snapshot)."""
    b = cfg["baseline"]
    lag, chain, min_size = b["ldap_lag_months"], b["peer_chain"], b["peer_min_size"]
    con = duckdb.connect()
    snaps = {r[0] for r in con.execute(f"SELECT DISTINCT snapshot FROM read_parquet('{ldap_parquet}')").fetchall()}
    uidx = {u: i for i, u in enumerate(users)}
    out, cur = {}, first.replace(day=1)
    while cur <= last:
        ym = f"{cur.year}-{cur.month:02d}"
        snap = _month_shift(ym, lag)
        gid = np.full(len(users), -1, dtype=np.int64)
        if snap in snaps:
            cur_rows = con.execute(f"SELECT * FROM read_parquet('{ldap_parquet}') WHERE snapshot = ?", [snap])
            cols = [d[0] for d in cur_rows.description]
            rows = [dict(zip(cols, r)) for r in cur_rows.fetchall()]
            groups = assign_groups(rows, chain, min_size)
            ids = {}
            for u, g in groups.items():
                if u in uidx:
                    gid[uidx[u]] = ids.setdefault(g, len(ids))
        out[ym] = gid
        cur = date(cur.year + cur.month // 12, cur.month % 12 + 1, 1)
    return out
