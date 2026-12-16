"""Feature definitions shared by the batch (DuckDB) and incremental implementations."""
import csv
from pathlib import Path

import numpy as np

from ueba.common.config import ROOT

# 24-hour sliding-window features (docs/TASARIM.md 3.2). 'pcs' is a distinct count, the rest are sums of hourly buckets.
FEATURES = ["logon_off", "pcs", "foreign_pc", "concurrent", "usb", "usb_off", "file", "file_usb",
            "email_ext", "email_ext_mb", "new_ext_rcpt", "new_domains", "http", "signal_visits", "new_signal_domains",
            "job_visits"]
BUCKETS = [f for f in FEATURES if f != "pcs"]          # additive: b_<name> (this hour) and f_<name> (24 h)
CHANNEL_RANK = {"logon": 0, "device": 1, "file": 2, "email": 3, "http": 4}
FLOAT_BUCKETS = {"email_ext_mb"}


def personal_bounds(cum_before: np.ndarray, hist_days, min_hist: int, lo_pct: int, hi_pct: int,
                    default: tuple[int, int]):
    """Working-hour bounds [lo, hi] (inclusive hours) from the logon-hour histogram of days < d.

    cum_before: (..., 24) Logon counts per hour-of-day over days < d. Integer arithmetic only, so batch
    and incremental agree exactly. Falls back to `default` when history is shorter than `min_hist` days.
    """
    cum_before = np.asarray(cum_before, dtype=np.int64)
    cumhr = np.cumsum(cum_before, axis=-1)
    total = cumhr[..., -1]
    lo = (cumhr * 100 >= lo_pct * total[..., None]).argmax(-1)
    hi = (cumhr * 100 >= hi_pct * total[..., None]).argmax(-1)
    ok = (np.asarray(hist_days) >= min_hist) & (total > 0)
    return np.where(ok, lo, default[0]), np.where(ok, hi, default[1])


def usual_mask(pcdays, tot_days, pct: int):
    """PC is 'usual' when used on >= pct% of the user's logon days so far (integer arithmetic)."""
    pcdays, tot_days = np.asarray(pcdays), np.asarray(tot_days)
    return (pcdays * 100 >= pct * tot_days) & (tot_days > 0)


def default_bounds(cfg: dict) -> tuple[int, int]:
    a, b = cfg["features"]["business_hours"]
    return a, b - 1


def load_categories(cfg: dict) -> dict[str, str]:
    """domain -> category from the approved domain list (unlisted domains have no category)."""
    p = Path(cfg["rules"]["category_file"])
    p = p if p.is_absolute() else ROOT / p
    with open(p, newline="") as f:
        return {r["domain"]: r["category"] for r in csv.DictReader(f)}


def signal_categories(cfg: dict) -> set[str]:
    return set(cfg["rules"]["rule6_categories"])
