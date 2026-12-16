"""Isolation Forest on the 4-values-per-feature input (docs/TASARIM.md 3.5) and validation ECDF calibration."""
import json
import time
from pathlib import Path

import joblib
import numpy as np
from sklearn.ensemble import IsolationForest

from ueba.features.spec import FEATURES

KINDS = ("zs", "zl", "zp", "nov")
INPUT_NAMES = [f"{f}__{k}" for f in FEATURES for k in KINDS]


def build_inputs(zs, zl, zp, nov, clip: float) -> np.ndarray:
    """(n, F) arrays -> (n, 4F) float32. Cold start (no personal history) falls back to the peer z; any remaining
    NaN becomes 0. z values are clipped to +-clip. Row-wise, hence causal."""
    zp_i = np.nan_to_num(zp, nan=0.0)
    zs_i = np.where(np.isnan(zs), zp_i, zs)
    zl_i = np.where(np.isnan(zl), zs_i, zl)
    zs_i = np.where(np.isnan(zs), zl_i, zs_i)
    nov_i = np.nan_to_num(nov, nan=0.0)
    z = np.clip(np.stack([zs_i, zl_i, zp_i], axis=-1), -clip, clip)
    out = np.concatenate([z, nov_i[..., None]], axis=-1)          # (n, F, 4)
    return out.reshape(out.shape[0], -1).astype(np.float32)


def train(cfg: dict, X: np.ndarray, seed: int) -> IsolationForest:
    a = cfg["anomaly"]
    model = IsolationForest(n_estimators=a["n_estimators"], max_samples=a["max_samples"], contamination="auto",
                            random_state=seed, n_jobs=4)
    return model.fit(X)


def anomaly_score(model: IsolationForest, X: np.ndarray) -> np.ndarray:
    """Higher = more anomalous."""
    return -model.score_samples(X)


def ecdf_grid(scores: np.ndarray, n: int = 10001) -> np.ndarray:
    return np.quantile(scores, np.linspace(0, 1, n))


def to_q(grid: np.ndarray, scores: np.ndarray) -> np.ndarray:
    """ECDF percentile in [0, 1]: fraction of the calibration scores <= score."""
    return np.searchsorted(grid, scores, side="right") / len(grid)


def save_artifact(path: Path, model, grid, meta: dict) -> None:
    path.mkdir(parents=True, exist_ok=True)
    joblib.dump({"model": model, "grid": grid, "meta": meta}, path / "model.joblib")


def load_artifact(path: Path) -> dict:
    art = joblib.load(path / "model.joblib")
    art["model"].n_jobs = 1                                        # per-hour scoring: avoid thread overhead
    return art


def register(registry: Path, meta: dict) -> None:
    registry.parent.mkdir(parents=True, exist_ok=True)
    with open(registry, "a") as f:
        f.write(json.dumps({**meta, "registered_at": time.strftime("%Y-%m-%dT%H:%M:%S")}) + "\n")
