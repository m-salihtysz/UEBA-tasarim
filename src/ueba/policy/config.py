"""Policy parameters: defaults live in config/default.yaml (frozen); the validation-derived thresholds and the account
class map live in config/policy.yaml (added in Faz 5, after the Faz 4 freeze)."""
import copy
import os
from pathlib import Path

import numpy as np
import yaml

from ueba.common.config import ROOT, path_of
from ueba.common.periods import load_periods


def load_policy_cfg(cfg: dict) -> dict:
    out = copy.deepcopy(cfg)
    base = Path(os.environ.get("UEBA_CONFIG", ROOT / "config" / "default.yaml")).parent      # also works inside the image
    extra = yaml.safe_load((base / "policy.yaml").read_text())
    out["policy"].update({k: v for k, v in extra.items() if k not in ("derived_from",)})
    return out


def account_class(role: str, classes: dict) -> str:
    for cls, roles in classes.items():
        if role in roles:
            return cls
    return "normal"


def derive_thresholds(cfg: dict, seed: int | None = None) -> dict:
    """Label-free, validation-only: medium = smallest risk threshold at which the median number of users exceeding it
    per day is <= the daily case budget; critical = the same with a target of 1 user per day."""
    seed = cfg["seed"] if seed is None else seed
    z = np.load(path_of(cfg, "features").parent / "runs" / f"seed{seed}" / "val_pass3.npz")
    import json
    from datetime import datetime
    meta = json.loads((path_of(cfg, "features") / "meta.json").read_text())
    d0 = datetime.strptime(meta["d0"], "%Y-%m-%d").date()
    a, b = load_periods(cfg)["validation"]
    sl = slice((a - d0).days, (b - d0).days + 1)
    present = z["present"].any(2)[:, sl]
    dm = np.where(present, np.nanmax(np.where(np.isnan(z["risk"][:, sl]), -np.inf, z["risk"][:, sl]), axis=2), -np.inf)
    grid = np.arange(0.5, 100.01, 0.5)
    med_per_day = {t: float(np.median((dm >= t).sum(0))) for t in grid}
    pick = lambda target: next((float(t) for t in grid if med_per_day[t] <= target), 100.0)
    budget = cfg["calibration"]["budget_users_per_day"]
    return {"threshold_medium": pick(budget), "threshold_critical": pick(1),
            "derived_from": {"period": [str(a), str(b)], "seed": seed, "rule": "median daily users above threshold <= target",
                             "targets": {"medium": budget, "critical": 1},
                             "median_users_at_medium": med_per_day[pick(budget)],
                             "median_users_at_critical": med_per_day[pick(1)]}}


def write_policy_yaml(cfg: dict) -> dict:
    d = derive_thresholds(cfg)
    d["account_classes"] = yaml.safe_load((ROOT / "config" / "policy.yaml").read_text())["account_classes"]
    d["case_close_hours"] = 72
    d["auto_freeze_risk"] = 90.0
    (ROOT / "config" / "policy.yaml").write_text(
        "# Faz 5 policy settings. Thresholds: validation period only, label-free (see derived_from).\n"
        "# account_classes: LDAP role -> class; anything unlisted is 'normal'.\n" + yaml.safe_dump(d, sort_keys=False))
    return d
