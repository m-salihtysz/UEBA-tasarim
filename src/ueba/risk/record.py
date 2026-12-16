"""Collects per-hour scoring output; shared by the offline driver and the live scorer."""
import numpy as np

from ueba.risk.scoring import RULE_IDS

KEYS = ("q", "risk", "b", "a", "d", "k", "qmax", "score", "b_fast", "b_slow", "zmax")
# evidence columns: user, hour index, rule, n, points (damped), points (undamped), chronic days, MAD==0, peer fallback
EV_COLS = ("user", "t", "rule", "n", "points", "points_undamped", "chronic_days", "mad_zero", "peer_fallback")


class Recorder:
    def __init__(self, U: int, D: int, keep_trig: bool = False):
        self.res = {k: np.full((U, D, 24), np.nan, dtype=np.float32) for k in KEYS}
        self.ev = []
        self.trig = np.zeros((U, D, 24, len(RULE_IDS)), dtype=bool) if keep_trig else None

    def add(self, d: int, s: int, out: dict) -> None:
        for k in KEYS:
            self.res[k][:, d, s] = out[k]
        if self.trig is not None:
            self.trig[:, d, s] = out["trig"]
        uu, rr = np.nonzero(out["trig"])
        if len(uu):
            self.ev.append(np.stack([uu, np.full(len(uu), d * 24 + s), np.array(RULE_IDS)[rr], out["n"][uu, rr],
                                     out["pts_r"][uu, rr], out["pts_raw"][uu, rr], out["days"][uu, rr],
                                     out["mad0"][uu, rr], out["peer_fb"][uu, rr]], axis=1))

    def result(self, core) -> dict:
        res = dict(self.res)
        res["evidence"] = np.concatenate(self.ev) if self.ev else np.zeros((0, len(EV_COLS)))
        res["exclude"] = core.exclude
        if self.trig is not None:
            res["trig"] = self.trig
        return res
