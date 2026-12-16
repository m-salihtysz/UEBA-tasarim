"""Time-based split helpers (docs/TASARIM.md section 7). No answer-key access."""
from datetime import date, datetime, timedelta

ORDER = ("train", "validation", "test")


def load_periods(cfg: dict) -> dict[str, tuple[date, date]]:
    raw = cfg["periods"]
    out = {}
    for name in ORDER:
        a, b = raw[name]
        out[name] = (_d(a), _d(b))
    validate_periods(out)
    return out


def _d(x) -> date:
    return x.date() if isinstance(x, datetime) else x


def validate_periods(periods: dict[str, tuple[date, date]]) -> None:
    prev_end = None
    for name in ORDER:
        a, b = periods[name]
        if a > b:
            raise ValueError(f"{name}: start after end")
        if prev_end is not None and a <= prev_end:
            raise ValueError(f"{name} overlaps the previous period")
        prev_end = b


def period_of(d: date, periods: dict[str, tuple[date, date]]) -> str | None:
    for name, (a, b) in periods.items():
        if a <= d <= b:
            return name
    return None


def effective_train(cfg: dict) -> tuple[date, date]:
    """Training period minus the warm-up (baseline-only) days at its start."""
    a, b = load_periods(cfg)["train"]
    return a + timedelta(days=int(cfg["periods"]["warmup_days"])), b
