"""Batch hourly-grid features in DuckDB. Every value at hour h depends only on events with ts <= h."""
from datetime import date

import numpy as np
import pyarrow as pa

from ueba.features.spec import (BUCKETS, FEATURES, FLOAT_BUCKETS, default_bounds, load_categories, personal_bounds,
                                signal_categories, usual_mask)

BK = "date_trunc('hour', {ts} - INTERVAL 1 MICROSECOND) + INTERVAL 1 HOUR"   # ceil to the full hour


def _reg(con, name: str, **cols) -> None:
    con.register("_tmp_" + name, pa.table(cols))
    con.execute(f"CREATE OR REPLACE TEMP TABLE {name} AS SELECT * FROM _tmp_{name}")
    con.unregister("_tmp_" + name)


def day_state(con, cfg: dict, view: str, d0: date, ndays: int, users: list[str]) -> dict:
    """Personal bounds, usual PCs, shared PCs by day, all from logon days < d (expanding windows)."""
    p = cfg["features"]
    U, D = len(users), ndays
    uidx = {u: i for i, u in enumerate(users)}
    hist = np.zeros((U, D, 24), dtype=np.int64)
    types = ", ".join(f"'{t}'" for t in p["bounds_events"])
    for u, di, hr, n in con.execute(
        f"SELECT user_pseudonym, CAST(ts AS DATE) - DATE '{d0}', hour(ts), count(*) FROM {view} "
        f"WHERE channel='logon' AND event_type IN ({types}) GROUP BY ALL"
    ).fetchall():
        hist[uidx[u], di, hr] = n
    active = np.zeros((U, D), dtype=bool)                     # user has a Logon that day
    for u, di in con.execute(
        f"SELECT DISTINCT user_pseudonym, CAST(ts AS DATE) - DATE '{d0}' FROM {view} "
        f"WHERE channel='logon' AND event_type='Logon'").fetchall():
        active[uidx[u], di] = True
    hdays = hist.sum(2) > 0
    first = np.where(hdays.any(1), hdays.argmax(1), D)        # first day with a bounds event
    cum_before = np.cumsum(hist, axis=1) - hist
    hist_days = np.arange(D)[None, :] - first[:, None]
    lo, hi = personal_bounds(cum_before, hist_days, p["min_history_days"], *cfg["features"]["offhours_percentiles"],
                             default_bounds(cfg))
    # usual PCs
    rows = con.execute(
        f"SELECT DISTINCT user_pseudonym, pc_pseudonym, CAST(ts AS DATE) - DATE '{d0}' FROM {view} "
        f"WHERE channel='logon' AND event_type='Logon'").fetchall()
    pcs = sorted({r[1] for r in rows})
    pidx = {c: i for i, c in enumerate(pcs)}
    pair_key = {}
    for u, c, _ in rows:
        pair_key.setdefault((uidx[u], pidx[c]), len(pair_key))
    P = len(pair_key)
    ind = np.zeros((P, D), dtype=np.int32)
    for u, c, di in rows:
        ind[pair_key[(uidx[u], pidx[c])], di] = 1
    pu = np.array([k[0] for k in pair_key], dtype=np.int64)
    pp = np.array([k[1] for k in pair_key], dtype=np.int64)
    tot_before = np.cumsum(active, axis=1) - active                    # (U, D)
    pcd_before = np.cumsum(ind, axis=1) - ind                          # (P, D)
    usual = usual_mask(pcd_before, tot_before[pu], p["usual_pc_share_pct"])
    usz = np.zeros((U, D), dtype=np.int64)
    np.add.at(usz, pu, usual.astype(np.int64))
    ucount = np.zeros((len(pcs), D), dtype=np.int64)
    np.add.at(ucount, pp, usual.astype(np.int64))
    elig3 = (tot_before >= p["min_history_days"]) & (usz >= 1) & (usz <= p["usual_pc_max_set"])
    firstp = np.where(ind.any(1), ind.argmax(1), D)
    inc = np.zeros((len(pcs), D + 1), dtype=np.int64)
    np.add.at(inc, (pp, firstp), 1)
    users_before = np.cumsum(inc[:, :D], axis=1) - inc[:, :D]
    shared = users_before >= p["shared_pc_min_users"]
    ua, da = np.array(users), np.arange(D)
    _reg(con, "bounds_t", u=np.repeat(ua, D), di=np.tile(da, U), lo=lo.ravel().astype(np.int32), hi=hi.ravel().astype(np.int32))
    iu, idd = np.nonzero(elig3)
    _reg(con, "elig3_t", u=ua[iu], di=idd)
    pi, di_ = np.nonzero(usual)
    _reg(con, "usual_t", u=ua[pu[pi]], pc=np.array(pcs)[pp[pi]], di=di_)
    ci, cd = np.nonzero(ucount)
    _reg(con, "ucount_t", pc=np.array(pcs)[ci], di=cd)
    si, sd = np.nonzero(shared)
    _reg(con, "shared_t", pc=np.array(pcs)[si], di=sd)
    return {"elig3": elig3, "tot_before": tot_before, "usz": usz, "users": users, "pcs": pcs,
            "usual": usual, "pair_user": pu, "pair_pc": pp}


