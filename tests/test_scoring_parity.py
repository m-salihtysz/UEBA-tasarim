"""Offline (batch features + day loop) and live (incremental features + hourly steps) share ScoringCore: results must match."""
import copy

import numpy as np
import pytest

from fixtures import CATEGORIES, make_events, to_duckdb
from ueba.anomaly import iforest
from ueba.baseline.robust import day_baselines
from ueba.common.config import load_config
from ueba.explain.shap_explain import alert_card, top_features
from ueba.features.batch import build_hourly
from ueba.features.spec import FEATURES
from ueba.features.tensors import load_tensor
from ueba.replay.live import LiveScorer
from ueba.risk.offline import run_offline
from ueba.risk.run import eps_vector
from ueba.risk.scoring import RULE_B


@pytest.fixture(scope="module")
def world():
    cfg = copy.deepcopy(load_config())
    cfg["features"]["shared_pc_min_users"] = 4
    cfg["baseline"]["poison_risk_threshold"] = 8          # low, so the poisoning mask is actually exercised
    cfg["risk"].update({"chronic_damping": True, "chronic_c": 2.0})   # parity must cover the chronic damping
    cfg["anomaly"].update({"n_estimators": 40})
    events = make_events()
    con = to_duckdb(events)
    meta = build_hourly(con, cfg, categories=CATEGORIES)
    users, D = meta["users"], meta["ndays"]
    Xf = load_tensor(con, users, meta["d0"], D, "f", FEATURES).reshape(len(users), D, 24, len(FEATURES))
    Xb = load_tensor(con, users, meta["d0"], D, "b", RULE_B).reshape(len(users), D, 24, len(RULE_B))
    eps = eps_vector(cfg)
    gid = np.zeros(len(users), dtype=np.int64)
    gids = {m: gid for m in ("2010-03", "2010-04", "2010-05")}
    rows = []
    for d in range(30, 45):                               # "training" days
        zs, zl, nov = day_baselines(Xf, d, None, eps, 30, 90, 30)
        from ueba.baseline.robust import peer_z
        zp = np.stack([peer_z(Xf[:, d, s][:, None, :], gid, eps, 3)[:, 0] for s in range(24)], axis=1)
        for a in (zs, zl, nov, zp):
            pass
        n = zs.shape[0] * 24
        rows.append(iforest.build_inputs(zs.reshape(n, -1), zl.reshape(n, -1), zp.reshape(n, -1), nov.reshape(n, -1),
                                         cfg["anomaly"]["z_clip"]))
    Xtr = np.concatenate(rows)
    model = iforest.train(cfg, Xtr, seed=3)
    grid = iforest.ecdf_grid(iforest.anomaly_score(model, Xtr), 1001)
    art = {"model": model, "grid": grid, "meta": {}}
    model.n_jobs = 1
    return dict(cfg=cfg, events=events, meta=meta, Xf=Xf, Xb=Xb, eps=eps, gids=gids, art=art, users=users, D=D, Xtr=Xtr)


def test_offline_and_live_scores_are_identical(world):
    w = world
    off = run_offline(w["cfg"], w["art"], w["Xf"].copy(), w["Xb"], w["gids"], w["meta"]["d0"], w["eps"])
    live = LiveScorer(w["cfg"], w["art"], w["users"], w["meta"]["d0"], w["D"], w["gids"], w["eps"], CATEGORIES).run(w["events"])
    pres = ~np.isnan(w["Xf"][..., 0])                      # the batch grid ends at the last event hour
    for k in ("q", "risk", "b", "a", "d", "k", "qmax"):
        a, b = off[k][pres], live[k][pres]
        assert np.abs(a - b).max() < 1e-3, k
    last3 = slice(w["D"] - 3, w["D"])
    assert np.nanmax(off["risk"][:, last3]) > 0
    # evidence rows (user, hour, rule, n, points) match
    tmax = np.argwhere(pres.reshape(len(w["users"]), -1).any(0)).max()
    key = lambda e: e[np.lexsort((e[:, 2], e[:, 1], e[:, 0]))]
    eo, el = key(off["evidence"]), key(live["evidence"][live["evidence"][:, 1] <= tmax])
    assert eo.shape == el.shape and eo.shape[0] > 50
    np.testing.assert_allclose(eo, el, atol=1e-6)
    assert (eo[:, 6] > 0).any() and (eo[:, 4] < eo[:, 5] - 1e-9).any()         # damping was active
    # the poisoning mask was exercised and is identical in both paths
    assert off["exclude"].sum() > 0
    np.testing.assert_array_equal(off["exclude"][:, :-1], live["exclude"][:, :-1])


