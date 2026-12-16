"""Live scorer: incremental features -> the same ScoringCore as the offline driver (docs/TASARIM.md 3.2, 3.6)."""
from datetime import datetime, timedelta

import numpy as np

from ueba.features.incremental import FeatureEngine, sort_key
from ueba.features.spec import FEATURES
from ueba.risk.record import Recorder
from ueba.risk.scoring import RULE_B, ScoringCore


class LiveScorer:
    def __init__(self, cfg: dict, artifact: dict, users: list[str], d0, ndays: int, gid_by_month: dict,
                 eps: np.ndarray, categories: dict | None = None):
        self.cfg, self.users, self.d0, self.D = cfg, users, d0, ndays
        self.uidx = {u: i for i, u in enumerate(users)}
        self.fe = FeatureEngine(cfg, d0, categories)
        self.X = np.full((len(users), ndays, 24, len(FEATURES)), np.nan, dtype=np.float32)
        self.core = ScoringCore(cfg, artifact, self.X, gid_by_month, d0, eps)

    def run(self, events: list[dict]) -> dict:
        U, D = len(self.users), self.D
        rec = Recorder(U, D)
        evs, i = sorted(events, key=sort_key), 0
        t0 = datetime.combine(self.d0, datetime.min.time())
        for t in range(D * 24):
            h = t0 + timedelta(hours=t)
            d, s = divmod(t, 24)
            while i < len(evs) and evs[i]["ts"] <= h:
                self.fe.process(evs[i]); i += 1
            xb = np.zeros((U, len(RULE_B)), dtype=np.float32)
            for u, fb in self.fe.first_bucket.items():
                if fb <= h:
                    snap, ui = self.fe.snapshot(u, h), self.uidx[u]
                    self.X[ui, d, s] = [snap[f"f_{c}"] for c in FEATURES]
                    xb[ui] = [snap[f"b_{c}"] for c in RULE_B]
            if s == 0:
                self.core.start_day(d)
            rec.add(d, s, self.core.step_hour(d, s, xb))
            if s == 23:
                self.core.end_day(d)
        return rec.result(self.core)
