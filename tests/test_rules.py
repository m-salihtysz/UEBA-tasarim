import numpy as np
import pytest

from ueba.common.config import load_config
from ueba.rules.catalog import evidence_points, rule_triggers

CFG = load_config()
FU = CFG["rules"]["file_usb_floor"]
BASE = {k: 0.0 for k in ("b_logon_off", "b_concurrent", "b_foreign_pc", "b_usb_off", "b_file_usb", "b_email_ext_mb",
                         "b_new_ext_rcpt", "b_new_signal_domains", "f_file_usb", "f_email_ext_mb", "f_new_ext_rcpt", "file_prior",
                         "z_file_usb", "z_email_ext_mb", "z_new_ext_rcpt")}


def fires(rule: int, **kw) -> bool:
    x = {k: np.array([v], dtype=float) for k, v in {**BASE, **kw}.items()}
    return bool(rule_triggers(x, CFG).get(rule, np.array([False]))[0])


# (rule, inputs, expected)
CASES = [
    (1, {"b_logon_off": 1}, True), (1, {"b_logon_off": 0}, False),
    (2, {"b_concurrent": 1}, True), (2, {}, False),
    (3, {"b_foreign_pc": 2}, True), (3, {}, False),
    (4, {"b_usb_off": 1}, True), (4, {}, False),
    # rule 5: needs a new in-USB file access, volume floor, z >= 3 and a file log (>= 5 prior events)
    (5, {"b_file_usb": 1, "f_file_usb": FU + 10, "z_file_usb": 3.5, "file_prior": 10}, True),
    (5, {"b_file_usb": 0, "f_file_usb": FU + 10, "z_file_usb": 3.5, "file_prior": 10}, False),
    (5, {"b_file_usb": 1, "f_file_usb": FU - 1, "z_file_usb": 9, "file_prior": 10}, False),      # below floor
    (5, {"b_file_usb": 1, "f_file_usb": FU + 10, "z_file_usb": 2.9, "file_prior": 10}, False),    # z too low
    (5, {"b_file_usb": 1, "f_file_usb": FU + 10, "z_file_usb": 9, "file_prior": 4}, False),       # no file log
    (5, {"b_file_usb": 1, "f_file_usb": FU + 10, "z_file_usb": np.nan, "file_prior": 10}, False), # NaN never fires
    (6, {"b_new_signal_domains": 1}, True), (6, {}, False),
    (7, {"b_email_ext_mb": 0.1, "f_email_ext_mb": 0.5, "z_email_ext_mb": 4}, True),
    (7, {"b_email_ext_mb": 0.1, "f_email_ext_mb": 0.1, "z_email_ext_mb": 4}, False),
    (7, {"b_email_ext_mb": 0.1, "f_email_ext_mb": 0.5, "z_email_ext_mb": 2}, False),
    (9, {"b_new_ext_rcpt": 1, "f_new_ext_rcpt": 5, "z_new_ext_rcpt": 3}, True),
    (9, {"b_new_ext_rcpt": 1, "f_new_ext_rcpt": CFG["rules"]["new_ext_rcpt_floor"] - 1, "z_new_ext_rcpt": 9}, False),
    (9, {"b_new_ext_rcpt": 0, "f_new_ext_rcpt": 5, "z_new_ext_rcpt": 9}, False),
]


@pytest.mark.parametrize("rule,inputs,expected", CASES)
def test_rule_table(rule, inputs, expected):
    assert fires(rule, **inputs) is expected


def test_catalog_has_eight_rules_without_8():
    cat = CFG["rules"]["catalog"]
    assert 8 not in cat and set(cat) == {1, 2, 3, 4, 5, 6, 7, 9}
    assert CFG["rules"]["rule6_enabled"] is True and CFG["rules"]["domain_categories_approved"] is True
    x = {k: np.array([1.0]) for k in BASE}
    assert set(rule_triggers(x, CFG)) == {1, 2, 3, 4, 5, 6, 7, 9}


def test_rule6_off_when_flag_closed():
    import copy
    cfg = copy.deepcopy(CFG)
    cfg["rules"]["rule6_enabled"] = False
    x = {k: np.array([1.0]) for k in BASE}
    assert 6 not in rule_triggers(x, cfg)


def test_rule6_signal_excludes_competitor_and_job_categories():
    sig = set(CFG["rules"]["rule6_categories"])
    assert sig == {"cloud_file_sharing", "image_hosting", "remote_access", "leak_site", "keylogger_tools",
                   "torrent_piracy"}
    assert "competitor_defense" not in sig and "job_search" not in sig


@pytest.mark.parametrize("rule,n,expected", [(1, 1, 2.5), (1, 2, 1.25), (3, 1, 16.0), (5, 1, 35.0), (9, 4, 6.25)])
def test_evidence_points_decay_with_trigger_order(rule, n, expected):
    assert evidence_points(rule, n, CFG) == pytest.approx(expected)
