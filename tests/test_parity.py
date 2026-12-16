import copy
from datetime import datetime

import pytest

from fixtures import CATEGORIES, make_events, to_duckdb
from ueba.common.config import load_config
from ueba.features.batch import build_hourly
from ueba.features.incremental import replay
from ueba.features.spec import BUCKETS

COLS = [f"b_{c}" for c in BUCKETS] + [f"f_{c}" for c in BUCKETS] + ["f_pcs"]


@pytest.fixture(scope="module")
def cfg():
    c = copy.deepcopy(load_config())
    c["features"]["shared_pc_min_users"] = 4      # small synthetic company
    return c


@pytest.fixture(scope="module")
def events():
    return make_events()


def test_batch_and_incremental_features_match(cfg, events):
    con = to_duckdb(events)
    meta = build_hourly(con, cfg, categories=CATEGORIES)
    batch = {(r[0], r[1]): r[2:] for r in con.execute(f'SELECT u, h, {", ".join(COLS)} FROM hourly').fetchall()}
    inc = replay(cfg, events, meta["d0"], CATEGORIES)
    assert set(batch) == set(inc)
    last3 = [k for k in batch if k[1] >= datetime(2010, 4, 12)]   # the 3-day slice after full warm-up
    assert last3
    bad = []
    for k, vals in batch.items():
        for c, v in zip(COLS, vals):
            if abs(float(v) - float(inc[k][c])) > 1e-6:
                bad.append((k, c, v, inc[k][c]))
    assert not bad, bad[:10]


def test_fixture_exercises_the_rule_features(cfg, events):
    con = to_duckdb(events)
    build_hourly(con, cfg, categories=CATEGORIES)
    tot = dict(zip(BUCKETS, con.execute(f'SELECT {", ".join(f"sum(b_{c})" for c in BUCKETS)} FROM hourly').fetchone()))
    for c in ("logon_off", "foreign_pc", "concurrent", "usb", "usb_off", "file_usb", "email_ext", "email_ext_mb",
              "new_ext_rcpt", "new_domains", "http", "signal_visits", "new_signal_domains", "job_visits"):
        assert tot[c] > 0, c
