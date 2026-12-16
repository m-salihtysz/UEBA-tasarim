"""Faz 0 data discovery. Streams raw CSVs through DuckDB into narrow tables (no content columns)."""
import json
import time
from pathlib import Path

from ueba.common.config import path_of
from ueba.common.duck import connect, query_to_csv

TS = "try_strptime(date, '%m/%d/%Y %H:%M:%S')"
SRC = {
    "logon": ("logon.csv", "id,date,user,pc,activity", "ts, \"user\", pc, activity"),
    "device": ("device.csv", "id,date,user,pc,activity", "ts, \"user\", pc, activity"),
    "file": ("file.csv", "id,date,user,pc,filename,content",
             "ts, \"user\", pc, lower(regexp_extract(filename, '\\.([A-Za-z0-9]+)$', 1)) AS ext"),
    "email": ("email.csv", "id,date,user,pc,to,cc,bcc,from,size,attachments,content",
              "ts, \"user\", pc, \"to\", cc, bcc, \"from\", TRY_CAST(size AS BIGINT) AS size, attachments"),
    "http": ("http.csv", "id,date,user,pc,url,content",
             "ts, \"user\", pc, "
             "lower(regexp_replace(regexp_extract(url, '^[a-zA-Z]+://([^/:?#]+)', 1), '^www\\.', '')) AS domain, "
             "lower(regexp_extract(url, '/[^/?#]*\\.([A-Za-z0-9]{1,5})([?#]|$)', 1)) AS ext, "
             "(url LIKE '%?%') AS has_query, (lower(url) LIKE '%upload%') AS has_upload_word"),
}


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def _columns_sql(cols: str) -> str:
    return "{" + ", ".join(f"'{c}': 'VARCHAR'" for c in cols.split(",")) + "}"


def materialize(con, raw: Path, name: str) -> None:
    exists = con.execute(
        "SELECT count(*) FROM information_schema.tables WHERE table_name = ?", [f"ev_{name}"]
    ).fetchone()[0]
    if exists:
        log(f"ev_{name}: already materialized, skipping")
        return
    fname, cols, select = SRC[name]
    log(f"ev_{name}: scanning {fname}")
    con.execute(
        f"""CREATE TABLE ev_{name} AS
        SELECT {select} FROM (
            SELECT *, {TS} AS ts FROM read_csv('{raw / fname}', header=true, columns={_columns_sql(cols)})
        )"""
    )
    log(f"ev_{name}: {con.execute(f'SELECT count(*) FROM ev_{name}').fetchone()[0]} rows")


def file_summary(con, raw: Path, out: Path) -> dict:
    schemas, rows = {}, []
    for name, (fname, _, _) in SRC.items():
        d = con.execute(
            f"DESCRIBE SELECT * FROM read_csv('{raw / fname}', header=true, sample_size=2000)"
        ).fetchall()
        schemas[name] = [{"column": r[0], "type": r[1]} for r in d]
        n, nnull, mn, mx, u, p = con.execute(
            f"SELECT count(*), count(*) FILTER (ts IS NULL), min(ts), max(ts), "
            f"count(DISTINCT \"user\"), count(DISTINCT pc) FROM ev_{name}"
        ).fetchone()
        ex = con.execute(
            f"SELECT date FROM read_csv('{raw / fname}', header=true, all_varchar=true) LIMIT 1"
        ).fetchone()[0]
        rows.append((name, n, nnull, ex, mn, mx, u, p))
    (out / "schemas.json").write_text(json.dumps(schemas, indent=2, ensure_ascii=False))
    from ueba.common.duck import write_csv
    write_csv(out / "file_summary.csv",
              ["file", "rows", "unparsed_ts", "date_example", "ts_min", "ts_max", "users", "pcs"], rows)
    return {"schemas": schemas, "summary": rows}


def monthly_volume(con, out: Path) -> None:
    sql = " UNION ALL ".join(
        f"SELECT '{n}' AS file, strftime(ts, '%Y-%m') AS month, count(*) AS events, "
        f"count(DISTINCT \"user\") AS users FROM ev_{n} GROUP BY 1, 2" for n in SRC
    )
    query_to_csv(con, f"SELECT * FROM ({sql}) ORDER BY month, file", out / "monthly_volume.csv")


