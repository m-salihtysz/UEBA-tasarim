"""Faz 4 drivers: validation threshold tuning, pre-test freeze, single test evaluation, ablation tables."""
import csv
import hashlib
import json
import time
from datetime import datetime
from pathlib import Path

import numpy as np
import yaml

from ueba.common.config import ROOT, path_of
from ueba.evaluation import ablation as ab
from ueba.evaluation import protocol as pr


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def _meta(cfg: dict):
    m = json.loads((path_of(cfg, "features") / "meta.json").read_text())
    return m["users"], datetime.strptime(m["d0"], "%Y-%m-%d").date(), m["ndays"]


def _runs(cfg: dict) -> Path:
    return path_of(cfg, "features").parent / "runs"


def _load(cfg: dict, seed: int, kind: str) -> dict:
    z = np.load(_runs(cfg) / f"seed{seed}" / f"{kind}.npz")
    return {k: z[k] for k in z.files}


def _extras(cfg: dict) -> dict:
    z = np.load(_runs(cfg) / "extras.npz")
    return {k: z[k] for k in z.files}


def make_extras(cfg: dict) -> None:
    users, d0, D = _meta(cfg)
    ex = ab.build_extras(cfg, users, d0, D, str(path_of(cfg, "parquet") / "events" / "*" / "*.parquet"),
                         str(path_of(cfg, "parquet") / "ldap.parquet"))
    np.savez_compressed(_runs(cfg) / "extras.npz", **ex)
    log(f"extras written: rule-6 cloud triggers {int(ex['rule6_cloud'].sum())}, leavers {(ex['exit_day'] < 10**6).sum()}")


def scores(cfg: dict, name: str, arr: dict, extras: dict):
    """(daily score, daily tie-break, present-day mask) of a variant."""
    present = arr["present"]
    hourly = np.where(present, ab.variant_hourly(name, cfg, arr, extras), np.nan)
    tie = pr.daily(np.where(present, arr["score"], np.nan))
    return pr.daily(hourly), tie, present.any(2)


# ---------------------------------------------------------------- validation tuning ---------------------------------
def tune_thresholds(cfg: dict) -> dict:
    """Per seed and variant: alarm threshold with the best validation actor F1 at the daily budget (labels used only
    for this). Writes config/thresholds.yaml and reports/faz4/tablo_dogrulama_esik.csv."""
    users, d0, D = _meta(cfg)
    labels = pr.build_labels(cfg, users, d0, D)
    ev, extras = cfg["evaluation"], _extras(cfg)
    th, rows = {}, []
    for seed in ev["seeds"]:
        arr = _load(cfg, seed, "val_pass3")
        for name in ab.VARIANTS:
            sc, tie, pres = scores(cfg, name, arr, extras)
            theta, table = pr.tune_theta(sc, tie, pres, labels, "validation", ev["daily_case_budget"],
                                         ev["threshold_quantiles"])
            th.setdefault(name, {})[seed] = None if not np.isfinite(theta) else float(theta)
            best = next(r for r in table if r["theta"] == theta)
            rows.append({"variant": name, "seed": seed, "theta": theta, **{k: best[k] for k in best if k != "theta"}})
            if name == "full":
                _write(ROOT / "reports" / "faz4" / f"tablo_dogrulama_esik_full_seed{seed}.csv", table)
            log(f"seed {seed} {name}: theta={theta:.4g} val recall={best['recall']:.2f} f1={best['f1']:.2f}")
    (ROOT / "config" / "thresholds.yaml").write_text(
        "# Alarm thresholds tuned on the VALIDATION period only (actor F1 at the daily budget).\n"
        "# null = no threshold (rank only). Frozen before the test run.\n" + yaml.safe_dump(th, sort_keys=True))
    _write(ROOT / "reports" / "faz4" / "tablo_dogrulama_esik.csv", rows)
    return th


