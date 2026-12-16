import os
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[3]


def load_config(path: str | None = None) -> dict:
    cfg_path = Path(path or os.environ.get("UEBA_CONFIG", ROOT / "config" / "default.yaml"))
    with open(cfg_path) as f:
        cfg = yaml.safe_load(f)
    cfg["duckdb"]["memory"] = os.environ.get("UEBA_DUCKDB_MEMORY", cfg["duckdb"]["memory"])
    cfg["duckdb"]["threads"] = int(os.environ.get("UEBA_DUCKDB_THREADS", cfg["duckdb"]["threads"]))
    return cfg


def path_of(cfg: dict, key: str) -> Path:
    p = Path(cfg["paths"][key])
    return p if p.is_absolute() else ROOT / p
