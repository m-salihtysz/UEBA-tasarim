"""Alert explanation (docs/TASARIM.md 3.7): rule evidence + SHAP top-3 features + real value vs personal / peer median."""
import numpy as np
import shap

from ueba.anomaly.iforest import INPUT_NAMES, KINDS, build_inputs
from ueba.baseline.robust import day_window_stats, peer_z
from ueba.features.spec import FEATURES


def top_features(model, x_row: np.ndarray, k: int = 3) -> list[dict]:
    """SHAP TreeExplainer on the Isolation Forest. A negative SHAP value lowers the forest's normality score,
    i.e. pushes towards 'anomalous'; the 4 inputs of a feature are summed to a per-feature contribution."""
    sv = shap.TreeExplainer(model).shap_values(x_row.reshape(1, -1))[0]
    contrib = -sv.reshape(len(FEATURES), len(KINDS)).sum(1)                 # + = towards anomalous
    order = np.argsort(-contrib)[:k]
    return [{"feature": FEATURES[i], "shap": float(contrib[i])} for i in order]


def alert_card(cfg: dict, artifact: dict, X: np.ndarray, eps: np.ndarray, gid: np.ndarray, d: int, s: int, u: int,
               evidence: list[dict], exclude: np.ndarray | None = None) -> dict:
    """X: (U, D, 24, F) tensor. Numbers come from the baseline, not from SHAP; nothing is typed by hand."""
    b = cfg["baseline"]
    stats = day_window_stats(X, d, exclude, b["short_days"], b["long_days"], b["min_obs_days"])
    from ueba.baseline.robust import apply_stats, slice_stats
    sl = slice_stats(stats, s)
    xh = X[:, d, s]
    zs, zl, nov = apply_stats(xh, sl, eps)
    zp = peer_z(xh[:, None, :], gid, eps, b["min_peer_members"])[:, 0, :]
    row = build_inputs(zs[u:u + 1], zl[u:u + 1], zp[u:u + 1], nov[u:u + 1], cfg["anomaly"]["z_clip"])[0]
    peers = np.nonzero(gid == gid[u])[0] if gid[u] >= 0 else np.array([u])
    top = []
    for t in top_features(artifact["model"], row):
        j = FEATURES.index(t["feature"])
        med = sl["long"][0][u, j] if sl["long"] is not None else np.nan
        peer_med = float(np.nanmedian(xh[peers, j]))
        actual = float(xh[u, j])
        top.append({**t, "actual": actual, "personal_median": None if np.isnan(med) else float(med),
                    "peer_median": peer_med,
                    "times_personal": None if (np.isnan(med) or med <= 0) else actual / float(med)})
    return {"evidence": evidence, "top_features": top}
