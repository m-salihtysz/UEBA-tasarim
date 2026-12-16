import numpy as np

from ueba.baseline.peers import assign_groups, _month_shift
from ueba.baseline.robust import day_baselines, peer_z, window_stats

EPS = np.array([1.0], dtype=np.float32)


def test_window_stats_matches_nanmedian():
    rng = np.random.default_rng(0)
    win = rng.poisson(1.5, size=(5, 40, 24, 1)).astype(np.float32)
    win[rng.random(win.shape) < 0.1] = np.nan
    win[0, :, 3] = 0                                   # majority-zero fast path
    med, mad, _ = window_stats(win, 30)
    ref_med = np.nanmedian(win, axis=1)
    ref_mad = np.nanmedian(np.abs(win - ref_med[:, None]), axis=1)
    ok = ~np.isnan(med)
    assert ok.any()
    np.testing.assert_allclose(med[ok], ref_med[ok], atol=1e-5)
    np.testing.assert_allclose(mad[ok], ref_mad[ok], atol=1e-5)


def test_cold_start_is_nan_and_epsilon_floor_applied():
    X = np.zeros((1, 40, 24, 1), dtype=np.float32)
    X[0, 35, 5, 0] = 4
    zs, zl, nov = day_baselines(X, 35, None, EPS, 30, 90, 30)
    assert np.isnan(zl[0, 5, 0]) is np.False_ and zl[0, 5, 0] == 4.0       # (4 - 0) / max(1.4826*0, eps=1)
    assert nov[0, 5, 0] == 1.0                                              # never seen in the window
    zs, zl, nov = day_baselines(X, 10, None, EPS, 30, 90, 30)
    assert np.isnan(zs).all() and np.isnan(zl).all() and np.isnan(nov).all()  # < 30 prior days


def test_past_baselines_do_not_change_when_future_changes():
    rng = np.random.default_rng(1)
    X = rng.poisson(1.0, size=(4, 80, 24, 2)).astype(np.float32)
    eps = np.array([1, 1], dtype=np.float32)
    ref = [day_baselines(X, d, None, eps, 30, 90, 30) for d in range(30, 60)]
    X2 = X.copy()
    X2[:, 60:] = rng.poisson(9.0, size=X2[:, 60:].shape)                    # rewrite the future
    for d, r in zip(range(30, 60), ref):
        new = day_baselines(X2, d, None, eps, 30, 90, 30)
        for a, b in zip(r, new):
            np.testing.assert_array_equal(a, b)


def test_poisoned_user_days_are_masked_out_of_the_window():
    X = np.zeros((1, 100, 24, 1), dtype=np.float32)
    X[0, 20:75, :, 0] = 10                                                  # a long burst dominates the window
    X[0, 90, :, 0] = 10
    z_plain = day_baselines(X, 90, None, EPS, 30, 90, 30)[1]
    excl = np.zeros((1, 100), dtype=bool)
    excl[0, 20:75] = True
    z_masked = day_baselines(X, 90, excl, EPS, 30, 90, 30)[1]
    assert z_plain[0, 0, 0] == 0.0 and z_masked[0, 0, 0] == 10.0


def test_peer_z_uses_same_hour_cross_section():
    xd = np.zeros((6, 24, 1), dtype=np.float32)
    xd[5, 7, 0] = 5
    z = peer_z(xd, np.zeros(6, dtype=np.int64), EPS, 3)
    assert z[5, 7, 0] == 5.0 and z[0, 7, 0] == 0.0
    assert np.isnan(peer_z(xd, -np.ones(6, dtype=np.int64), EPS, 3)).all()


def test_peer_chain_falls_through_small_groups():
    def row(u, dept, role, fu="F", team="T"):
        return {"user_pseudonym": u, "department": dept, "role": role, "functional_unit": fu, "team": team}
    rows = [row(f"a{i}", "D1", "R1") for i in range(10)]                    # 10 in dept+role -> level 0
    rows += [row(f"b{i}", "D2", "R2", fu="F2") for i in range(4)]           # too small everywhere but fu+role
    rows += [row(f"c{i}", "D3", f"R{i}", fu="F2") for i in range(12)]       # unique roles
    chain = [["department", "role"], ["functional_unit", "role"], ["team"], []]
    g = assign_groups(rows, chain, 10)
    assert g["a0"][0] == 0
    assert g["b0"][0] == 2 and g["c3"][0] == 2                              # falls to team (26 in T)
    chain2 = [["department", "role"], ["functional_unit", "role"], []]
    assert assign_groups(rows, chain2, 10)["b0"] == (2, ())                 # whole company


def test_ldap_lag_is_previous_month():
    assert _month_shift("2010-03", 1) == "2010-02" and _month_shift("2010-01", 1) == "2009-12"


def test_per_feature_epsilon_for_sparse_counters():
    from ueba.common.config import load_config
    from ueba.risk.run import eps_vector
    from ueba.features.spec import FEATURES
    eps = dict(zip(FEATURES, eps_vector(load_config())))
    assert eps["file_usb"] == 5.0 and eps["file"] == 5.0 and eps["email_ext_mb"] == 0.1 and eps["http"] == 1.0
    # sparse counter with MAD = 0: z = x / eps, so z >= 3 needs x >= 3 * eps
    X = np.zeros((1, 40, 24, 1), dtype=np.float32)
    X[0, 35, 5, 0] = 14
    z = day_baselines(X, 35, None, np.array([5.0], dtype=np.float32), 30, 90, 30)[1]
    assert z[0, 5, 0] == 14 / 5