def ldap_peers(con, raw: Path, out: Path) -> None:
    con.execute(
        f"""CREATE OR REPLACE TEMP TABLE ldap AS
        SELECT regexp_extract(filename, '(\\d{{4}}-\\d{{2}})\\.csv$', 1) AS snap, * EXCLUDE (filename)
        FROM read_csv('{raw / 'LDAP' / '*.csv'}', header=true, all_varchar=true, filename=true)"""
    )
    query_to_csv(con, "SELECT snap, count(*) AS users, count(DISTINCT role) AS roles, "
                 "count(DISTINCT department) AS departments, count(DISTINCT team) AS teams, "
                 "count(DISTINCT functional_unit) AS functional_units FROM ldap GROUP BY snap ORDER BY snap",
                 out / "ldap_snapshots.csv")
    defs = {
        "department+role": "department, role",
        "functional_unit+role": "functional_unit, role",
        "team": "team",
        "department": "department",
        "role": "role",
    }
    summ, dist = [], []
    for dname, cols in defs.items():
        con.execute(
            f"CREATE OR REPLACE TEMP TABLE g AS SELECT snap, {cols}, count(*) AS size FROM ldap GROUP BY snap, {cols}"
        )
        summ += con.execute(
            f"""SELECT '{dname}', snap, count(*) AS groups, count(*) FILTER (size < 10) AS groups_lt10,
            sum(size) FILTER (size < 10) AS users_in_lt10, sum(size) AS users, min(size), median(size), max(size)
            FROM g GROUP BY snap ORDER BY snap"""
        ).fetchall()
        dist += con.execute(
            f"""SELECT '{dname}', snap,
            CASE WHEN size = 1 THEN '1' WHEN size < 5 THEN '2-4' WHEN size < 10 THEN '5-9'
                 WHEN size < 20 THEN '10-19' WHEN size < 50 THEN '20-49' ELSE '50+' END AS bucket,
            count(*) AS groups, sum(size) AS users FROM g GROUP BY ALL ORDER BY 1, 2, 3"""
        ).fetchall()
    from ueba.common.duck import write_csv
    write_csv(out / "ldap_peer_summary.csv",
              ["definition", "snapshot", "groups", "groups_lt10", "users_in_lt10", "users",
               "min_size", "median_size", "max_size"], summ)
    write_csv(out / "ldap_peer_size_buckets.csv",
              ["definition", "snapshot", "bucket", "groups", "users"], dist)
    query_to_csv(con, "SELECT snap, department, role, count(*) AS size FROM ldap "
                 "WHERE snap = (SELECT max(snap) FROM ldap) GROUP BY ALL ORDER BY size",
                 out / "ldap_department_role_latest.csv")


def shared_pcs(con, out: Path) -> None:
    con.execute(
        """CREATE OR REPLACE TEMP TABLE up AS
        SELECT "user", pc, 'logon' AS src, count(*) AS n FROM ev_logon GROUP BY 1, 2
        UNION ALL SELECT "user", pc, 'device', count(*) FROM ev_device GROUP BY 1, 2
        UNION ALL SELECT "user", pc, 'file', count(*) FROM ev_file GROUP BY 1, 2
        UNION ALL SELECT "user", pc, 'email', count(*) FROM ev_email GROUP BY 1, 2
        UNION ALL SELECT "user", pc, 'http', count(*) FROM ev_http GROUP BY 1, 2"""
    )
    query_to_csv(
        con,
        """WITH l AS (SELECT pc, "user", sum(n) AS n FROM up WHERE src = 'logon' GROUP BY 1, 2),
        a AS (SELECT pc, count(DISTINCT "user") AS users_all FROM up GROUP BY 1),
        s AS (SELECT pc, count(*) AS users_logon, sum(n) AS logons, max(n) AS top_user_logons FROM l GROUP BY 1)
        SELECT s.pc, users_logon, users_all, logons, round(top_user_logons * 1.0 / logons, 3) AS top_user_share
        FROM s JOIN a USING (pc) WHERE users_logon > 1 OR users_all > 1 ORDER BY users_logon DESC, logons DESC""",
        out / "shared_pcs.csv",
    )
    query_to_csv(
        con,
        """WITH l AS (SELECT pc, count(DISTINCT "user") AS u, sum(n) AS ev FROM up WHERE src='logon' GROUP BY 1)
        SELECT u AS users_per_pc, count(*) AS pcs, sum(ev) AS logon_events FROM l GROUP BY 1 ORDER BY 1""",
        out / "pc_user_distribution.csv",
    )
    query_to_csv(
        con,
        """WITH l AS (SELECT "user", pc, sum(n) AS n FROM up WHERE src='logon' GROUP BY 1, 2),
        t AS (SELECT "user", count(*) AS pcs, max(n) * 1.0 / sum(n) AS top_pc_share FROM l GROUP BY 1)
        SELECT pcs AS pcs_per_user, count(*) AS users, round(avg(top_pc_share), 3) AS avg_top_pc_share
        FROM t GROUP BY 1 ORDER BY 1""",
        out / "user_pc_distribution.csv",
    )


