"""Monthly profile read models for the dashboard: LDAP attributes, PCs used and activity totals per user.
Pseudonymous data from data/parquet only. The API reads months before the replay cursor, so nothing looks ahead."""
import duckdb

from ueba.common.config import path_of
from ueba.policy.repo import SqlRepo

EXTERNAL = " OR ".join(
    f"len(list_filter(from_json(json_extract(details, '$.{k}'), '[\"VARCHAR\"]'), lambda x: x LIKE 'd:%')) > 0"
    for k in ("to", "cc", "bcc"))


def load_profiles(cfg: dict, db_url: str) -> dict:
    repo = SqlRepo.postgres(db_url) if db_url.startswith("postgres") else SqlRepo.sqlite(db_url)
    con = duckdb.connect()
    con.execute("SET memory_limit='3GB'; SET threads=4")
    con.execute(f"SET temp_directory='{path_of(cfg, 'tmp')}'")
    ev = f"read_parquet('{path_of(cfg, 'parquet') / 'events' / '*' / '*.parquet'}')"
    ldap = f"read_parquet('{path_of(cfg, 'parquet') / 'ldap.parquet'}')"
    tables = {
        "profile_ldap": f"""SELECT user_pseudonym, snapshot, role, department, functional_unit, team,
                                   supervisor_pseudonym FROM {ldap}""",
        "profile_pc_month": f"""SELECT user_pseudonym, strftime(ts, '%Y-%m'), pc_pseudonym, count(DISTINCT ts::DATE)
                                FROM {ev} WHERE event_type = 'Logon' GROUP BY ALL""",
        "profile_activity_month": f"""SELECT user_pseudonym, strftime(ts, '%Y-%m'),
              count(*) FILTER (WHERE event_type = 'Logon'), count(*) FILTER (WHERE event_type = 'Connect'),
              count(*) FILTER (WHERE channel = 'file'), count(*) FILTER (WHERE channel = 'email' AND ({EXTERNAL})),
              count(*) FILTER (WHERE channel = 'http'), count(DISTINCT pc_pseudonym) FILTER (WHERE event_type = 'Logon')
            FROM {ev} GROUP BY ALL""",
    }
    counts = {}
    for name, sql in tables.items():
        rows = con.execute(sql).fetchall()
        repo.conn.cursor().execute(f"DELETE FROM {name}")
        repo.bulk(f"INSERT INTO {name} VALUES ({', '.join(['%s'] * len(rows[0]))})", rows)
        counts[name] = len(rows)
    repo.commit()
    return counts
