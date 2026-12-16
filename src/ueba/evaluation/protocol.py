"""Actor-level evaluation protocol (docs/TASARIM.md section 7). Only ueba.evaluation may touch the answer key."""
from dataclasses import dataclass, field

import numpy as np

from ueba.common.periods import load_periods
from ueba.common.pseudo import Pseudonymizer, load_key
from ueba.evaluation.faz0 import load_insiders
from ueba.evaluation.periods import assign_insider


@dataclass
class Insider:
    user: str
    ui: int
    scenario: int
    home: str | None
    start: int                      # day index of attack_start
    end: int                        # day index of attack_end
    mal_days: np.ndarray            # day indices with >= 1 malicious event


@dataclass
class Labels:
    insiders: list[Insider]
    periods: dict[str, tuple[int, int]]          # inclusive day-index ranges
    D: int
    U: int

    def home(self, period: str) -> list[Insider]:
        return [i for i in self.insiders if i.home == period]

    def excluded(self, period: str) -> np.ndarray:
        """(U, D) bool: attack-window days of insiders whose home period is a different one. These user-days are
        neither positives nor negatives of `period` (reported separately as carry-over)."""
        a, b = self.periods[period]
        ex = np.zeros((self.U, self.D), dtype=bool)
        for i in self.insiders:
            if i.home != period:
                lo, hi = max(i.start, a), min(i.end, b)
                if lo <= hi:
                    ex[i.ui, lo:hi + 1] = True
        return ex


def build_labels(cfg: dict, users: list[str], d0, D: int) -> Labels:
    per = load_periods(cfg)
    day = lambda d: (d - d0).days
    pidx = {k: (day(a), day(b)) for k, (a, b) in per.items()}
    uidx = {u: i for i, u in enumerate(users)}
    ps = Pseudonymizer(load_key(cfg))                     # answer-key ids are raw; events carry pseudonyms
    out = []
    for r in load_insiders(cfg):
        a = assign_insider(r["attack_start"].date(), r["attack_days"], per)
        out.append(Insider(r["user"], uidx[ps.pseudo(r["user"])], r["scenario"], a["home"], day(r["attack_start"].date()),
                           day(r["attack_end"].date()), np.array([day(x) for x in r["attack_days"]])))
    return Labels(out, pidx, D, len(users))


def daily(hourly: np.ndarray) -> np.ndarray:
    """(U, D, 24) -> (U, D) daily maximum; all-NaN days stay NaN."""
    with np.errstate(all="ignore"):
        return np.nanmax(np.where(np.isnan(hourly), -np.inf, hourly), axis=2)


def select_cases(score: np.ndarray, tie: np.ndarray, present: np.ndarray, excl: np.ndarray, days: range,
                 theta: float, budget: int) -> np.ndarray:
    """Each day: among users with daily score >= theta, the `budget` highest (ties: higher `tie`, then user index)."""
    cases = np.zeros(score.shape, dtype=bool)
    for d in days:
        cand = np.nonzero(present[:, d] & ~excl[:, d] & (score[:, d] >= theta))[0]
        if len(cand):
            order = np.lexsort((cand, -tie[cand, d], -score[cand, d]))
            cases[cand[order[:budget]], d] = True
    return cases


@dataclass
class Result:
    recall: float
    caught: np.ndarray                 # (N,) bool per home insider
    delays: list[int]
    case_precision: float
    actor_precision: float
    f1: float
    fp_per_day: float
    n_cases: int
    insiders: list[Insider] = field(default_factory=list)


def evaluate_cases(cases: np.ndarray, labels: Labels, period: str) -> Result:
    a, b = labels.periods[period]
    ins = labels.home(period)
    caught, delays, tp = [], [], 0
    tp_users = set()
    for i in ins:
        lo, hi = max(i.start, a), min(i.end, b)
        hit = np.nonzero(cases[i.ui, lo:hi + 1])[0] if lo <= hi else np.array([])
        caught.append(len(hit) > 0)
        if len(hit):
            delays.append(int(hit[0] + lo - i.start))
            tp_users.add(i.ui)
        tp += len(hit)
    n_cases = int(cases[:, a:b + 1].sum())
    flagged = int(cases[:, a:b + 1].any(1).sum())
    recall = float(np.mean(caught)) if ins else float("nan")
    actor_p = len(tp_users) / flagged if flagged else 0.0
    f1 = 2 * recall * actor_p / (recall + actor_p) if recall + actor_p > 0 else 0.0
    ndays = b - a + 1
    return Result(recall, np.array(caught), delays, tp / n_cases if n_cases else 0.0, actor_p, f1,
                  (n_cases - tp) / ndays, n_cases, ins)


def tune_theta(score, tie, present, labels: Labels, period: str, budget: int, quantiles) -> tuple[float, list[dict]]:
    """Alarm threshold = the only label-fitted quantity: the validation threshold with the best actor F1 at the
    daily budget (ties -> higher threshold; if F1 is 0 everywhere -> the most permissive threshold)."""
    a, b = labels.periods[period]
    excl = labels.excluded(period)
    ok = present[:, a:b + 1] & ~excl[:, a:b + 1]
    vals = score[:, a:b + 1][ok]
    thetas = [-np.inf] + sorted(set(np.quantile(vals, quantiles).tolist()))
    table = []
    for th in thetas:
        r = evaluate_cases(select_cases(score, tie, present, excl, range(a, b + 1), th, budget), labels, period)
        table.append({"theta": float(th), "recall": r.recall, "actor_precision": r.actor_precision, "f1": r.f1,
                      "fp_per_day": r.fp_per_day, "cases": r.n_cases})
    best = max(r["f1"] for r in table)
    if best <= 0:
        return -np.inf, table
    return max(r["theta"] for r in table if r["f1"] == best), table


def bootstrap_recall(caught: np.ndarray, n: int, seed: int) -> tuple[float, float, float]:
    """Actor bootstrap. caught: (S, N) bool (S seeds/variants share the resampled actors); returns the mean over
    S of recall with a 95% percentile interval."""
    caught = np.atleast_2d(caught)
    rng = np.random.default_rng(seed)
    N = caught.shape[1]
    idx = rng.integers(0, N, size=(n, N))
    boots = caught[:, idx].mean(2).mean(0)
    return float(caught.mean()), float(np.percentile(boots, 2.5)), float(np.percentile(boots, 97.5))


def pr_auc(score: np.ndarray, present: np.ndarray, labels: Labels, period: str) -> float:
    """Average precision over user-days (positive: day with >= 1 malicious event of a home-period insider)."""
    from sklearn.metrics import average_precision_score
    a, b = labels.periods[period]
    ok = present.copy()
    ok[:, :a] = False
    ok[:, b + 1:] = False
    ok &= ~labels.excluded(period)
    y = np.zeros(score.shape, dtype=bool)
    for i in labels.home(period):
        d = i.mal_days[(i.mal_days >= a) & (i.mal_days <= b)]
        y[i.ui, d] = True
    s = np.nan_to_num(score, nan=-1e9, neginf=-1e9)
    return float(average_precision_score(y[ok], s[ok])) if y[ok].any() else float("nan")
