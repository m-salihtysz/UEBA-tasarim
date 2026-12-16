"""Automatic measures while the demo replay is playing (docs/TASARIM.md section 4):
risk >= critical -> request MFA; risk >= auto_freeze_risk and every other condition -> temporary freeze that a SOC
manager confirms or lifts. Everything else is a human decision. Uses only data up to the hour being processed."""
import asyncio
import logging
import uuid
from datetime import datetime, timedelta

from starlette.concurrency import run_in_threadpool

from ueba.api import replay_ctl
from ueba.policy.engine import PolicyEngine
from ueba.policy.keycloak import KeycloakError
from ueba.policy.repo import _dt

log = logging.getLogger("ueba.automation")
MAX_GAP = timedelta(hours=240)                    # a jump larger than this (seek, "max" speed) is not "playing"
REASON = "automatic"

RULE_CHANNEL = {1: "logon", 2: "logon", 3: "logon", 4: "device", 5: "file", 6: "http", 7: "email", 9: "email"}


def decisions(eng: PolicyEngine, cfg: dict, start: datetime, end: datetime) -> list[dict]:
    """Case-hours in (start, end] with critical risk, and whether the freeze conditions hold at each."""
    repo, p = eng.repo, cfg["policy"]
    confident = {r for r, v in cfg["rules"]["catalog"].items() if v["confidence"] >= 1.0}
    rows = repo.q("SELECT h.case_id, h.ts, h.risk, c.user_pseudonym FROM case_risk_hourly h JOIN cases c ON c.id = h.case_id "
                  "WHERE h.ts > %s AND h.ts <= %s AND h.ts >= c.opened_at AND h.ts <= c.last_signal_at AND h.risk >= %s "
                  "ORDER BY h.ts, h.risk DESC", (repo._ts(start), repo._ts(end), eng.crit))
    out = []
    for r in rows:
        h, cid = _dt(r["ts"]), r["case_id"]
        since = lambda hours: repo._ts(h - timedelta(hours=hours))
        fired = repo.q("SELECT ts, rule_id FROM case_evidence WHERE case_id = %s AND ts > %s AND ts <= %s",
                       (cid, since(72), repo._ts(h)))
        qmax = repo.q("SELECT max(q) AS q FROM case_risk_hourly WHERE case_id = %s AND ts > %s AND ts <= %s",
                      (cid, since(24), repo._ts(h)))[0]["q"] or 0.0
        high = any(f["rule_id"] in confident and _dt(f["ts"]) > h - timedelta(hours=24) for f in fired)
        conds = {"c1_risk_extreme": r["risk"] >= p["auto_freeze_risk"],
                 "c2_high_conf_rule_and_q99": bool(high and qmax >= eng.q_min),
                 "c3_three_channels": len({RULE_CHANNEL[f["rule_id"]] for f in fired}) >= eng.min_channels,
                 "c4_normal_account": repo.user_class(r["user_pseudonym"]) == "normal"}
        out.append({"case": cid, "user": r["user_pseudonym"], "ts": h, "risk": r["risk"], "conditions": conds,
                    "rules": {f["rule_id"] for f in fired}})
    return out


def _done_today(repo, case_id: int, action: str, t: datetime) -> bool:
    return any(a["action"] == action and a["reason"].startswith(REASON) and _dt(a["ts"]).date() == t.date()
               for a in repo.actions_of(case_id))


def _frozen(repo, case_id: int) -> bool:
    return any(a["action"] == "disable_account" and a["status"] == "applied" for a in repo.actions_of(case_id))


def _overridden(repo, case_id: int) -> bool:
    """A person reopened the account or lifted a measure: the system does not act on this case again."""
    return any(a["status"] == "reverted" for a in repo.actions_of(case_id))


def _apply(eng: PolicyEngine, d: dict, action: str, reason: str, conditions: dict) -> None:
    key = uuid.uuid4().hex
    getattr(eng.adapter, action)(d["user"], key, d["ts"])              # raises before anything is recorded
    eng.repo.add_action(d["case"], d["user"], d["ts"], "AUTO", action, "applied", reason, conditions, True, key)
    eng.repo.audit(d["ts"], "sistem", "system", action, f"case:{d['case']}", {"risk": d["risk"], "automatic": True})


def step(eng: PolicyEngine, cfg: dict, start: datetime, end: datetime) -> int:
    repo, applied = eng.repo, 0
    for d in decisions(eng, cfg, start, end):
        if eng.kill_switch:
            break
        cid, t = d["case"], d["ts"]
        muted = repo.active_suppressions(d["user"], t)             # an analyst called these rules a false alarm
        if _frozen(repo, cid) or _overridden(repo, cid) or (d["rules"] and not d["rules"] - muted):
            continue
        if not _done_today(repo, cid, "require_mfa", t):
            _apply(eng, d, "require_mfa", f"{REASON}: kritik risk", {})
            applied += 1
        recent = repo.q("SELECT count(*) AS n FROM incident_actions WHERE action = 'disable_account' AND mode = 'AUTO' "
                        "AND ts > %s AND ts <= %s", (repo._ts(t - timedelta(hours=1)), repo._ts(t)))[0]["n"]
        conds = {**d["conditions"], "c5_hourly_limit": recent < eng.max_per_hour, "c6_kill_switch_off": True}
        if all(conds.values()) and not _done_today(repo, cid, "disable_account", t):
            _apply(eng, d, "disable_account", f"{REASON}: geçici dondurma", conds)
            applied += 1
        repo.commit()
    return applied


def tick(eng: PolicyEngine, cfg: dict) -> int:
    """Processes the hours the replay played since the previous tick."""
    repo = eng.repo
    if not repo.get_replay().get("last_event_time"):
        return 0
    clock = replay_ctl.current(repo)
    now = datetime.fromisoformat(clock["event_time"])
    last = repo.get_replay().get("auto_done")
    last = datetime.fromisoformat(last) if last else None
    applied = 0
    if clock["running"] and last is not None and timedelta(0) < now - last <= MAX_GAP:
        applied = step(eng, cfg, last, now)
    repo.set_replay("auto_done", now.isoformat(sep=" "))
    repo.commit()
    return applied


async def run(make_engine, make_cfg) -> None:
    while True:
        await asyncio.sleep(1.0)
        try:
            await run_in_threadpool(lambda: tick(make_engine(), make_cfg()))
        except KeycloakError as e:
            log.warning("automation waiting for the identity system: %s", e)      # same hours are retried
        except Exception:
            log.exception("automation tick failed")
