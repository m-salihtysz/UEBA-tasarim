"""Offline driver: day-by-day loop over a complete feature tensor (poisoning mask wired in)."""
import numpy as np

from ueba.risk.record import Recorder
from ueba.risk.scoring import ScoringCore


def run_offline(cfg: dict, artifact: dict, Xf: np.ndarray, Xb: np.ndarray, gid_by_month: dict, d0, eps: np.ndarray,
                days: range | None = None, log=None, keep_trig: bool = False) -> dict:
    """Xf: (U, D, 24, F); Xb: (U, D, 24, len(RULE_B)). Returns per-hour arrays (U, D, 24) and evidence rows."""
    U, D = Xf.shape[:2]
    core = ScoringCore(cfg, artifact, Xf, gid_by_month, d0, eps)
    rec = Recorder(U, D, keep_trig)
    for d in (days if days is not None else range(D)):
        core.start_day(d)
        for s in range(24):
            rec.add(d, s, core.step_hour(d, s, Xb[:, d, s]))
        core.end_day(d)
        if log and d % 30 == 0:
            log(f"day {d}/{D}")
    return rec.result(core)
