"""One user's profile as of the replay cursor: identity, PCs, activity next to the team, past cases."""
from datetime import datetime, timedelta
from statistics import median

from ueba.api.asof import cases_asof
from ueba.policy.repo import SqlRepo

METRICS = [("logons", "Oturum açma"), ("usb", "USB takma"), ("files", "USB'ye kopyalanan dosya"),
           ("ext_email", "Dış e-posta"), ("web", "Web ziyareti"), ("pcs", "Farklı bilgisayar")]


def profile(repo: SqlRepo, user: str, now: datetime | None, medium: float) -> dict:
    """Only months that are complete before `now` are used (LDAP: previous month, as in scoring)."""
    month = now.strftime("%Y-%m") if now else "9999-99"
    prev = (now.replace(day=1) - timedelta(days=1)).strftime("%Y-%m") if now else None
    ids = repo.q("SELECT * FROM profile_ldap WHERE user_pseudonym = %s AND snapshot < %s ORDER BY snapshot DESC LIMIT 1",
                 (user, month))
    identity = ids[0] if ids else None
    if identity:
        identity["account_class"] = repo.user_class(user)

    pcs = repo.q("SELECT pc_pseudonym AS pc, sum(logon_days) AS days, min(month) AS first_month FROM profile_pc_month "
                 "WHERE user_pseudonym = %s AND month < %s GROUP BY pc_pseudonym ORDER BY 2 DESC LIMIT 8", (user, month))
    for p in pcs:
        p["users"] = repo.q("SELECT count(DISTINCT user_pseudonym) AS n FROM profile_pc_month "
                            "WHERE pc_pseudonym = %s AND month < %s", (p["pc"], month))[0]["n"]

    activity = None
    last = repo.q("SELECT max(month) AS m FROM profile_activity_month WHERE month < %s", (month,))[0]["m"]
    month_used = prev if prev and prev <= (last or "") else last
    if identity and month_used:
        group = "team" if identity["team"] else "department"
        members = repo.q(f"SELECT user_pseudonym AS u FROM profile_ldap WHERE snapshot = %s AND {group} = %s",
                         (identity["snapshot"], identity[group]))
        others = [m["u"] for m in members if m["u"] != user]
        marks = ", ".join(["%s"] * (len(others) + 1))
        found = {r["user_pseudonym"]: r for r in repo.q(
            f"SELECT * FROM profile_activity_month WHERE month = %s AND user_pseudonym IN ({marks})",
            (month_used, user, *others))}
        value = lambda u, k: found[u][k] if u in found else 0
        activity = {"month": month_used, "group": group, "group_size": len(others), "rows": [
            {"label": label, "user": value(user, k),
             "group_median": median([value(u, k) for u in others]) if others else None} for k, label in METRICS]}

    cases = repo.q("SELECT * FROM cases WHERE user_pseudonym = %s "
                   + ("AND opened_at <= %s " if now else "") + "ORDER BY opened_at DESC",
                   (user, repo._ts(now)) if now else (user,))
    if now:                                                    # status and risk as they were then, not as stored
        cases = sorted(cases_asof(repo, cases, now, medium), key=lambda c: str(c["opened_at"]), reverse=True)
    return {"identity": identity, "pcs": pcs, "activity": activity, "cases": cases}
