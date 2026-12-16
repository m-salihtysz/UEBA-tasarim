from datetime import date, timedelta

import pytest

from ueba.common.config import load_config
from ueba.evaluation.periods import assign_insider, load_periods, validate_periods

P = load_periods(load_config())


def test_configured_periods_do_not_overlap_and_cover_approved_dates():
    assert P["train"] == (date(2010, 1, 2), date(2010, 10, 31))
    assert P["validation"][0] == date(2010, 11, 1) and P["test"][1] == date(2011, 5, 17)


def test_overlap_rejected():
    with pytest.raises(ValueError):
        validate_periods({"train": (date(2010, 1, 1), date(2010, 6, 1)),
                          "validation": (date(2010, 6, 1), date(2010, 8, 1)),
                          "test": (date(2010, 8, 2), date(2010, 9, 1))})


def test_validation_insider_spilling_into_test_is_carryover():
    start = date(2010, 12, 27)
    days = [start + timedelta(days=i) for i in range(0, 20)]  # Dec 27 .. Jan 15
    r = assign_insider(start, days, P)
    assert r["home"] == "validation"
    assert max(r["main_days"]) == date(2010, 12, 31)
    assert min(r["carryover_days"]["test"]) == date(2011, 1, 1)
    assert len(r["main_days"]) + len(r["carryover_days"]["test"]) == 20
