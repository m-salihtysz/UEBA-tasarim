"""Cumulative risk (docs/TASARIM.md 3.6). One implementation for offline replay and live scoring."""
import numpy as np

CHANNELS = ["logon", "device", "file", "email", "http"]


class RiskEngine:
    """Two exponentially decaying evidence counters + anomaly term + channel diversity, for n users.

    step() advances `dt` hours: B_fast = B_fast * 2^(-dt/72h) + sum p_e; B_slow decays with a 14-day half-life."""

    def __init__(self, cfg: dict, n: int):
        r = cfg["risk"]
        self.r, self.n = r, n
        self.fast = np.zeros(n)
        self.slow = np.zeros(n)
        self.q_buf = np.zeros((24, n))                       # last 24 hourly q values
        self.ch_buf = np.zeros((int(r["diversity_window_hours"]), n, len(CHANNELS)), dtype=bool)
        self.ptr_q = 0
        self.ptr_c = 0

    def step(self, pts: np.ndarray, chan: np.ndarray, q: np.ndarray, dt: float = 1.0) -> dict:
        r = self.r
        self.fast = self.fast * 2.0 ** (-dt / r["half_life_fast_hours"]) + pts
        self.slow = self.slow * 2.0 ** (-dt / (r["half_life_slow_days"] * 24.0)) + pts
        b = np.maximum(self.fast, r["lambda_slow"] * self.slow)
        self.q_buf[self.ptr_q] = np.nan_to_num(q, nan=0.0)
        self.ptr_q = (self.ptr_q + 1) % len(self.q_buf)
        qmax = self.q_buf.max(0)
        a = r["anomaly_max_points"] * np.clip((qmax - 0.95) / 0.05, 0.0, 1.0)
        self.ch_buf[self.ptr_c] = chan
        self.ptr_c = (self.ptr_c + 1) % len(self.ch_buf)
        k = self.ch_buf.any(0).sum(-1)
        d = np.minimum(r["diversity_cap"], 1.0 + r["diversity_step"] * (np.maximum(k, 1) - 1))
        risk = np.minimum(100.0, (b + a) * d)
        return {"b_fast": self.fast.copy(), "b_slow": self.slow.copy(), "b": b, "a": a, "d": d, "k": k,
                "qmax": qmax, "risk": risk}
