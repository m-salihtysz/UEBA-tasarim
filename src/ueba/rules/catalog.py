"""Rule catalog (docs/TASARIM.md 3.4, Faz 2 definitions). Pure functions over arrays: batch and live share them."""
import numpy as np


def rule_triggers(x: dict, cfg: dict) -> dict[int, np.ndarray]:
    """Boolean trigger per rule id. `x` holds arrays of equal shape:
    b_* (this hour), f_* (24 h), z_* (effective robust z: long if available else peer), file_prior (prior file events).
    Rule 8 is not in the catalog (no download info). Rule 6 fires on the first visit of a user to a signal-category domain."""
    r, z0 = cfg["rules"], cfg["rules"]["high_volume_z"]
    ge = lambda a, v: np.nan_to_num(np.asarray(a, dtype=float), nan=-np.inf) >= v   # NaN never triggers
    out = {
        1: x["b_logon_off"] >= 1,
        2: x["b_concurrent"] >= 1,
        3: x["b_foreign_pc"] >= 1,
        4: x["b_usb_off"] >= 1,
        5: (x["b_file_usb"] >= 1) & (x["f_file_usb"] >= r["file_usb_floor"]) & ge(x["z_file_usb"], z0)
           & (x["file_prior"] >= r["file_rule_min_prior_events"]),
        7: (x["b_email_ext_mb"] > 0) & (x["f_email_ext_mb"] >= r["email_ext_mb_floor"]) & ge(x["z_email_ext_mb"], z0),
        9: (x["b_new_ext_rcpt"] >= 1) & (x["f_new_ext_rcpt"] >= r["new_ext_rcpt_floor"]) & ge(x["z_new_ext_rcpt"], z0),
    }
    if r.get("rule6_enabled") and r.get("domain_categories_approved"):
        out[6] = x["b_new_signal_domains"] >= 1
    return {k: np.asarray(v) for k, v in out.items()}


def evidence_points(rule_id: int, n, cfg: dict):
    """Evidence = base points x confidence x (1 / n); n = rank of the trigger among the rule's triggers in 24 h."""
    c = cfg["rules"]["catalog"][rule_id]
    return c["points"] * c["confidence"] / np.asarray(n, dtype=float)