def _write(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if rows:
        with open(path, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)


# ---------------------------------------------------------------- freeze ---------------------------------------------
def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def current_hashes(cfg: dict) -> dict:
    files = {"config/default.yaml": ROOT / "config" / "default.yaml",
             "config/thresholds.yaml": ROOT / "config" / "thresholds.yaml",
             "config/domain_categories.csv": ROOT / "config" / "domain_categories.csv",
             "docs/TASARIM.md": ROOT / "docs" / "TASARIM.md"}
    mdir = path_of(cfg, "features").parent / "models"
    for seed in cfg["evaluation"]["seeds"]:
        files[f"models/iforest-v1-seed{seed}/model.joblib"] = mdir / f"iforest-v1-seed{seed}" / "model.joblib"
        files[f"runs/seed{seed}/val_pass3.npz"] = _runs(cfg) / f"seed{seed}" / "val_pass3.npz"
    files["runs/extras.npz"] = _runs(cfg) / "extras.npz"
    out = {k: _sha(v) for k, v in files.items()}
    src = hashlib.sha256()
    for p in sorted((ROOT / "src" / "ueba").rglob("*.py")):
        src.update(p.relative_to(ROOT).as_posix().encode())
        src.update(p.read_bytes())
    out["src/ueba/**/*.py (combined)"] = src.hexdigest()
    return out


def freeze(cfg: dict) -> dict:
    h = current_hashes(cfg)
    stamp = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    (_runs(cfg)).mkdir(parents=True, exist_ok=True)
    (_runs(cfg) / "freeze.json").write_text(json.dumps({"frozen_at": stamp, "sha256": h}, indent=1))
    md = ["# Faz 4 — Test öncesi dondurma", "",
          f"Zaman: {stamp}. Bu andan sonra config, model dosyaları, eşikler, kural kataloğu, domain kategorileri ve kod "
          "değişmez; `ueba score` ve `ueba evaluate` özetler değişmişse çalışmayı reddeder. Test dönemi bu dondurmadan "
          "sonra tek seferlik koşturulur.", "", "| dosya | SHA-256 |", "|---|---|"]
    md += [f"| `{k}` | `{v}` |" for k, v in h.items()]
    (ROOT / "reports" / "faz4_donma.md").write_text("\n".join(md) + "\n")
    return h


def verify_freeze(cfg: dict) -> None:
    fp = _runs(cfg) / "freeze.json"
    if not fp.exists():
        raise SystemExit("not frozen: run `ueba freeze` first (test period must not be scored before the freeze)")
    frozen = json.loads(fp.read_text())["sha256"]
    now = current_hashes(cfg)
    diff = [k for k in frozen if frozen[k] != now.get(k)]
    if diff:
        raise SystemExit(f"frozen files changed after the freeze: {diff}")


# ---------------------------------------------------------------- test evaluation -----------------------------------
def evaluate_test(cfg: dict, force: bool = False) -> dict:
    verify_freeze(cfg)
    lock = _runs(cfg) / "test_evaluated.json"
    if lock.exists() and not force:
        raise SystemExit("the test period was already evaluated (single run); refusing to repeat")
    users, d0, D = _meta(cfg)
    labels = pr.build_labels(cfg, users, d0, D)
    ev, extras = cfg["evaluation"], _extras(cfg)
    th = yaml.safe_load((ROOT / "config" / "thresholds.yaml").read_text())
    a, b = labels.periods["test"]
    out = {"main": [], "curve": [], "scenario": [], "carry": [], "ablation": []}
    caught_by = {}                                                   # (variant, budget) -> list over seeds
    for seed in ev["seeds"]:
        arr = _load(cfg, seed, "full")
        for name in ab.VARIANTS:
            sc, tie, pres = scores(cfg, name, arr, extras)
            theta = th[name][seed]
            theta = -np.inf if theta is None else theta
            excl = labels.excluded("test")
            for bud in sorted(set(ev["budgets"]) | set(range(1, 21))):
                for use_theta, label in ((True, "esik"), (False, "esiksiz")):
                    cases = pr.select_cases(sc, tie, pres, excl, range(a, b + 1), theta if use_theta else -np.inf, bud)
                    r = pr.evaluate_cases(cases, labels, "test")
                    if use_theta:
                        caught_by.setdefault((name, bud), []).append(r.caught)
                    if name == "full":
                        out["curve"].append({"seed": seed, "budget": bud, "threshold": label, "recall": r.recall,
                                             "caught": int(r.caught.sum()), "n_insiders": len(r.caught)})
                    if bud == ev["daily_case_budget"] and use_theta:
                        ap = pr.pr_auc(sc, pres, labels, "test")
                        row = {"variant": name, "seed": seed, "theta": theta, "recall": r.recall,
                               "caught": int(r.caught.sum()), "n_insiders": len(r.caught),
                               "median_delay_days": float(np.median(r.delays)) if r.delays else float("nan"),
                               "case_precision": r.case_precision, "actor_precision": r.actor_precision,
                               "actor_f1": r.f1, "fp_cases_per_day": r.fp_per_day, "cases": r.n_cases, "pr_auc_user_day": ap}
                        out["ablation"].append(row)
                        if name == "full":
                            out["main"].append(row)
                            for sc_id in sorted({i.scenario for i in r.insiders}):
                                m = np.array([i.scenario == sc_id for i in r.insiders])
                                out["scenario"].append({"seed": seed, "scenario": sc_id, "insiders": int(m.sum()),
                                                        "caught": int(r.caught[m].sum())})
                            # carry-over insiders (excluded from the main metric): were they flagged on those days?
                            free = pr.select_cases(sc, tie, pres, np.zeros_like(excl), range(a, b + 1), theta, bud)
                            for i in labels.insiders:
                                if i.home != "test" and i.end >= a and i.start <= b:
                                    lo, hi = max(i.start, a), min(i.end, b)
                                    out["carry"].append({"seed": seed, "user": i.user, "home": i.home,
                                                         "test_days_in_window": hi - lo + 1,
                                                         "case_on_those_days": bool(free[i.ui, lo:hi + 1].any())})
    # bootstrap (actors resampled jointly across seeds)
    boots = []
    for (name, bud), lst in sorted(caught_by.items()):
        m, lo, hi = pr.bootstrap_recall(np.stack(lst), ev["bootstrap"], ev["bootstrap_seed"])
        sd = float(np.std([x.mean() for x in lst], ddof=1))
        boots.append({"variant": name, "budget": bud, "mean_recall_over_seeds": m, "ci95_low": lo, "ci95_high": hi,
                      "seed_std": sd, "n_insiders": len(lst[0]), "seed42_recall": float(lst[0].mean())})
    out["bootstrap"] = boots
    ts = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    lock.write_text(json.dumps({"evaluated_at": ts}))
    rep = ROOT / "reports" / "faz4"
    for k in ("main", "curve", "scenario", "carry", "ablation", "bootstrap"):
        _write(rep / f"tablo_test_{k}.csv", out[k])
    log("test evaluation written to reports/faz4/")
    return out
