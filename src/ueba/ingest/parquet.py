"""Faz 1: raw CSV -> monthly-partitioned Parquet with HMAC pseudonymization (DuckDB streaming)."""
import shutil
import time
from pathlib import Path

import duckdb

from ueba.common.config import path_of
from ueba.common.duck import connect, write_csv
from ueba.common.pseudo import Pseudonymizer

TS = "try_strptime(date, '%m/%d/%Y %H:%M:%S')"
COLS = {
    "logon": "id,date,user,pc,activity",
    "device": "id,date,user,pc,activity",
    "file": "id,date,user,pc,filename,content",
    "email": "id,date,user,pc,to,cc,bcc,from,size,attachments,content",
    "http": "id,date,user,pc,url,content",
}
EXE = "exe,msi,bat,cmd,com,scr,dll,jar"
ARCHIVE = "zip,rar,7z,tar,gz,tgz,bz2"
DOC = "doc,docx,xls,xlsx,ppt,pptx,pdf,txt,rtf,csv"


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def _src(raw: Path, name: str) -> str:
    cols = "{" + ", ".join(f"'{c}': 'VARCHAR'" for c in COLS[name].split(",")) + "}"
    return f"SELECT *, {TS} AS ts FROM read_csv('{raw / (name + '.csv')}', header=true, columns={cols})"


def _ext_class(ext_sql: str) -> str:
    def inlist(csv: str) -> str:
        return ", ".join(f"'{e}'" for e in csv.split(","))
    return (f"CASE WHEN {ext_sql} IN ({inlist(EXE)}) THEN 'exe' WHEN {ext_sql} IN ({inlist(ARCHIVE)}) THEN 'archive' "
            f"WHEN {ext_sql} IN ({inlist(DOC)}) THEN 'document' ELSE 'other' END")


def _select(name: str) -> str:
    """Columns: id, ts, user_pseudonym, pc_pseudonym, event_type, channel, details(JSON), month."""
    head = "id, ts, pseudo(\"user\") AS user_pseudonym, pseudo(pc) AS pc_pseudonym"
    tail = "strftime(ts, '%Y-%m') AS month"
    if name in ("logon", "device"):
        return f"SELECT {head}, activity AS event_type, '{name}' AS channel, '{{}}' AS details, {tail} FROM src"
    if name == "file":
        ext = "lower(regexp_extract(filename, '\\.([A-Za-z0-9]+)$', 1))"
        return (f"SELECT {head}, 'access' AS event_type, 'file' AS channel, "
                f"to_json({{'filename_pseudonym': pseudo(filename), 'ext': {ext}, 'ext_class': {_ext_class(ext)}}}) AS details, "
                f"{tail} FROM src")
    if name == "email":
        def lst(c: str) -> str:
            return (f"list_filter(list_transform(string_split(coalesce({c}, ''), ';'), lambda x: addr(x)), lambda x: x IS NOT NULL)")
        return (f"SELECT {head}, 'send' AS event_type, 'email' AS channel, "
                f"to_json({{'from': addr(\"from\"), 'to': {lst('\"to\"')}, 'cc': {lst('cc')}, 'bcc': {lst('bcc')}, "
                f"'size': TRY_CAST(size AS BIGINT), 'attachments': TRY_CAST(attachments AS BIGINT)}}) AS details, "
                f"{tail} FROM src")
    ext = "lower(regexp_extract(url, '/[^/?#]*\\.([A-Za-z0-9]{1,5})([?#]|$)', 1))"
    dom = "lower(regexp_replace(regexp_extract(url, '^[a-zA-Z]+://([^/:?#]+)', 1), '^www\\.', ''))"
    return (f"SELECT {head}, 'visit' AS event_type, 'http' AS channel, "
            f"to_json({{'domain': {dom}, 'ext_class': {_ext_class(ext)}}}) AS details, {tail} FROM src")


def _register(con, ps: Pseudonymizer) -> None:
    con.create_function("pseudo", ps.pseudo, [str], str)
    con.create_function("addr", lambda a: None if a is None else ps.addr(a), [str], str, null_handling="special")


def convert_events(con, raw: Path, out: Path, name: str) -> None:
    log(f"events/{name}: converting")
    con.execute(f"CREATE OR REPLACE TEMP VIEW src AS {_src(raw, name)}")
    con.execute(
        f"COPY ({_select(name)}) TO '{out}' (FORMAT parquet, COMPRESSION zstd, PARTITION_BY (month), "
        f"FILENAME_PATTERN '{name}_{{i}}', OVERWRITE_OR_IGNORE)"
    )


