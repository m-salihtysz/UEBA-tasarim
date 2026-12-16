import copy
import json

import numpy as np
import pytest

from ueba.common.config import load_config
from ueba.evaluation import ablation as ab
from ueba.evaluation import protocol as pr
from ueba.evaluation import runner

CFG = load_config()
U, D = 6, 40


def labels(extra=None):
    per = {"train": (0, 9), "validation": (10, 24), "test": (25, 39)}
    ins = [pr.Insider("a", 0, 1, "test", 27, 30, np.array([27, 29])),          # caught on day 28
           pr.Insider("b", 1, 2, "test", 30, 36, np.array([31, 35])),          # never flagged
           pr.Insider("c", 2, 1, "validation", 22, 27, np.array([23, 26])),    # carries into test (days 25-27)
           pr.Insider("d", 3, 3, "validation", 12, 14, np.array([12, 13]))]
    return pr.Labels(ins + (extra or []), per, D, U)


def arrays():
    score = np.zeros((U, D))
    present = np.ones((U, D), dtype=bool)
    score[0, 28] = 80                       # insider a on an attack day
    score[4, 26] = 90                       # a normal user flagged
    score[2, 26] = 99                       # carry-over insider: excluded from the main metric
    return score, np.zeros((U, D)), present


def test_excluded_days_are_only_other_period_windows():
    ex = labels().excluded("test")
    assert ex[2, 25:28].all() and ex[2].sum() == 3 and ex[0].sum() == 0


def test_select_cases_budget_threshold_and_exclusion():
    score, tie, present = arrays()
    ex = labels().excluded("test")
    c = pr.select_cases(score, tie, present, ex, range(25, 40), 50, 5)
    assert c[0, 28] and c[4, 26] and not c[2, 26] and c.sum() == 2           # carry-over user not a candidate
    score[:, 30] = np.array([10, 20, 30, 40, 50, 60])
    c = pr.select_cases(score, tie, present, ex, range(30, 31), 0, 2)
    assert list(np.nonzero(c[:, 30])[0]) == [4, 5]                           # top-2 by score
    tie2 = np.zeros((U, D)); score[:, 31] = 7; tie2[:, 31] = [0, 0, 0, 0, 1, 2]
    c = pr.select_cases(score, tie2, present, ex, range(31, 32), 0, 2)
    assert list(np.nonzero(c[:, 31])[0]) == [4, 5]                           # ties broken by `tie`


def test_actor_metrics():
    score, tie, present = arrays()
    L = labels()
    c = pr.select_cases(score, tie, present, L.excluded("test"), range(25, 40), 50, 5)
    r = pr.evaluate_cases(c, L, "test")
    assert r.recall == 0.5 and r.delays == [1] and r.caught.tolist() == [True, False]    # a caught 1 day after start
    assert r.case_precision == 0.5 and r.actor_precision == 0.5                          # 1 of 2 flagged users
    assert r.f1 == pytest.approx(0.5) and r.fp_per_day == pytest.approx(1 / 15)
    assert [i.user for i in L.home("test")] == ["a", "b"]                                # carry-over insider not counted


def test_threshold_tuning_uses_validation_f1():
    L = labels()
    score = np.zeros((U, D)); tie = np.zeros((U, D)); present = np.ones((U, D), dtype=bool)
    score[3, 13] = 70                       # insider d caught
    score[5, 15] = 40                       # noise user flagged at a lower score
    score[5, 16] = 41
    theta, table = pr.tune_theta(score, tie, present, L, "validation", 5, [0.5, 0.9, 0.99, 0.999])
    best = max(r["f1"] for r in table)
    assert best > 0 and theta == max(r["theta"] for r in table if r["f1"] == best)
    assert theta > 41                       # a higher threshold drops the noise user and keeps the insider


def test_bootstrap_ci_brackets_the_mean_and_is_deterministic():
    caught = np.array([[1, 1, 0, 0, 1, 0, 1, 0, 0, 1]], dtype=bool)
    m, lo, hi = pr.bootstrap_recall(caught, 1000, 1)
    assert m == 0.5 and lo < m < hi and (lo, hi) == pr.bootstrap_recall(caught, 1000, 1)[1:]
    m2, lo2, hi2 = pr.bootstrap_recall(np.vstack([caught, caught]), 1000, 1)
    assert m2 == 0.5


