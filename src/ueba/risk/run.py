"""Faz 3 drivers: train + calibrate the Isolation Forest, then score the whole timeline offline."""
import json
import time
from datetime import datetime, timedelta
from pathlib import Path

import duckdb
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from ueba.anomaly import iforest
from ueba.baseline.peers import month_groups
from ueba.common.config import path_of
from ueba.common.duck import connect
from ueba.common.periods import effective_train, load_periods
from ueba.features.spec import FEATURES
from ueba.features.tensors import load_tensor
from ueba.risk.offline import run_offline
from ueba.risk.scoring import RULE_B


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def eps_vector(cfg: dict) -> np.ndarray:
    b = cfg["baseline"]
    return np.array([b["epsilon"].get(f, b["epsilon_default"]) for f in FEATURES], dtype=np.float32)


def _inputs_from_parquet(con, glob: str, where: str, sample: int | None, seed: int, clip: float):
    cols = ", ".join(f"{k}_{f}" for k in iforest.KINDS for f in FEATURES)
    samp = f"USING SAMPLE reservoir({sample} ROWS) REPEATABLE ({seed})" if sample else ""
    data = con.execute(
        f"SELECT {cols} FROM (SELECT * FROM read_parquet('{glob}', hive_partitioning=true) WHERE {where}) {samp}"
    ).fetchnumpy()
    arr = {k: np.stack([np.asarray(data[f"{k}_{f}"].filled(np.nan) if hasattr(data[f"{k}_{f}"], "filled")
                                   else data[f"{k}_{f}"], dtype=np.float32) for f in FEATURES], axis=1)
           for k in iforest.KINDS}
    return iforest.build_inputs(arr["zs"], arr["zl"], arr["zp"], arr["nov"], clip)


def train_model(cfg: dict, seed: int | None = None) -> dict:
    seed = cfg["seed"] if seed is None else seed
    feat = path_of(cfg, "features")
    glob = str(feat / "baselines" / "*" / "*.parquet")
    a, b = effective_train(cfg)
    va, vb = load_periods(cfg)["validation"]
    con = duckdb.connect()
    con.execute(f"SET memory_limit='{cfg['duckdb']['memory']}'")
    con.execute("SET threads=1")                                    # reproducible reservoir sample
    rng = lambda lo, hi: f"h >= TIMESTAMP '{lo} 00:00:00' AND h < TIMESTAMP '{hi} 00:00:00' + INTERVAL 1 DAY"
    log(f"training rows: effective train {a}..{b}")
    X = _inputs_from_parquet(con, glob, rng(a, b), cfg["anomaly"]["train_sample_rows"], seed, cfg["anomaly"]["z_clip"])
    log(f"fit IsolationForest on {X.shape}")
    model = iforest.train(cfg, X, seed)
    log("calibration scores on the validation period")
    con.execute(f"SET threads={cfg['duckdb']['threads']}")
    Xv = _inputs_from_parquet(con, glob, rng(va, vb), None, seed, cfg["anomaly"]["z_clip"])
    model.n_jobs = 4
    sc = np.concatenate([iforest.anomaly_score(model, Xv[i:i + 200_000]) for i in range(0, len(Xv), 200_000)])
    grid = iforest.ecdf_grid(sc)
    meta = {"version": f"iforest-v1-seed{seed}", "seed": seed, "n_estimators": cfg["anomaly"]["n_estimators"],
            "max_samples": cfg["anomaly"]["max_samples"], "z_clip": cfg["anomaly"]["z_clip"],
            "train_range": [str(a), str(b)], "warmup_days_excluded": cfg["periods"]["warmup_days"],
            "train_rows": int(X.shape[0]), "calibration_range": [str(va), str(vb)],
            "calibration_rows": int(Xv.shape[0]), "inputs": iforest.INPUT_NAMES,
            "label_free": True, "calibration": "ECDF of validation anomaly scores (10001-point grid)"}
    out = path_of(cfg, "features").parent / "models" / meta["version"]
    iforest.save_artifact(out, model, grid, meta)
    iforest.register(out.parent / "registry.jsonl", meta)
    log(f"saved {out}")
    return meta


def load_world(cfg: dict):
    """Feature tensors, peer groups and metadata from the Faz 2 outputs."""
    feat = path_of(cfg, "features")
    meta = json.loads((feat / "meta.json").read_text())
    users, ndays = meta["users"], meta["ndays"]
    d0 = datetime.strptime(meta["d0"], "%Y-%m-%d").date()
    dmax = datetime.strptime(meta["dmax"], "%Y-%m-%d").date()
    con = duckdb.connect(str(path_of(cfg, "tmp") / "features.duckdb"), read_only=True)
    con.execute(f"SET memory_limit='{cfg['duckdb']['memory']}'")
    U, F = len(users), len(FEATURES)
    log("loading tensors")
    Xf = load_tensor(con, users, d0, ndays, "f", FEATURES).reshape(U, ndays, 24, F)
    Xb = load_tensor(con, users, d0, ndays, "b", RULE_B).reshape(U, ndays, 24, len(RULE_B))
    con.close()
    gids = month_groups(str(path_of(cfg, "parquet") / "ldap.parquet"), users, d0, dmax, cfg)
    return users, ndays, d0, Xf, Xb, gids


