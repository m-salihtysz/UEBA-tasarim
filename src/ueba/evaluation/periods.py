"""Insider-to-period assignment (docs/TASARIM.md section 7)."""
from datetime import date

from ueba.common.periods import ORDER, effective_train, load_periods, period_of, validate_periods  # noqa: F401


def assign_insider(attack_start: date, attack_days: list[date], periods: dict) -> dict:
    """Home period = period of attack_start. Days in the home period feed the main metric;
    days in other periods are carry-over: excluded from that period's main metric, reported separately."""
    home = period_of(attack_start, periods)
    main, carry = [], {}
    for d in sorted(attack_days):
        p = period_of(d, periods)
        if p == home:
            main.append(d)
        elif p is not None:
            carry.setdefault(p, []).append(d)
    return {"home": home, "main_days": main, "carryover_days": carry}