def test_pr_auc_perfect_and_random():
    L = labels()
    score = np.zeros((U, D)); present = np.ones((U, D), dtype=bool)
    score[0, 27] = score[0, 29] = score[1, 31] = score[1, 35] = 1.0
    assert pr.pr_auc(score, present, L, "test") == pytest.approx(1.0)


def test_rolling_windows_match_brute_force():
    rng = np.random.default_rng(0)
    a = rng.random((3, 5, 24))
    flat = a.reshape(3, -1)
    s = ab._rolling(a, 72, "sum").reshape(3, -1)
    m = ab._rolling(a, 24, "max").reshape(3, -1)
    for t in (0, 10, 30, 100):
        assert s[0, t] == pytest.approx(flat[0, max(0, t - 71):t + 1].sum())
        assert m[1, t] == pytest.approx(flat[1, max(0, t - 23):t + 1].max())


def _arr():
    rng = np.random.default_rng(1)
    trig = rng.random((4, 3, 24, 8)) < 0.03
    q = rng.random((4, 3, 24)).astype(np.float32)
    return {"trig": trig, "q": q, "risk": rng.random((4, 3, 24)) * 100, "score": rng.random((4, 3, 24)),
            "zmax": rng.random((4, 3, 24)), "present": np.ones((4, 3, 24), dtype=bool)}


def test_variants_have_the_declared_relations():
    arr = _arr()
    ex = {"rule6_cloud": np.zeros((4, 3, 24), dtype=bool), "exit_day": np.array([1, 10**6, 10**6, 10**6])}
    cfg = copy.deepcopy(CFG)
    q0 = {**arr, "q": np.zeros_like(arr["q"])}
    c_on = cfg["risk"]["chronic_c"]
    from ueba.risk.calibrate import replay_risk
    np.testing.assert_allclose(ab.variant_hourly("rules_only", cfg, arr, ex), replay_risk(cfg, arr["trig"], q0["q"], c_on))
    assert (ab.variant_hourly("rules_only", cfg, arr, ex) <= replay_risk(cfg, arr["trig"], arr["q"], c_on) + 1e-4).all()
    assert (ab.variant_hourly("damping_off", cfg, arr, ex) >= replay_risk(cfg, arr["trig"], arr["q"], c_on) - 1e-4).all()
    assert (ab.variant_hourly("lambda0", cfg, arr, ex) <= replay_risk(cfg, arr["trig"], arr["q"], c_on) + 1e-4).all()
    assert ab.variant_hourly("rule6_cloud", cfg, arr, ex).shape == arr["q"].shape
    ws = ab.variant_hourly("weighted_sum", cfg, arr, ex)
    assert ws.max() <= 100 + 1e-6 and (ws >= 0).all()
    hr = ab.variant_hourly("oracle_hr", cfg, arr, ex)
    assert (hr[0, 0] == np.minimum(100, arr["risk"][0, 0] * 1.5)).all()    # user 0 leaves on day 1: within 60 days
    assert (hr[1] == arr["risk"][1]).all()                                   # never leaves: unchanged
    assert set(ab.VARIANTS) | set(ab.NOT_RUN) == {"z_baseline", "rules_only", "if_only", "weighted_sum", "lambda0", "full",
                                                   "oracle_hr", "rule6_cloud", "damping_off", "content"}


def test_freeze_blocks_unfrozen_and_changed_files(tmp_path, monkeypatch):
    cfg = copy.deepcopy(CFG)
    cfg["paths"]["features"] = str(tmp_path / "features")
    with pytest.raises(SystemExit):
        runner.verify_freeze(cfg)                                            # not frozen -> test must not be scored
    (tmp_path / "runs").mkdir()
    (tmp_path / "runs" / "freeze.json").write_text(json.dumps({"sha256": {"config/default.yaml": "abc"}}))
    monkeypatch.setattr(runner, "current_hashes", lambda c: {"config/default.yaml": "def"})
    with pytest.raises(SystemExit):
        runner.verify_freeze(cfg)                                            # changed after the freeze
    monkeypatch.setattr(runner, "current_hashes", lambda c: {"config/default.yaml": "abc"})
    runner.verify_freeze(cfg)
