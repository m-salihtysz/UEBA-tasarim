"""Replay: scores the timeline hour by hour with the frozen ScoringCore (the code shared with the live scorer) and feeds
the policy engines. Two clocks: event time (simulated) and system time (wall clock, used for latency only)."""
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta

import numpy as np

from ueba.policy.engine import PolicyEngine, Signal
from ueba.risk.scoring import RULE_IDS, ScoringCore

HOUR = timedelta(hours=1)


class ReplayEngine:
    def __init__(self, cfg: dict, artifact: dict, Xf: np.ndarray, Xb: np.ndarray, gids: dict, d0, users: list[str],
                 eps: np.ndarray, engines: dict[str, PolicyEngine], start_day: int, end_day: int):
        self.cfg, self.Xb, self.d0, self.users = cfg, Xb, d0, users
        self.engines, self.start_day, self.end_day = engines, start_day, end_day
        self.core = ScoringCore(cfg, artifact, Xf, gids, d0, eps)
        self.med = cfg["policy"]["threshold_medium"]
        cat = cfg["rules"]["catalog"]
        self.hc_rules = {r for r in RULE_IDS if cat[r]["confidence"] >= 1.0}
        self.hist = defaultdict(deque)                      # user -> (t, rule, points)
        self.latency_ms: list[float] = []
        self.event_clock: datetime | None = None
        self.system_clock_start = time.time()

    def _signals(self, t: datetime, out: dict) -> list[Signal]:
        t_idx = int((t - datetime.combine(self.d0, datetime.min.time())) / HOUR)
        trig, pts = out["trig"], out["pts_r"]
        for u, r in zip(*np.nonzero(trig)):
            self.hist[u].append((t_idx, RULE_IDS[r], float(pts[u, r])))
        sigs = []
        for u in np.nonzero(out["risk"] >= self.med)[0]:
            h = self.hist[u]
            while h and h[0][0] <= t_idx - 72:
                h.popleft()
            rules = {r for _, r, _ in h}
            sigs.append(Signal(
                user=self.users[u], risk=float(out["risk"][u]), qmax=float(out["qmax"][u]), k=int(out["k"][u]),
                high_conf_24h=any(r in self.hc_rules and ti > t_idx - 24 for ti, r, _ in h),
                rules_72h=rules, new_rules={r for ti, r, _ in h if ti == t_idx},
                evidence=[{"t": ti, "rule": r, "points": round(p, 2)} for ti, r, p in list(h)[-8:]]))
        return sigs

    def run(self, log=None) -> dict:
        d_end = self.end_day
        for d in range(0, d_end + 1):
            self.core.start_day(d)
            for s in range(24):
                out = self.core.step_hour(d, s, self.Xb[:, d, s])
                if d < self.start_day:
                    # silent warm-up: same scoring state, no policy decisions
                    for u, r in zip(*np.nonzero(out["trig"])):
                        self.hist[u].append((d * 24 + s, RULE_IDS[r], float(out["pts_r"][u, r])))
                    continue
                t = datetime.combine(self.d0, datetime.min.time()) + timedelta(hours=d * 24 + s)
                self.event_clock = t
                t0 = time.perf_counter()
                sigs = self._signals(t, out)
                for e in self.engines.values():
                    e.on_hour(t, sigs)
                    e.repo.commit()
                self.latency_ms.append((time.perf_counter() - t0) * 1000)
            self.core.end_day(d)
            if log and d % 30 == 0:
                log(f"replay day {d}/{d_end}")
        lat = np.array(self.latency_ms) if self.latency_ms else np.zeros(1)
        return {"hours": len(self.latency_ms), "median_ms_per_hour": float(np.median(lat)),
                "p95_ms_per_hour": float(np.percentile(lat, 95)),
                "system_seconds": time.time() - self.system_clock_start, "last_event_time": str(self.event_clock)}
