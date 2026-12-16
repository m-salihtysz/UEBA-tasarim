import numpy as np
import pytest

from ueba.common.config import load_config
from ueba.risk.engine import RiskEngine

CFG = load_config()


def run(pts_seq, q_seq=None, chan_seq=None, n=1):
    eng = RiskEngine(CFG, n)
    outs = []
    for i, p in enumerate(pts_seq):
        q = np.zeros(n) if q_seq is None else np.array([q_seq[i]] * n, dtype=float)
        ch = np.zeros((n, 5), dtype=bool) if chan_seq is None else np.array([chan_seq[i]] * n)
        outs.append(eng.step(np.array([p] * n, dtype=float), ch, q))
    return outs


def test_fast_counter_half_life_is_exactly_72_hours():
    outs = run([100.0] + [0.0] * 144)
    assert outs[0]["b_fast"][0] == pytest.approx(100.0)
    assert outs[72]["b_fast"][0] == pytest.approx(50.0)
    assert outs[144]["b_fast"][0] == pytest.approx(25.0)


def test_slow_counter_half_life_is_exactly_14_days():
    outs = run([100.0] + [0.0] * (14 * 24))
    assert outs[14 * 24]["b_slow"][0] == pytest.approx(50.0)


def test_b_is_max_of_fast_and_lambda_slow():
    outs = run([100.0] + [0.0] * (72 * 3))
    o = outs[-1]
    assert o["b"][0] == pytest.approx(max(o["b_fast"][0], 0.4 * o["b_slow"][0]))
    assert o["b"][0] == pytest.approx(0.4 * o["b_slow"][0])        # slow counter dominates after 9 days of silence


@pytest.mark.parametrize("q,expected", [(0.90, 0.0), (0.95, 0.0), (0.975, 15.0), (1.0, 30.0)])
def test_anomaly_term(q, expected):
    assert run([0.0], q_seq=[q])[0]["a"][0] == pytest.approx(expected)


def test_qmax_is_the_max_over_the_last_24_hours():
    outs = run([0.0] * 30, q_seq=[1.0] + [0.0] * 29)
    assert outs[23]["qmax"][0] == 1.0 and outs[24]["qmax"][0] == 0.0


@pytest.mark.parametrize("channels,expected_d", [(0, 1.0), (1, 1.0), (2, 1.1), (3, 1.2), (5, 1.4)])
def test_diversity_coefficient(channels, expected_d):
    ch = [[i < channels for i in range(5)]]
    assert run([10.0], chan_seq=ch)[0]["d"][0] == pytest.approx(expected_d)


def test_diversity_cap_and_risk_cap():
    o = run([500.0], chan_seq=[[True] * 5])[0]
    assert o["d"][0] <= 1.4 and o["risk"][0] == 100.0


def test_diversity_window_is_72_hours():
    outs = run([1.0] + [0.0] * 80, chan_seq=[[True, True, False, False, False]] + [[False] * 5] * 80)
    assert outs[71]["k"][0] == 2 and outs[72]["k"][0] == 0


def test_risk_formula():
    o = run([40.0], q_seq=[0.975], chan_seq=[[True, True, False, False, False]])[0]
    assert o["risk"][0] == pytest.approx(min(100, (40.0 + 15.0) * 1.1))
