"""Cases as they looked at the replay cursor: the stored rows hold the final state, which a viewer must not see early."""
from datetime import datetime

from ueba.policy.repo import SqlRepo, _dt


def cases_asof(repo: SqlRepo, cases: list[dict], now: datetime, medium: float) -> list[dict]:
    """Rebuild status, level, peak risk and last signal of already opened cases from data up to `now`."""
    at = repo._ts(now)
    peak = {r["id"]: r for r in repo.q(
        "SELECT c.id, max(h.risk) AS risk, max(CASE WHEN h.risk >= %s THEN h.ts END) AS signal "
        "FROM cases c JOIN case_risk_hourly h ON h.case_id = c.id AND h.ts >= c.opened_at AND h.ts <= c.last_signal_at "
        "WHERE h.ts <= %s GROUP BY c.id", (medium, at))}
    alerts: dict = {}
    for a in repo.q("SELECT case_id, level, risk, ts FROM alerts WHERE ts <= %s ORDER BY ts", (at,)):
        cur = alerts.setdefault(a["case_id"], {"level": a["level"], "risk": a["risk"], "ts": a["ts"]})
        cur.update(level="critical" if "critical" in (cur["level"], a["level"]) else a["level"],
                   risk=max(cur["risk"], a["risk"]), ts=a["ts"])
    out = []
    for c in cases:
        c = dict(c)
        seen, last = peak.get(c["id"]), alerts.get(c["id"])
        if c["closed_at"] is not None and _dt(c["closed_at"]) > now:
            c["status"], c["closed_at"] = "open", None
        if last:
            c["max_level"] = last["level"]
        c["max_risk"] = seen["risk"] if seen else (last["risk"] if last else c["max_risk"])
        c["last_signal_at"] = (seen and seen["signal"]) or (last["ts"] if last else c["opened_at"])
        out.append(c)
    return sorted(out, key=lambda c: (-c["max_risk"], c["id"]))


def until(rows: list[dict], now: datetime | None) -> list[dict]:
    """Rows up to the cursor. Simulated ("would_...") entries of the offline shadow run are not shown."""
    return [r for r in rows if not str(r.get("status", "")).startswith("would_")
            and (now is None or _dt(r["ts"]) <= now)]
