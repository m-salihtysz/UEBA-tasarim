"""Faz 2 pipeline: hourly features -> daily baselines (user + peer) -> rule evidence. Look-ahead free by construction."""
import json
import time
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from ueba.baseline.peers import month_groups
from ueba.baseline.robust import day_baselines, peer_z
from ueba.common.config import path_of
from ueba.common.duck import connect
from ueba.features.batch import build_hourly
from ueba.features.spec import BUCKETS, FEATURES
from ueba.features.tensors import load_tensor
from ueba.rules.catalog import rule_triggers

RULE_B = ["logon_off", "concurrent", "foreign_pc", "usb_off", "file_usb", "email_ext_mb", "new_ext_rcpt", "new_signal_domains", "file"]


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def run(cfg: dict, events_glob: str, ldap_parquet: str, out_dir: Path, db_file: Path | None = None,
        exclude_fn=None) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    con = connect(cfg, db_file)
    con.execute(f"CREATE OR REPLACE VIEW events AS SELECT * FROM read_parquet('{events_glob}', hive_partitioning=true)")
    log("batch hourly features")
    meta = build_hourly(con, cfg, "events")
    users, d0, D = meta["users"], meta["d0"], meta["ndays"]
    U, F = len(users), len(FEATURES)
    log(f"grid: {U} users x {D} days; writing hourly parquet")
    con.execute(f"COPY (SELECT *, strftime(h, '%Y-%m') AS month FROM hourly) TO '{out_dir / 'hourly'}' "
                f"(FORMAT parquet, COMPRESSION zstd, PARTITION_BY (month), OVERWRITE_OR_IGNORE)")
    Xf = load_tensor(con, users, d0, D, "f", FEATURES).reshape(U, D, 24, F)
    Xb = load_tensor(con, users, d0, D, "b", RULE_B)
    (out_dir / "meta.json").write_text(json.dumps({"d0": str(d0), "dmax": str(meta["dmax"]), "ndays": D, "users": users}))
    con.close()
    log("arrays loaded")
    b = cfg["baseline"]
    eps = np.array([b["epsilon"].get(f, b["epsilon_default"]) for f in FEATURES], dtype=np.float32)
    groups = month_groups(ldap_parquet, users, d0, meta["dmax"], cfg)
    fi = {f: i for i, f in enumerate(FEATURES)}
    bi = {f: i for i, f in enumerate(RULE_B)}
    Xb = Xb.reshape(U, D, 24, len(RULE_B))
    cumfile = np.nancumsum(np.nan_to_num(Xb[..., bi["file"]]).reshape(U, -1), axis=1)
    prior = np.concatenate([np.zeros((U, 1)), cumfile[:, :-1]], axis=1).reshape(U, D, 24)
    exclude = None
    trig_u, trig_t, trig_r = [], [], []
    writer_rows, cur_month = [], None
    base_dir = out_dir / "baselines"
    ua = np.array(users)
    names = [f"{k}_{f}" for f in FEATURES for k in ("zs", "zl", "zp", "nov")]

    def flush(month, rows):
        if not rows:
            return
        cols = {"u": np.concatenate([r[0] for r in rows]), "h": np.concatenate([r[1] for r in rows])}
        mat = np.concatenate([r[2] for r in rows])
        cols = {k: pa.array(v) for k, v in cols.items()}
        for j, n in enumerate(names):
            cols[n] = pa.array(mat[:, j], from_pandas=True)        # NaN -> NULL
        (base_dir / f"month={month}").mkdir(parents=True, exist_ok=True)
        pq.write_table(pa.table(cols), base_dir / f"month={month}" / "part-0.parquet", compression="zstd")

    for d in range(D):
        day = d0 + timedelta(days=d)
        month = day.strftime("%Y-%m")
        if month != cur_month:
            flush(cur_month, writer_rows)
            writer_rows, cur_month = [], month
        if exclude_fn is not None:
            exclude = exclude_fn(d)                          # only user-days < d may be flagged
        zs, zl, nov = day_baselines(Xf, d, exclude, eps, b["short_days"], b["long_days"], b["min_obs_days"])
        zp = peer_z(Xf[:, d], groups[month], eps, b["min_peer_members"])
        xd = Xf[:, d]
        present = ~np.isnan(xd[..., 0])                      # (U, 24): grid rows that exist
        eff = np.where(np.isnan(zl), zp, zl)
        bd = Xb[:, d]
        x = {f"b_{c}": bd[..., bi[c]] for c in RULE_B}
        x["file_prior"] = prior[:, d]
        for c in ("file_usb", "email_ext_mb", "new_ext_rcpt"):
            x[f"f_{c}"] = xd[..., fi[c]]
            x[f"z_{c}"] = eff[..., fi[c]]
        for rid, m in rule_triggers(x, cfg).items():
            m = m & present
            uu, ss = np.nonzero(m)
            trig_u.append(uu); trig_t.append(d * 24 + ss); trig_r.append(np.full(len(uu), rid))
        ui, si = np.nonzero(present)
        mat = np.stack([a[ui, si] for a in (zs, zl, zp, nov)], axis=-1)       # (n, F, 4)
        mat = mat.transpose(0, 1, 2).reshape(len(ui), F * 4)
        hh = np.array([np.datetime64(datetime.combine(day, datetime.min.time()), "us")]) + (si * 3600 * 10**6).astype("timedelta64[us]")
        writer_rows.append((ua[ui], hh, mat))
        if d % 30 == 0:
            log(f"day {d}/{D} {day}")
    flush(cur_month, writer_rows)
    tu, tt, tr = (np.concatenate(a) if a else np.array([], dtype=np.int64) for a in (trig_u, trig_t, trig_r))
    ev = _evidence(cfg, ua[tu] if len(tu) else np.array([], dtype=str), tt, tr, d0)
    pq.write_table(ev, out_dir / "evidence.parquet", compression="zstd")
    cov = _coverage(cfg, meta, Xb, bi, prior, ev, d0, out_dir)
    log("done")
    return cov


