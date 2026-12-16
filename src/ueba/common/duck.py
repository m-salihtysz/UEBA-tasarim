import csv
from pathlib import Path

import duckdb

from ueba.common.config import path_of


def connect(cfg: dict, db_file: Path | None = None) -> duckdb.DuckDBPyConnection:
    """DuckDB connection bounded by memory/threads; spill goes to data/tmp."""
    tmp = path_of(cfg, "tmp")
    tmp.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(db_file) if db_file else ":memory:")
    con.execute(f"SET memory_limit='{cfg['duckdb']['memory']}'")
    con.execute(f"SET threads={cfg['duckdb']['threads']}")
    con.execute(f"SET temp_directory='{tmp / 'duckdb_spill'}'")
    con.execute("SET preserve_insertion_order=false")
    return con


def write_csv(path: Path, cols: list[str], rows) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(cols)
        w.writerows(rows)


def query_to_csv(con, sql: str, path: Path) -> list[tuple]:
    cur = con.execute(sql)
    cols = [d[0] for d in cur.description]
    rows = cur.fetchall()
    write_csv(path, cols, rows)
    return rows
