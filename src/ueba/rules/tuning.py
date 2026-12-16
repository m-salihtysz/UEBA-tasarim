"""Label-free floor tuning for rules 7 and 9, on the validation period only."""
import re
from pathlib import Path

import duckdb

from ueba.common.config import ROOT, path_of
from ueba.common.periods import load_periods


def tune_floors(cfg: dict, hourly_dir: Path) -> dict:
    a, b = load_periods(cfg)["validation"]
    q = cfg["rules"]["tuning"]["floor_percentile"] / 100
    con = duckdb.connect()
    src = f"read_parquet('{hourly_dir}/*/*.parquet', hive_partitioning=true)"
    where = f"h >= TIMESTAMP '{a} 00:00:00' AND h < TIMESTAMP '{b} 00:00:00' + INTERVAL 1 DAY"
    mb = con.execute(f"SELECT quantile_cont(f_email_ext_mb, {q}), count(*) FROM {src} WHERE {where} AND f_email_ext_mb > 0").fetchone()
    rc = con.execute(f"SELECT quantile_cont(f_new_ext_rcpt, {q}), count(*) FROM {src} WHERE {where} AND f_new_ext_rcpt > 0").fetchone()
    fu = con.execute(f"SELECT quantile_cont(f_file_usb, {q}), count(*) FROM {src} WHERE {where} AND f_file_usb > 0").fetchone()
    return {"file_usb_floor": int(-(-fu[0] // 1)), "file_usb_n": int(fu[1]), "email_ext_mb_floor": round(float(mb[0]), 3), "email_ext_mb_n": int(mb[1]),
            "new_ext_rcpt_floor": max(1, int(-(-rc[0] // 1))), "new_ext_rcpt_n": int(rc[1])}


def write_floors(cfg_path: Path, floors: dict) -> None:
    s = cfg_path.read_text()
    s = re.sub(r"(file_usb_floor: )[0-9]+", rf"\g<1>{floors['file_usb_floor']}", s)
    s = re.sub(r"(email_ext_mb_floor: )[0-9.]+", rf"\g<1>{floors['email_ext_mb_floor']}", s)
    s = re.sub(r"(new_ext_rcpt_floor: )[0-9]+", rf"\g<1>{floors['new_ext_rcpt_floor']}", s)
    cfg_path.write_text(s)