def _evidence(cfg, users, t, rid, d0):
    con = connect(cfg)
    hs = np.datetime64(datetime.combine(d0, datetime.min.time()), "us") + (t.astype("int64") * 3600 * 10**6).astype("timedelta64[us]")
    con.register("trig", pa.table({"user_pseudonym": users, "h": hs, "rule_id": rid.astype(np.int32)}))
    tbl = con.execute("""SELECT user_pseudonym, h, rule_id,
        count(*) OVER (PARTITION BY user_pseudonym, rule_id ORDER BY h
                       RANGE BETWEEN INTERVAL 23 HOUR PRECEDING AND CURRENT ROW) AS n
        FROM trig ORDER BY user_pseudonym, h, rule_id""").to_arrow_table()
    n = tbl["n"].to_numpy().astype(float)
    r = tbl["rule_id"].to_numpy()
    cat = cfg["rules"]["catalog"]
    base = np.array([cat[int(a)]["points"] for a in r], dtype=float)
    conf = np.array([cat[int(a)]["confidence"] for a in r], dtype=float)
    pts = base * conf / n
    con.close()
    return tbl.append_column("base_points", pa.array(base)).append_column("confidence", pa.array(conf)) \
              .append_column("points", pa.array(pts))


def _coverage(cfg, meta, Xb, bi, prior, ev, d0, out_dir) -> dict:
    st, users, D = meta["state"], meta["users"], meta["ndays"]
    per = {n: (a, b) for n, (a, b) in zip(("train", "validation", "test"), (
        (cfg["periods"][k][0], cfg["periods"][k][1]) for k in ("train", "validation", "test")))}
    el = st["elig3"]
    days = [d0 + timedelta(days=i) for i in range(D)]
    cov = {"users": len(users), "rule3": {}, "rule5": {}, "rule_counts": {}}
    for n, (a, b) in per.items():
        idx = [i for i, dd in enumerate(days) if a <= dd <= b]
        cov["rule3"][n] = {"users_ever_eligible": int(el[:, idx].any(1).sum()),
                           "users_passive": int((~el[:, idx].any(1)).sum()),
                           "eligible_user_day_share": round(float(el[:, idx].mean()), 4)}
    cov["rule3"]["all"] = {"users_ever_eligible": int(el.any(1).sum()), "users_passive": int((~el.any(1)).sum())}
    fl = np.nan_to_num(Xb[..., bi["file"]]).reshape(len(users), -1)
    has_log = fl.sum(1) > 0
    elig5 = (fl.cumsum(1) >= cfg["rules"]["file_rule_min_prior_events"]).any(1)
    cov["rule5"] = {"users_with_any_file_event": int(has_log.sum()),
                    "users_rule5_eligible": int(elig5.sum()), "share_of_users": round(float(elig5.mean()), 4)}
    r = ev["rule_id"].to_numpy(); h = ev["h"].to_numpy()
    for rid in sorted(set(r.tolist())):
        row = {}
        for n, (a, b) in per.items():
            lo, hi = np.datetime64(a), np.datetime64(b) + np.timedelta64(1, "D")
            row[n] = int(((r == rid) & (h >= lo) & (h < hi)).sum())
        cov["rule_counts"][int(rid)] = row
    (out_dir / "coverage.json").write_text(json.dumps(cov, indent=2))
    return cov