def test_poisoning_mask_changes_later_baselines_only(world):
    w = world
    run = lambda cfg: run_offline(cfg, w["art"], w["Xf"].copy(), w["Xb"], w["gids"], w["meta"]["d0"], w["eps"])
    masked = run(w["cfg"])
    nocfg = copy.deepcopy(w["cfg"])
    nocfg["baseline"]["poison_risk_threshold"] = 1e9
    plain = run(nocfg)
    assert masked["exclude"].sum() > 0 and plain["exclude"].sum() == 0
    first = int(np.argwhere(masked["exclude"])[:, 1].min())
    # no difference up to and including the first poisoned day; windows change only afterwards
    np.testing.assert_array_equal(np.nan_to_num(masked["q"][:, :first + 1]), np.nan_to_num(plain["q"][:, :first + 1]))
    assert not np.array_equal(np.nan_to_num(masked["q"][:, first + 1:]), np.nan_to_num(plain["q"][:, first + 1:]))


def test_same_seed_same_scores(world):
    w = world
    m1 = iforest.train(w["cfg"], w["Xtr"], seed=11)
    m2 = iforest.train(w["cfg"], w["Xtr"], seed=11)
    m3 = iforest.train(w["cfg"], w["Xtr"], seed=12)
    s1, s2, s3 = (iforest.anomaly_score(m, w["Xtr"][:500]) for m in (m1, m2, m3))
    np.testing.assert_array_equal(s1, s2)
    assert not np.array_equal(s1, s3)


def test_shap_points_at_the_injected_feature(w=None):
    cfg = copy.deepcopy(load_config())
    rng = np.random.default_rng(0)
    X = rng.normal(0, 1, size=(3000, len(FEATURES) * 4)).astype(np.float32)
    model = iforest.train(cfg, X, seed=1)
    x = np.zeros(len(FEATURES) * 4, dtype=np.float32)
    j = FEATURES.index("usb_off")
    x[j * 4:(j + 1) * 4] = [15, 15, 15, 1]                 # extreme on one feature only
    top = top_features(model, x, k=3)
    assert top[0]["feature"] == "usb_off" and top[0]["shap"] > 0


def test_alert_card_numbers_come_from_the_baseline(world):
    w = world
    d, s = w["D"] - 2, 10
    u = int(np.nanargmax(w["Xf"][:, d, s, FEATURES.index("http")]))
    card = alert_card(w["cfg"], w["art"], w["Xf"], w["eps"], np.zeros(len(w["users"]), dtype=np.int64), d, s, u,
                      evidence=[{"rule": 1, "points": 2.5}])
    assert len(card["top_features"]) == 3
    t = card["top_features"][0]
    assert {"feature", "shap", "actual", "personal_median", "peer_median", "times_personal"} <= set(t)
    j = FEATURES.index(t["feature"])
    assert t["actual"] == float(w["Xf"][u, d, s, j])


def test_chronic_damping_formula():
    from ueba.risk.scoring import chronic_factor, evidence_points
    d = np.array([0.0, 5.0, 10.0, 25.0])
    np.testing.assert_allclose(chronic_factor(d, 5.0), [1.0, 0.5, 1 / 3, 1 / 6])
    np.testing.assert_allclose(chronic_factor(d, None), 1.0)
    trig, n, base = np.array([True, True, False]), np.array([2, 1, 1]), np.array([35.0, 35.0, 35.0])
    np.testing.assert_allclose(evidence_points(trig, n, np.array([0.0, 5.0, 5.0]), base, 5.0), [17.5, 17.5, 0.0])


def test_damping_only_shrinks_points_and_lowers_chronic_risk(world):
    w = world
    run = lambda cfg: run_offline(cfg, w["art"], w["Xf"].copy(), w["Xb"], w["gids"], w["meta"]["d0"], w["eps"])
    on, off = copy.deepcopy(w["cfg"]), copy.deepcopy(w["cfg"])
    on["risk"].update({"chronic_damping": True, "chronic_c": 1.0})
    off["risk"]["chronic_damping"] = False
    for c in (on, off):
        c["baseline"]["poison_risk_threshold"] = 1e18
    a, b = run(on), run(off)
    assert (a["evidence"][:, 4] <= a["evidence"][:, 5] + 1e-9).all() and (a["evidence"][:, 4] < a["evidence"][:, 5]).any()
    np.testing.assert_allclose(b["evidence"][:, 4], b["evidence"][:, 5])
    assert np.nanmax(a["risk"]) <= np.nanmax(b["risk"])


def test_replay_from_stored_triggers_equals_the_scoring_core(world):
    from ueba.risk.calibrate import replay_risk
    w = world
    cfg = copy.deepcopy(w["cfg"])
    cfg["baseline"]["poison_risk_threshold"] = 1e18
    cfg["risk"].update({"chronic_damping": True, "chronic_c": 2.0})
    res = run_offline(cfg, w["art"], w["Xf"].copy(), w["Xb"], w["gids"], w["meta"]["d0"], w["eps"], keep_trig=True)
    risk = replay_risk(cfg, res["trig"], res["q"], 2.0)
    pres = ~np.isnan(w["Xf"][..., 0])
    assert np.abs(risk[pres] - res["risk"][pres]).max() < 1e-3
