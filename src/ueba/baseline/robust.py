"""Robust z-scores (median/MAD) from same-hour-of-day history; strictly causal day-by-day computation."""
import numpy as np

MAD_SCALE = 1.4826


def window_stats(win: np.ndarray, min_obs: int):
    """win: (U, w, 24, F) float32, NaN = unobserved. Returns (median, mad, wsum), NaN where fewer than min_obs obs.

    Exact. Cells where more than half the observations are 0 have median 0 and MAD 0 without sorting."""
    valid = ~np.isnan(win)
    n = valid.sum(1)
    zeros = (win == 0).sum(1)
    med = np.zeros(n.shape, dtype=np.float32)
    mad = np.zeros(n.shape, dtype=np.float32)
    need = (n >= min_obs) & (zeros * 2 <= n)
    if need.any():
        cells = np.moveaxis(win, 1, -1)[need]                      # (Nc, w)
        nc = n[need]
        ar = np.arange(len(nc))
        lo_i, hi_i = (nc - 1) // 2, nc // 2
        s = np.sort(cells, axis=1)                                 # NaN sorts last
        m = (s[ar, lo_i] + s[ar, hi_i]) / 2
        s2 = np.sort(np.abs(cells - m[:, None]), axis=1)
        med[need] = m
        mad[need] = (s2[ar, lo_i] + s2[ar, hi_i]) / 2
    wsum = np.nansum(win, axis=1)
    bad = n < min_obs
    med[bad] = np.nan
    mad[bad] = np.nan
    return med, mad, wsum


def robust_z(x: np.ndarray, med: np.ndarray, mad: np.ndarray, eps: np.ndarray) -> np.ndarray:
    return (x - med) / np.maximum(MAD_SCALE * mad, eps)


def day_window_stats(X: np.ndarray, d: int, exclude: np.ndarray | None, short_days: int, long_days: int,
                     min_obs: int) -> dict:
    """Median/MAD/sum over the same-hour history of days < d, for the short and long windows.

    X: (U, D, 24, F). exclude: (U, D) bool; masked user-days (risk >= threshold) are removed from the windows
    (poisoning protection). Returns {'short': (med, mad, wsum) | None, 'long': ...}, each array (U, 24, F)."""
    out = {}
    for name, w in (("short", short_days), ("long", long_days)):
        a = max(0, d - w)
        if d - a <= 0:
            out[name] = None
            continue
        win = X[:, a:d]
        if exclude is not None:
            win = np.where(exclude[:, a:d, None, None], np.nan, win)
        out[name] = window_stats(win, min_obs)
    return out


def apply_stats(x: np.ndarray, stats: dict, eps: np.ndarray):
    """z_short, z_long, novelty for values x, given window statistics sliced to the same shape as x."""
    nan = np.full(x.shape, np.nan, dtype=np.float32)
    zs = nan if stats["short"] is None else robust_z(x, stats["short"][0], stats["short"][1], eps).astype(np.float32)
    if stats["long"] is None:
        return zs, nan, nan
    med, mad, wsum = stats["long"]
    zl = robust_z(x, med, mad, eps).astype(np.float32)
    nov = np.where(np.isnan(med), np.nan, ((x > 0) & (wsum == 0)).astype(np.float32)).astype(np.float32)
    return zs, zl, nov


def slice_stats(stats: dict, s: int) -> dict:
    return {k: None if v is None else tuple(a[:, s] for a in v) for k, v in stats.items()}


def day_baselines(X: np.ndarray, d: int, exclude: np.ndarray | None, eps: np.ndarray,
                  short_days: int, long_days: int, min_obs: int):
    """z_short, z_long, novelty for all 24 hours of day d using only days < d."""
    return apply_stats(X[:, d], day_window_stats(X, d, exclude, short_days, long_days, min_obs), eps)


def peer_z(xd: np.ndarray, gid: np.ndarray, eps: np.ndarray, min_members: int) -> np.ndarray:
    """Cross-sectional robust z at the same hours within each peer group. xd: (U, 24, F); gid: (U,) (-1 = none)."""
    out = np.full(xd.shape, np.nan, dtype=np.float32)
    for g in np.unique(gid[gid >= 0]):
        idx = np.nonzero(gid == g)[0]
        a = xd[idx]
        n = (~np.isnan(a)).sum(0)
        with np.errstate(all="ignore"):
            med = np.nanmedian(a, axis=0)
            mad = np.nanmedian(np.abs(a - med), axis=0)
        z = robust_z(a, med, mad, eps)
        z[:, n < min_members] = np.nan
        out[idx] = z
    return out