def save_run(path: Path, res: dict, Xf: np.ndarray) -> None:
    """Hourly arrays needed by the evaluation protocol and the ablation replays (pseudonymous, git-ignored)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    keep = {k: res[k] for k in ("q", "risk", "score", "zmax", "b_fast", "b_slow", "trig", "exclude") if k in res}
    np.savez_compressed(path, present=~np.isnan(Xf[..., 0]), **keep)


def calibrate_model(cfg: dict, seed: int | None = None, select: bool = False) -> dict:
    """Train the forest for `seed`, then calibrate (c, poisoning threshold, q) on validation; label-free."""
    from ueba.risk.calibrate import calibrate
    seed = cfg["seed"] if seed is None else seed
    meta0 = train_model(cfg, seed)
    mdir = path_of(cfg, "features").parent / "models" / meta0["version"]
    art = iforest.load_artifact(mdir)
    users, ndays, d0, Xf, Xb, gids = load_world(cfg)
    out = calibrate(cfg, art, Xf, Xb, gids, d0, eps_vector(cfg), select, seed)
    grid = out.pop("grid")
    r3 = out.pop("val_arrays")
    save_run(path_of(cfg, "features").parent / "runs" / f"seed{seed}" / "val_pass3.npz", r3, Xf)
    meta = {**art["meta"], "calibration": "ECDF of validation anomaly scores of the masked loop (re-calibrated once)",
            "poison_threshold": out["poison_threshold"], "chronic_c": out["chronic_c"],
            "calibrated_at": time.strftime("%Y-%m-%dT%H:%M:%S")}
    iforest.save_artifact(mdir, art["model"], grid, meta)
    iforest.register(mdir.parent / "registry.jsonl", meta)
    rep = path_of(cfg, "reports") / "faz3" / f"kalibrasyon_seed{seed}.json"
    rep.parent.mkdir(parents=True, exist_ok=True)
    rep.write_text(json.dumps(out, indent=1, default=str))
    if select:
        import re
        from ueba.common.config import ROOT
        p = ROOT / "config" / "default.yaml"
        p.write_text(re.sub(r"(chronic_c: )[0-9.]+", rf"\g<1>{out['chronic_c']}", p.read_text()))
    log(f"calibrated {meta0['version']}: c={out['chronic_c']}, poison threshold={out['poison_threshold']:.3f}")
    return out


def score_all(cfg: dict, version: str, out_dir: Path) -> dict:
    import copy
    art = iforest.load_artifact(path_of(cfg, "features").parent / "models" / version)
    cfg = copy.deepcopy(cfg)
    if "poison_threshold" in art["meta"]:                          # per-seed calibration (Faz 3)
        cfg["baseline"]["poison_risk_threshold"] = art["meta"]["poison_threshold"]
        cfg["risk"]["chronic_c"] = art["meta"]["chronic_c"]
    users, ndays, d0, Xf, Xb, gids = load_world(cfg)
    log("scoring day by day (poisoning mask + chronic damping active)")
    res = run_offline(cfg, art, Xf, Xb, gids, d0, eps_vector(cfg), log=log, keep_trig=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    present = ~np.isnan(Xf[..., 0])
    ua = np.array(users)
    months = sorted({(d0 + timedelta(days=i)).strftime("%Y-%m") for i in range(ndays)})
    for m in months:
        idx = [i for i in range(ndays) if (d0 + timedelta(days=i)).strftime("%Y-%m") == m]
        sl = slice(idx[0], idx[-1] + 1)
        ui, di, si = np.nonzero(present[:, sl])
        hh = (np.datetime64(datetime.combine(d0, datetime.min.time()), "us")
              + ((di + idx[0]) * 24 + si).astype("int64") * np.timedelta64(3600 * 10**6, "us"))
        cols = {"user_pseudonym": pa.array(ua[ui]), "h": pa.array(hh)}
        for k in ("q", "qmax", "b", "b_fast", "b_slow", "a", "d", "k", "risk"):
            cols[k] = pa.array(res[k][:, sl][ui, di, si])
        (out_dir / "risk" / f"month={m}").mkdir(parents=True, exist_ok=True)
        pq.write_table(pa.table(cols), out_dir / "risk" / f"month={m}" / "part-0.parquet", compression="zstd")
    ev = res["evidence"]
    t = ev[:, 1].astype("int64")
    pq.write_table(pa.table({
        "user_pseudonym": pa.array(ua[ev[:, 0].astype(int)]),
        "h": pa.array(np.datetime64(datetime.combine(d0, datetime.min.time()), "us")
                      + t * np.timedelta64(3600 * 10**6, "us")),
        "rule_id": pa.array(ev[:, 2].astype(np.int32)), "n": pa.array(ev[:, 3].astype(np.int32)),
        "points": pa.array(ev[:, 4]), "points_undamped": pa.array(ev[:, 5]),
        "chronic_days": pa.array(ev[:, 6].astype(np.int32)), "mad_zero": pa.array(ev[:, 7].astype(bool)),
        "peer_fallback": pa.array(ev[:, 8].astype(bool))}), out_dir / "evidence.parquet", compression="zstd")
    np.save(out_dir / "poisoned_user_days.npy", res["exclude"])
    seed = art["meta"]["seed"]
    save_run(path_of(cfg, "features").parent / "runs" / f"seed{seed}" / "full.npz", res, Xf)
    summ = {"user_days_masked": int(res["exclude"].sum()), "version": version, "model": art["meta"]}
    (out_dir / "summary.json").write_text(json.dumps(summ, indent=2, default=str))
    log("done")
    return summ
