"""Hour-by-hour scoring core shared by the offline driver and the live scorer:
baseline z (user + peer) -> rule evidence -> Isolation Forest q -> cumulative risk -> poisoning mask."""
import numpy as np

from ueba.anomaly.iforest import anomaly_score, build_inputs, to_q
from ueba.baseline.robust import apply_stats, day_window_stats, peer_z, slice_stats
from ueba.features.spec import FEATURES
from ueba.risk.engine import CHANNELS, RiskEngine
from ueba.rules.catalog import rule_triggers

RULE_B = ["logon_off", "concurrent", "foreign_pc", "usb_off", "file_usb", "email_ext_mb", "new_ext_rcpt",
          "new_signal_domains", "file"]
RULE_IDS = [1, 2, 3, 4, 5, 6, 7, 9]
RULE_CHANNEL = {1: "logon", 2: "logon", 3: "logon", 4: "device", 5: "file", 6: "http", 7: "email", 9: "email"}
FI = {f: i for i, f in enumerate(FEATURES)}
RULE_FEATURE = {5: "file_usb", 7: "email_ext_mb", 9: "new_ext_rcpt"}     # volume rules (z-gated)


def chronic_factor(days_triggered: np.ndarray, c: float | None) -> np.ndarray:
    """Chronic-rule damping 1 / (1 + days / c); c=None disables it."""
    return np.ones_like(days_triggered, dtype=float) if not c else 1.0 / (1.0 + days_triggered / c)


def evidence_points(trig: np.ndarray, n: np.ndarray, days: np.ndarray, base: np.ndarray, c: float | None):
    """Evidence = base points x confidence x (1/n) x chronic damping, where n = triggers in the last 24 hours."""
    return np.where(trig, base / np.maximum(n, 1) * chronic_factor(days, c), 0.0)
BI = {f: i for i, f in enumerate(RULE_B)}


class ScoringCore:
    def __init__(self, cfg: dict, artifact: dict, X: np.ndarray, gid_by_month: dict, d0, eps: np.ndarray):
        """X: (U, D, 24, F) feature tensor, filled by the driver (batch: all at once, live: hour by hour)."""
        self.cfg, self.X, self.d0, self.eps = cfg, X, d0, eps
        self.model, self.grid = artifact["model"], artifact["grid"]
        self.U, self.D = X.shape[0], X.shape[1]
        self.gid_by_month = gid_by_month
        self.engine = RiskEngine(cfg, self.U)
        self.trig_buf = np.zeros((24, self.U, len(RULE_IDS)), dtype=bool)
        self.ptr = 0
        self.file_cum = np.zeros(self.U)
        self.exclude = np.zeros((self.U, self.D), dtype=bool)              # poisoned user-days
        self.day_max = np.zeros(self.U)
        cat = cfg["rules"]["catalog"]
        self.base = np.array([cat[r]["points"] * cat[r]["confidence"] for r in RULE_IDS])
        self.chan_of_rule = np.array([[RULE_CHANNEL[r] == c for c in CHANNELS] for r in RULE_IDS])
        self.stats = None
        self.gid = None
        r = cfg["risk"]
        self.c = r["chronic_c"] if r.get("chronic_damping") else None
        self.win = int(r["chronic_window_days"])
        self.rule_day = np.zeros((self.U, len(RULE_IDS), self.D), dtype=bool)   # rule triggered on day d
        self.days_trig = np.zeros((self.U, len(RULE_IDS)))

    def start_day(self, d: int) -> None:
        b = self.cfg["baseline"]
        self.stats = day_window_stats(self.X, d, self.exclude, b["short_days"], b["long_days"], b["min_obs_days"])
        day = self.d0 + __import__("datetime").timedelta(days=d)
        self.gid = self.gid_by_month[day.strftime("%Y-%m")]
        self.day_max[:] = 0.0
        self.days_trig = self.rule_day[:, :, max(0, d - self.win):d].sum(2).astype(float)   # previous days only

    def end_day(self, d: int) -> None:
        """Poisoning protection: user-days whose risk reached the threshold leave later baseline windows."""
        self.exclude[:, d] = self.day_max >= self.cfg["baseline"]["poison_risk_threshold"]

    def step_hour(self, d: int, s: int, xb: np.ndarray) -> dict:
        """xb: (U, len(RULE_B)) hourly buckets. Feature values come from self.X[:, d, s]."""
        b = self.cfg["baseline"]
        xf = self.X[:, d, s]
        present = ~np.isnan(xf[:, 0])
        zs, zl, nov = apply_stats(xf, slice_stats(self.stats, s), self.eps)
        zp = peer_z(xf[:, None, :], self.gid, self.eps, b["min_peer_members"])[:, 0, :]
        eff = np.where(np.isnan(zl), zp, zl)
        x = {f"b_{c}": xb[:, BI[c]] for c in RULE_B}
        x["file_prior"] = self.file_cum
        for c in ("file_usb", "email_ext_mb", "new_ext_rcpt"):
            x[f"f_{c}"] = xf[:, FI[c]]
            x[f"z_{c}"] = eff[:, FI[c]]
        trig = rule_triggers(x, self.cfg)
        t = np.stack([trig.get(r, np.zeros(self.U, dtype=bool)) & present for r in RULE_IDS], axis=1)
        self.trig_buf[self.ptr] = t
        self.ptr = (self.ptr + 1) % 24
        n = self.trig_buf.sum(0)                                            # triggers in (h-24h, h], incl. this one
        pts_raw = evidence_points(t, n, self.days_trig, self.base[None, :], None)
        pts_r = evidence_points(t, n, self.days_trig, self.base[None, :], self.c)
        self.rule_day[:, :, d] |= t
        pts = pts_r.sum(1)
        stats_l = self.stats["long"]
        mad0 = np.zeros((self.U, len(RULE_IDS)), dtype=bool)
        peer_fb = np.zeros((self.U, len(RULE_IDS)), dtype=bool)
        for j, rid in enumerate(RULE_IDS):
            if rid in RULE_FEATURE:
                k = FI[RULE_FEATURE[rid]]
                if stats_l is not None:
                    mad0[:, j] = np.nan_to_num(stats_l[1][:, s, k], nan=-1.0) == 0
                peer_fb[:, j] = np.isnan(zl[:, k])
        chan = (t[:, :, None] & self.chan_of_rule[None]).any(1)
        self.file_cum = self.file_cum + np.nan_to_num(xb[:, BI["file"]])
        q = np.zeros(self.U)
        score = np.full(self.U, np.nan)
        if present.any():
            inp = build_inputs(zs[present], zl[present], zp[present], nov[present], self.cfg["anomaly"]["z_clip"])
            score[present] = anomaly_score(self.model, inp)
            q[present] = to_q(self.grid, score[present])
        zeff = np.where(present[:, None], np.clip(np.nan_to_num(eff, nan=0.0), -20, 20), np.nan)
        zmax = zeff.max(1)                                                   # diagnostic (ablation 1), not used by the system
        out = self.engine.step(pts, chan, q)
        self.day_max = np.maximum(self.day_max, out["risk"])
        out.update({"q": q, "score": score, "zmax": zmax, "pts": pts, "trig": t, "n": n, "pts_r": pts_r, "pts_raw": pts_raw,
                    "days": self.days_trig.copy(), "mad0": mad0, "peer_fb": peer_fb, "present": present})
        return out
