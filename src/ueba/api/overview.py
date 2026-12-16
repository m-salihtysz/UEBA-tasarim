"""SOC overview as of the replay cursor. Case state is rebuilt from alerts and timestamps up to `now`."""
from collections import Counter
from datetime import datetime, timedelta

from ueba.policy.repo import SqlRepo, _dt

def overview(repo: SqlRepo, now: datetime | None, medium: float, critical: float, days: int = 30) -> dict:
    now = now or datetime.max.replace(microsecond=0)
    at = repo._ts(now)
    # daily risk: complete days only
    newest = repo.q("SELECT max(day) AS d FROM user_risk_daily WHERE day < %s", (repo._ts(_day(now)),))[0]["d"]
    trend, top = [], []
    if newest:
        last = _dt(newest)
        rows = repo.q("SELECT user_pseudonym, day, max_risk FROM user_risk_daily WHERE day > %s AND day <= %s "
                      "AND max_risk >= %s", (repo._ts(last - timedelta(days=days)), repo._ts(last), medium))
        for i in range(days - 1, -1, -1):
            d = (last - timedelta(days=i)).date().isoformat()
            today = [r["max_risk"] for r in rows if str(r["day"])[:10] == d]
            trend.append({"day": d, "medium": sum(x < critical for x in today),
                          "critical": sum(x >= critical for x in today)})
        week: dict = {}
        for r in rows:
            if _dt(r["day"]) > last - timedelta(days=7):
                week[r["user_pseudonym"]] = max(week.get(r["user_pseudonym"], 0), r["max_risk"])
        top = [{"user": u, "risk": v} for u, v in sorted(week.items(), key=lambda x: (-x[1], x[0]))[:8]]

    # case state as it was at `now`
    cases = repo.q("SELECT id, user_pseudonym, opened_at, closed_at FROM cases WHERE opened_at <= %s", (at,))
    level = {}
    for a in repo.q("SELECT case_id, level, ts FROM alerts WHERE ts <= %s ORDER BY ts", (at,)):
        if a["level"] == "critical" or a["case_id"] not in level:
            level[a["case_id"]] = a["level"]
    is_open = [c for c in cases if c["closed_at"] is None or _dt(c["closed_at"]) > now]
    since = lambda n: now - timedelta(days=n) if now.year < 9999 else datetime.min

    # one user can have overlapping case windows: count each firing once
    fired = {(c_user, str(r["ts"]), r["rule_id"]) for c_user, r in (
        (r["user_pseudonym"], r) for r in repo.q(
            "SELECT c.user_pseudonym, e.ts, e.rule_id FROM case_evidence e JOIN cases c ON c.id = e.case_id "
            "WHERE e.ts <= %s AND e.ts > %s", (at, repo._ts(since(days)))))}
    rules = Counter(rule for _, _, rule in fired)
    return {
        "days": days,
        "stats": {"open": len(is_open), "open_critical": sum(level.get(c["id"]) == "critical" for c in is_open),
                  "new_week": sum(_dt(c["opened_at"]) > since(7) for c in cases),
                  "above_medium": (trend[-1]["medium"] + trend[-1]["critical"]) if trend else 0,
                  "risk_day": trend[-1]["day"] if trend else None},
        "trend": trend,
        "top": top,
        "rules": [{"rule": k, "count": v} for k, v in rules.most_common()],
    }


def _day(t: datetime) -> datetime:
    return t.replace(hour=0, minute=0, second=0, microsecond=0)