def convert_ldap(con, raw: Path, out: Path) -> None:
    """Names, e-mails and supervisor names are replaced by pseudonyms; no direct identifier is written."""
    log("ldap: converting")
    con.execute(
        f"""CREATE OR REPLACE TEMP VIEW l AS
        SELECT regexp_extract(filename, '(\\d{{4}}-\\d{{2}})\\.csv$', 1) AS snapshot, * EXCLUDE (filename)
        FROM read_csv('{raw / 'LDAP' / '*.csv'}', header=true, all_varchar=true, filename=true)"""
    )
    con.execute(
        f"""COPY (
        SELECT a.snapshot, pseudo(a.user_id) AS user_pseudonym, addr(a.email) AS email_pseudonym,
               a.role, a.business_unit, a.functional_unit, a.department, a.team,
               coalesce(pseudo(s.user_id), pseudo(a.supervisor)) AS supervisor_pseudonym
        FROM l a LEFT JOIN l s ON s.snapshot = a.snapshot AND s.employee_name = a.supervisor
        ) TO '{out}' (FORMAT parquet, COMPRESSION zstd)"""
    )


def verify(con, raw: Path, parquet: Path, report_csv: Path) -> bool:
    """Row counts per channel and month (raw vs parquet), distinct ids, distinct users/PCs."""
    rows, ok = [], True
    ev = f"read_parquet('{parquet / 'events' / '*' / '*.parquet'}', hive_partitioning=true)"
    for name in COLS:
        log(f"verify {name}")
        rc = dict(con.execute(
            f"SELECT coalesce(strftime(ts, '%Y-%m'), 'NULL'), count(*) FROM ({_src(raw, name)}) GROUP BY 1").fetchall())
        pc = dict(con.execute(
            f"SELECT coalesce(month, 'NULL'), count(*) FROM {ev} WHERE channel = '{name}' GROUP BY 1").fetchall())
        rid, ru, rp = con.execute(
            f"SELECT count(DISTINCT id), count(DISTINCT \"user\"), count(DISTINCT pc) FROM ({_src(raw, name)})").fetchone()
        pid, pu, pp = con.execute(
            f"SELECT count(DISTINCT id), count(DISTINCT user_pseudonym), count(DISTINCT pc_pseudonym) "
            f"FROM {ev} WHERE channel = '{name}'").fetchone()
        match = rc == pc and (rid, ru, rp) == (pid, pu, pp)
        ok &= match
        rows.append((name, sum(rc.values()), sum(pc.values()), rid, pid, ru, pu, rp, pp, match))
        for m in sorted(set(rc) | set(pc)):
            if rc.get(m, 0) != pc.get(m, 0):
                log(f"  MISMATCH {name} {m}: raw={rc.get(m, 0)} parquet={pc.get(m, 0)}")
    lr = con.execute(
        f"SELECT count(*) FROM read_csv('{raw / 'LDAP' / '*.csv'}', header=true, all_varchar=true)").fetchone()[0]
    lp = con.execute(f"SELECT count(*) FROM read_parquet('{parquet / 'ldap.parquet'}')").fetchone()[0]
    ok &= lr == lp
    rows.append(("ldap", lr, lp, "", "", "", "", "", "", lr == lp))
    write_csv(report_csv, ["channel", "rows_raw", "rows_parquet", "ids_raw", "ids_parquet", "users_raw",
                           "users_pseudo", "pcs_raw", "pcs_pseudo", "match"], rows)
    return ok


def run(cfg: dict, key: bytes, do_verify: bool = True) -> bool:
    raw, parquet = path_of(cfg, "raw"), path_of(cfg, "parquet")
    events = parquet / "events"
    if events.exists():
        shutil.rmtree(events)  # generated output only
    events.mkdir(parents=True)
    con = connect(cfg)
    _register(con, Pseudonymizer(key))
    for name in COLS:
        convert_events(con, raw, events, name)
    convert_ldap(con, raw, parquet / "ldap.parquet")
    ok = True
    if do_verify:
        ok = verify(con, raw, parquet, path_of(cfg, "reports") / "faz1" / "row_counts.csv")
    con.close()
    log("done: row counts " + ("MATCH" if ok else "MISMATCH"))
    return ok
