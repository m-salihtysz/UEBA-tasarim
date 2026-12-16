"""`ueba replay`: frozen config + frozen model, SHADOW as the recorded mode, ASSISTED/AUTONOMOUS simulated alongside."""
import copy
import json
import time
from pathlib import Path

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq

from ueba.anomaly import iforest
from ueba.common.config import path_of
from ueba.common.periods import load_periods
from ueba.policy.adapter import MockAdapter
from ueba.policy.config import account_class, load_policy_cfg
from ueba.policy.engine import PolicyEngine
from ueba.policy.repo import SqlRepo
from ueba.replay.engine import ReplayEngine
from ueba.risk.run import eps_vector, load_world, log

TABLES = ["cases", "alerts", "incident_actions", "appeals", "feedback_labels", "suppressions", "audit_log", "adapter_calls"]


def verify_frozen_models(cfg: dict) -> None:
    """The Faz 4 freeze covers config/model/category files; code and TASARIM.md legitimately grew in Faz 5, so only the
    config/, models/ and runs/ entries of freeze.json are re-checked here."""
    import hashlib
    from ueba.common.config import ROOT
    runs = path_of(cfg, "features").parent
    frozen = json.loads((runs / "runs" / "freeze.json").read_text())["sha256"]
    bad = []
    for k, digest in frozen.items():
        if not k.startswith(("config/", "models/", "runs/")):
            continue
        p = (ROOT / k) if k.startswith("config/") else runs / k
        h = hashlib.sha256()
        with open(p, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        if h.hexdigest() != digest:
            bad.append(k)
    if bad:
        raise SystemExit(f"frozen artifacts changed: {bad}")


def run_replay(cfg: dict, period: str = "test", db_url: str | None = None, seed: int | None = None) -> dict:
    cfg = load_policy_cfg(cfg)
    verify_frozen_models(cfg)
    seed = cfg["seed"] if seed is None else seed
    version = f"iforest-v1-seed{seed}"
    art = iforest.load_artifact(path_of(cfg, "features").parent / "models" / version)
    cfg = copy.deepcopy(cfg)
    cfg["baseline"]["poison_risk_threshold"] = art["meta"]["poison_threshold"]
    cfg["risk"]["chronic_c"] = art["meta"]["chronic_c"]
    users, ndays, d0, Xf, Xb, gids = load_world(cfg)
    per = load_periods(cfg)[period]
    sd, ed = (per[0] - d0).days, (per[1] - d0).days
    roles = {r[0]: (r[1], r[2]) for r in duckdb.connect().execute(
        f"SELECT user_pseudonym, arg_max(role, snapshot), arg_max(department, snapshot) "
        f"FROM read_parquet('{path_of(cfg, 'parquet') / 'ldap.parquet'}') GROUP BY 1").fetchall()}
    classes = cfg["policy"]["account_classes"]
    out_dir = path_of(cfg, "features").parent / "replay"
    out_dir.mkdir(parents=True, exist_ok=True)
    primary = SqlRepo.postgres(db_url) if db_url else SqlRepo.sqlite(str(out_dir / "primary.sqlite"))
    repos = {"SHADOW": primary, "ASSISTED": SqlRepo.sqlite(), "AUTONOMOUS": SqlRepo.sqlite()}
    engines = {}
    for mode, repo in repos.items():
        repo.set_state("mode", mode)
        repo.set_state("total_users", len(users))
        for u in users:
            role, dept = roles.get(u, ("unknown", "unknown"))
            repo.upsert_user(u, role, dept, account_class(role, classes))
        repo.commit()
        engines[mode] = PolicyEngine(cfg, repo, MockAdapter(repo), version, actor=f"policy-engine/{mode.lower()}")
    primary.x("INSERT INTO model_registry (version, seed, params, train_start, train_end, registered_at) VALUES (%s,%s,%s,%s,%s,%s)",
              (version, seed, json.dumps({k: art["meta"][k] for k in ("n_estimators", "max_samples", "poison_threshold", "chronic_c")}),
               art["meta"]["train_range"][0], art["meta"]["train_range"][1], time.strftime("%Y-%m-%dT%H:%M:%S")))
    rp = ReplayEngine(cfg, art, Xf, Xb, gids, d0, users, eps_vector(cfg), engines, sd, ed)
    stats = rp.run(log)
    for k, v in {**stats, "period": period, "mode": "SHADOW", "model_version": version}.items():
        primary.set_replay(k, v)
    for mode, repo in repos.items():
        repo.commit()
        for t in TABLES:
            rows = repo.export(t)
            (out_dir / mode.lower()).mkdir(exist_ok=True)
            pq.write_table(pa.Table.from_pylist(rows) if rows else pa.table({"id": pa.array([], pa.int64())}),
                           out_dir / mode.lower() / f"{t}.parquet")
    stats["blast_radius_final"] = {m: r.blast_radius() for m, r in repos.items()}
    (out_dir / "stats.json").write_text(json.dumps(stats, indent=1, default=str))
    log(f"replay done: {stats['hours']} hours, median {stats['median_ms_per_hour']:.2f} ms/hour")
    return stats
