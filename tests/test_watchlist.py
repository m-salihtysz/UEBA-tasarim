import numpy as np

from ueba.watch.leave_risk import load_params, scan
from ueba.watch.surge import SurgeState

P = load_params()
D = 130


def run_state(career, usb):
    s = SurgeState(P, 1, D)
    return [s.step(d, np.array([career[d]]), np.array([usb[d]])) for d in range(D)]


def hourly(daily):
    a = np.zeros((1, D, 24))
    a[0, :, 10] = daily
    return a


def test_surge_needs_own_history_and_stays_for_the_lookback():
    career = np.ones(D)
    career[80] = 40
    recent = [bool(r[0]) for _, r in run_state(career, np.zeros(D))]
    assert not any(recent[:80]) and all(recent[80:80 + P["surge_lookback_days"]]) and not recent[-1]


def test_entry_needs_surge_and_usb_run_and_quiet_period():
    career, usb = np.ones(D), np.zeros(D)
    career[80] = 40
    usb[[83, 84, 85, 86, 90, 92]] = 1                    # one run of four days, then single days
    hit, entries = scan(P, hourly(career), hourly(usb))
    assert np.nonzero(hit[0])[0].tolist() == [85, 86]
    assert [(e["d"], e["surge_day"], e["usb_days"]) for e in entries] == [(85, 82, 3)]
    assert not scan(P, hourly(np.ones(D)), hourly(usb))[0].any()


def test_no_lookahead():
    rng = np.random.default_rng(0)
    career, usb = rng.poisson(2, D).astype(float), rng.integers(0, 2, D).astype(float)
    later_c, later_u = career.copy(), usb.copy()
    later_c[90:], later_u[90:] = 99, 1
    a, b = scan(P, hourly(career), hourly(usb))[0], scan(P, hourly(later_c), hourly(later_u))[0]
    assert (a[0, :90] == b[0, :90]).all()