def build_hourly(con, cfg: dict, view: str = "events", categories: dict | None = None) -> dict:
    """Create table `hourly(u, h, b_*, f_*, f_pcs)` on a dense user x hour grid. Returns metadata."""
    p = cfg["features"]
    cap = int(p["session_max_hours"])
    d0, dmax = con.execute(f"SELECT min(CAST(ts AS DATE)), max(CAST(ts AS DATE)) FROM {view}").fetchone()
    ndays = (dmax - d0).days + 1
    users = [r[0] for r in con.execute(f"SELECT DISTINCT user_pseudonym FROM {view} ORDER BY 1").fetchall()]
    state = day_state(con, cfg, view, d0, ndays, users)
    dd = f"DATE '{d0}'"
    cats = load_categories(cfg) if categories is None else categories
    sig = signal_categories(cfg)
    _reg(con, "dc", domain=np.array(list(cats), dtype=object), cat=np.array(list(cats.values()), dtype=object),
         sig=np.array([c in sig for c in cats.values()]))
    con.execute(f"""CREATE OR REPLACE TEMP TABLE lg AS
        SELECT id, ts, user_pseudonym AS u, pc_pseudonym AS pc, event_type, CAST(ts AS DATE) - {dd} AS di, hour(ts) AS hr
        FROM {view} WHERE channel='logon'""")
    con.execute(f"""CREATE OR REPLACE TEMP TABLE conc AS
        WITH sess AS (SELECT u, pc, ts AS s, event_type, lead(ts) OVER (PARTITION BY u, pc ORDER BY ts, id) AS nxt FROM lg)
        SELECT DISTINCT e.id FROM lg e
        LEFT JOIN shared_t se ON se.pc = e.pc AND se.di = e.di
        JOIN sess s ON s.u = e.u AND s.pc <> e.pc AND s.event_type = 'Logon' AND s.s < e.ts
             AND (s.nxt IS NULL OR s.nxt >= e.ts) AND e.ts <= s.s + INTERVAL {cap} HOUR
        LEFT JOIN shared_t ss ON ss.pc = s.pc AND ss.di = e.di
        WHERE e.event_type = 'Logon' AND se.pc IS NULL AND ss.pc IS NULL""")
    con.execute("""CREATE OR REPLACE TEMP TABLE fu AS
        SELECT id FROM lg WHERE event_type = 'Logon' QUALIFY row_number() OVER (PARTITION BY u, pc ORDER BY ts, id) = 1""")
    con.execute(f"""CREATE OR REPLACE TEMP TABLE b_logon AS
        SELECT lg.u, {BK.format(ts='lg.ts')} AS h,
          sum(CASE WHEN lg.event_type='Logon' AND (lg.hr < b.lo OR lg.hr > b.hi) THEN 1 ELSE 0 END) AS logon_off,
          sum(CASE WHEN lg.event_type='Logon' AND el.u IS NOT NULL AND us.u IS NULL AND uc.pc IS NOT NULL
                   AND sh.pc IS NULL AND fu.id IS NOT NULL THEN 1 ELSE 0 END) AS foreign_pc,
          sum(CASE WHEN conc.id IS NOT NULL THEN 1 ELSE 0 END) AS concurrent
        FROM lg JOIN bounds_t b ON b.u = lg.u AND b.di = lg.di
        LEFT JOIN elig3_t el ON el.u = lg.u AND el.di = lg.di
        LEFT JOIN usual_t us ON us.u = lg.u AND us.pc = lg.pc AND us.di = lg.di
        LEFT JOIN ucount_t uc ON uc.pc = lg.pc AND uc.di = lg.di
        LEFT JOIN shared_t sh ON sh.pc = lg.pc AND sh.di = lg.di
        LEFT JOIN conc ON conc.id = lg.id
        LEFT JOIN fu ON fu.id = lg.id
        GROUP BY ALL""")
    con.execute(f"""CREATE OR REPLACE TEMP TABLE b_dev AS
        SELECT e.user_pseudonym AS u, {BK.format(ts='e.ts')} AS h,
          sum(CASE WHEN e.event_type='Connect' THEN 1 ELSE 0 END) AS usb,
          sum(CASE WHEN e.event_type='Connect' AND (hour(e.ts) < b.lo OR hour(e.ts) > b.hi) THEN 1 ELSE 0 END) AS usb_off
        FROM {view} e JOIN bounds_t b ON b.u = e.user_pseudonym AND b.di = CAST(e.ts AS DATE) - {dd}
        WHERE e.channel = 'device' GROUP BY ALL""")
    con.execute(f"""CREATE OR REPLACE TEMP TABLE b_file AS
        WITH f AS (SELECT ts, user_pseudonym AS u, pc_pseudonym AS pc FROM {view} WHERE channel='file'),
        d AS (SELECT user_pseudonym AS u, pc_pseudonym AS pc, ts, event_type FROM {view} WHERE channel='device'
              QUALIFY row_number() OVER (PARTITION BY user_pseudonym, pc_pseudonym, ts ORDER BY id DESC) = 1)
        SELECT f.u, {BK.format(ts='f.ts')} AS h, count(*) AS file,
          sum(CASE WHEN d.event_type='Connect' AND f.ts <= d.ts + INTERVAL {cap} HOUR THEN 1 ELSE 0 END) AS file_usb
        FROM f ASOF LEFT JOIN d ON f.u = d.u AND f.pc = d.pc AND f.ts >= d.ts GROUP BY ALL""")
    con.execute(f"""CREATE OR REPLACE TEMP TABLE em AS
        SELECT user_pseudonym AS u, ts,
          list_distinct(list_filter(list_concat(list_concat(
            coalesce(from_json(json_extract(details, '$.to'), '["VARCHAR"]'), []),
            coalesce(from_json(json_extract(details, '$.cc'), '["VARCHAR"]'), [])),
            coalesce(from_json(json_extract(details, '$.bcc'), '["VARCHAR"]'), [])), lambda x: x LIKE 'd:%')) AS ext,
          TRY_CAST(json_extract_string(details, '$.size') AS DOUBLE) AS size,
          TRY_CAST(json_extract_string(details, '$.attachments') AS BIGINT) AS att
        FROM {view} WHERE channel = 'email'""")
    con.execute(f"""CREATE OR REPLACE TEMP TABLE b_email AS
        SELECT u, {BK.format(ts='ts')} AS h,
          sum(CASE WHEN len(ext) > 0 THEN 1 ELSE 0 END) AS email_ext,
          sum(CASE WHEN len(ext) > 0 AND att > 0 THEN size / 1e6 ELSE 0 END) AS email_ext_mb
        FROM em GROUP BY ALL""")
    con.execute(f"""CREATE OR REPLACE TEMP TABLE b_rcpt AS
        SELECT u, {BK.format(ts='t')} AS h, count(*) AS new_ext_rcpt
        FROM (SELECT u, dom, min(ts) AS t FROM (SELECT u, ts, unnest(ext) AS dom FROM em) GROUP BY u, dom) GROUP BY ALL""")
    con.execute(f"""CREATE OR REPLACE TEMP TABLE hd AS
        SELECT user_pseudonym AS u, json_extract_string(details, '$.domain') AS dom, ts,
               coalesce(dc.sig, false) AS sig, coalesce(dc.cat = 'job_search', false) AS job
        FROM {view} e LEFT JOIN dc ON dc.domain = json_extract_string(e.details, '$.domain') WHERE e.channel = 'http'""")
    con.execute(f"""CREATE OR REPLACE TEMP TABLE b_http AS
        SELECT u, {BK.format(ts='ts')} AS h, count(*) AS http, sum(CASE WHEN sig THEN 1 ELSE 0 END) AS signal_visits,
          sum(CASE WHEN job THEN 1 ELSE 0 END) AS job_visits FROM hd GROUP BY ALL""")
    con.execute(f"""CREATE OR REPLACE TEMP TABLE b_dom AS
        SELECT u, {BK.format(ts='t')} AS h, count(*) AS new_domains,
          sum(CASE WHEN sig THEN 1 ELSE 0 END) AS new_signal_domains
        FROM (SELECT u, dom, min(ts) AS t, bool_or(sig) AS sig FROM hd GROUP BY u, dom) GROUP BY ALL""")
    con.execute("DROP TABLE hd")
    con.execute(f"""CREATE OR REPLACE TEMP TABLE bsum AS
        SELECT u, h, {', '.join(f'sum({c}) AS {c}' for c in BUCKETS)} FROM (
          SELECT * FROM b_logon UNION ALL BY NAME SELECT * FROM b_dev UNION ALL BY NAME SELECT * FROM b_file
          UNION ALL BY NAME SELECT * FROM b_email UNION ALL BY NAME SELECT * FROM b_rcpt
          UNION ALL BY NAME SELECT * FROM b_http UNION ALL BY NAME SELECT * FROM b_dom) GROUP BY u, h""")
    hmax = con.execute("SELECT max(h) FROM bsum").fetchone()[0]
    con.execute(f"""CREATE OR REPLACE TEMP TABLE pcx AS
        WITH x AS (SELECT DISTINCT u, pc, {BK.format(ts='ts')} AS h FROM lg WHERE event_type = 'Logon')
        SELECT u, h + k * INTERVAL 1 HOUR AS h, count(DISTINCT pc) AS pcs FROM x, range(0, 24) AS r(k) GROUP BY ALL""")
    sel_b = ", ".join(f"CAST(coalesce(s.{c}, 0) AS {'DOUBLE' if c in FLOAT_BUCKETS else 'FLOAT'}) AS b_{c}" for c in BUCKETS)
    con.execute(f"""CREATE OR REPLACE TEMP TABLE bgrid AS
        WITH st AS (SELECT u, min(h) AS h0 FROM bsum GROUP BY u),
        g AS (SELECT u, unnest(generate_series(h0, TIMESTAMP '{hmax}', INTERVAL 1 HOUR)) AS h FROM st)
        SELECT g.u, g.h, {sel_b} FROM g LEFT JOIN bsum s ON s.u = g.u AND s.h = g.h""")
    sums = ", ".join(
        f"CAST(sum(b_{c}) OVER w AS {'DOUBLE' if c in FLOAT_BUCKETS else 'FLOAT'}) AS f_{c}" for c in BUCKETS)
    con.execute(f"""CREATE OR REPLACE TABLE hourly AS
        SELECT q.*, CAST(coalesce(x.pcs, 0) AS FLOAT) AS f_pcs FROM (
          SELECT *, {sums} FROM bgrid WINDOW w AS (PARTITION BY u ORDER BY h ROWS BETWEEN 23 PRECEDING AND CURRENT ROW)
        ) q LEFT JOIN pcx x ON x.u = q.u AND x.h = q.h""")
    return {"d0": d0, "dmax": dmax, "ndays": ndays, "users": users, "hmax": hmax, "state": state}
