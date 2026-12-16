"""Copies the raw (pseudonymous) events around each case into the demo database. Reads data/parquet only; scores,
models and the answer key are not touched. Flags such as "first use of this PC" depend on earlier events only."""
import json
from datetime import timedelta

import duckdb

from ueba.common.config import path_of
from ueba.features.spec import load_categories, signal_categories
from ueba.policy.repo import SqlRepo, _dt

LEAD = timedelta(hours=48)


def load_events(cfg: dict, db_url: str) -> dict:
    repo = SqlRepo.postgres(db_url) if db_url.startswith("postgres") else SqlRepo.sqlite(db_url)
    cases = repo.q("SELECT user_pseudonym, opened_at, last_signal_at FROM cases")
    cats, signal = load_categories(cfg), signal_categories(cfg)
    con = duckdb.connect()
    con.execute("SET memory_limit='3GB'; SET threads=4")
    con.execute(f"SET temp_directory='{path_of(cfg, 'tmp')}'")
    con.execute("CREATE TABLE win (u VARCHAR, a TIMESTAMP, b TIMESTAMP)")
    con.executemany("INSERT INTO win VALUES (?, ?, ?)",
                    [(c["user_pseudonym"], _dt(c["opened_at"]) - LEAD, _dt(c["last_signal_at"])) for c in cases])
    src = str(path_of(cfg, "parquet") / "events" / "*" / "*.parquet")
    rows = con.execute(f"""
        WITH h AS (SELECT id, ts, user_pseudonym u, pc_pseudonym pc, event_type, channel, details
                   FROM read_parquet('{src}') WHERE user_pseudonym IN (SELECT u FROM win)),
        f AS (SELECT *,
                row_number() OVER (PARTITION BY u, pc, event_type = 'Logon' ORDER BY ts, id) = 1 AND event_type = 'Logon' AS first_pc,
                channel = 'http' AND row_number() OVER (PARTITION BY u, channel, json_extract_string(details, '$.domain')
                                                        ORDER BY ts, id) = 1 AS new_domain
              FROM h)
        SELECT id, ts, u, pc, event_type, channel, details, first_pc, new_domain FROM f
        WHERE EXISTS (SELECT 1 FROM win WHERE win.u = f.u AND f.ts BETWEEN win.a AND win.b)
        ORDER BY ts, id""").fetchall()
    out = []
    for i, ts, u, pc, etype, channel, details, first_pc, new_domain in rows:
        d = json.loads(details)
        if first_pc:
            d["first_pc"] = True
        if channel == "http":
            category = cats.get(d.get("domain"))
            d["new_domain"], d["category"], d["signal"] = bool(new_domain), category, category in signal
        out.append((i, ts.isoformat(sep=" "), u, pc, etype, channel, json.dumps(d)))
    repo.conn.cursor().execute("DELETE FROM events")
    repo.bulk("INSERT INTO events VALUES (%s,%s,%s,%s,%s,%s,%s)", out)
    repo.commit()
    return {"events": len(out), "cases": len(cases)}