def http_profile(con, out: Path) -> None:
    query_to_csv(
        con,
        """SELECT domain, count(*) AS visits, count(DISTINCT "user") AS users,
        min(strftime(ts, '%Y-%m')) AS first_month, max(strftime(ts, '%Y-%m')) AS last_month,
        '' AS category
        FROM ev_http GROUP BY domain ORDER BY visits DESC LIMIT 300""",
        out / "top_domains.csv",
    )
    query_to_csv(con, "SELECT ext, count(*) AS n FROM ev_http GROUP BY ext ORDER BY n DESC LIMIT 40",
                 out / "http_ext.csv")
    query_to_csv(
        con,
        """SELECT count(*) AS rows, count(DISTINCT domain) AS domains,
        count(*) FILTER (has_query) AS with_query_string,
        count(*) FILTER (has_upload_word) AS url_contains_upload,
        count(*) FILTER (domain = '') AS empty_domain FROM ev_http""",
        out / "http_url_patterns.csv",
    )
    query_to_csv(
        con,
        """SELECT domain, count(*) AS visits, count(DISTINCT "user") AS users FROM ev_http
        WHERE has_upload_word OR domain ~ '(wikileaks|dropbox|drive|box\\.com|mega|upload|cloud|share|file)'
        GROUP BY 1 ORDER BY 2 DESC LIMIT 60""",
        out / "http_signal_domains.csv",
    )
    query_to_csv(con, "SELECT activity, count(*) AS n FROM ev_logon GROUP BY 1", out / "logon_activity.csv")
    query_to_csv(con, "SELECT activity, count(*) AS n FROM ev_device GROUP BY 1", out / "device_activity.csv")
    query_to_csv(
        con,
        """SELECT ext, count(*) AS n FROM ev_file GROUP BY 1 ORDER BY 2 DESC""", out / "file_ext.csv")
    query_to_csv(
        con,
        """SELECT count(*) AS emails, count(*) FILTER (attachments <> '0') AS with_attachments,
        any_value(attachments) FILTER (attachments <> '0') AS attachment_example_shape,
        count(*) FILTER (regexp_replace("to" || ';' || coalesce(cc,'') || ';' || coalesce(bcc,''),
            '[^;@ ]*@dtaa\\.com', '', 'g') LIKE '%@%') AS with_external_recipient
        FROM ev_email""",
        out / "email_profile.csv",
    )


def run(cfg: dict) -> None:
    raw, tmp = path_of(cfg, "raw"), path_of(cfg, "tmp")
    out = path_of(cfg, "reports") / "faz0"
    out.mkdir(parents=True, exist_ok=True)
    con = connect(cfg, tmp / "discover.duckdb")
    for name in ("logon", "device", "file", "email", "http"):
        materialize(con, raw, name)
    log("file summary"); file_summary(con, raw, out)
    log("monthly volume"); monthly_volume(con, out)
    log("ldap peers"); ldap_peers(con, raw, out)
    log("shared pcs"); shared_pcs(con, out)
    log("http profile"); http_profile(con, out)
    con.close()
    log("done (answer-key analysis and report are run by the CLI via ueba.evaluation)")
