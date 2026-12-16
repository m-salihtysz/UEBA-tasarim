import asyncio
import json
import os
import uuid
from contextlib import asynccontextmanager, suppress
from datetime import datetime, timezone

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel

from ueba.api import asof, auth, automation, case_events, overview, profile, replay_ctl
from ueba.common.config import load_config
from ueba.policy import appeals
from ueba.policy.adapter import MockAdapter
from ueba.policy.config import load_policy_cfg
from ueba.policy.engine import MODES, PolicyEngine
from ueba.policy.keycloak import Keycloak, KeycloakAdapter, KeycloakError
from ueba.policy.rbac import Forbidden, require
from ueba.policy.repo import SqlRepo

@asynccontextmanager
async def lifespan(_: FastAPI):
    """Automatic measures run only where an identity system is connected."""
    task = None
    if os.environ.get("UEBA_ADAPTER") == "keycloak":
        task = asyncio.create_task(automation.run(lambda: get_engine(get_repo(), get_cfg()), get_cfg))
    yield
    if task:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


app = FastAPI(title="Sezgi", lifespan=lifespan)
app.include_router(auth.router)
_state: dict = {"repo": None, "cfg": None}


@app.middleware("http")
async def require_login(request: Request, call_next):
    """With authentication on, everything except health and the login flow needs a session."""
    path = request.url.path
    if auth.enabled() and path != "/health" and not path.startswith("/auth/"):
        s = auth.session_of(request)
        if s is None:
            return JSONResponse({"detail": "Giriş gerekli"}, 401)
        if s["role"] == "auditor" and request.method not in ("GET", "HEAD"):
            return JSONResponse({"detail": "Denetçi yalnızca okuyabilir."}, 403)
    return await call_next(request)


def get_repo() -> SqlRepo:
    if _state["repo"] is None:
        url = os.environ.get("DATABASE_URL")
        _state["repo"] = SqlRepo.postgres(url, autocommit=True) if url else SqlRepo.sqlite()
    return _state["repo"]


def get_cfg() -> dict:
    if _state["cfg"] is None:
        _state["cfg"] = load_policy_cfg(load_config())
    return _state["cfg"]


def get_engine(repo: SqlRepo = Depends(get_repo), cfg: dict = Depends(get_cfg)) -> PolicyEngine:
    adapter = KeycloakAdapter(repo, Keycloak.from_env()) if os.environ.get("UEBA_ADAPTER") == "keycloak" else MockAdapter(repo)
    return PolicyEngine(cfg, repo, adapter, model_version=repo.get_replay().get("model_version", "unknown"),
                        actor="api")


class Who:
    """Caller identity and event clock. With authentication on, both come from the server side; headers are ignored."""

    def __init__(self, request: Request, x_actor: str = Header("anonymous"), x_role: str = Header("anonymous"),
                 x_event_time: str | None = Header(None), repo: SqlRepo = Depends(get_repo)):
        self.actor, self.role = x_actor, x_role
        if auth.enabled():
            s = auth.session_of(request)
            self.actor, self.role, x_event_time = s["username"], s["role"], None
        if x_event_time:
            self.t = datetime.fromisoformat(x_event_time)
        elif repo.get_replay().get("last_event_time"):
            self.t = datetime.fromisoformat(replay_ctl.current(repo)["event_time"])       # demo replay cursor (event clock)
        else:
            self.t = datetime.now(timezone.utc).replace(tzinfo=None)


def _guard(fn):
    try:
        return fn()
    except Forbidden as e:
        raise HTTPException(403, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))
    except KeycloakError as e:
        raise HTTPException(502, str(e))


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/policy/mode")
def get_mode(eng: PolicyEngine = Depends(get_engine)) -> dict:
    return {"mode": eng.mode, "kill_switch": eng.kill_switch, "modes": list(MODES)}


class ModeBody(BaseModel):
    mode: str


@app.put("/policy/mode")
def put_mode(body: ModeBody, who: Who = Depends(), eng: PolicyEngine = Depends(get_engine)) -> dict:
    def f():
        require(who.role, "set_mode")
        eng.set_mode(body.mode, who.actor, who.role, who.t)
        eng.repo.commit()
        return {"mode": eng.mode}
    return _guard(f)


class KillBody(BaseModel):
    on: bool


@app.post("/policy/kill-switch")
def kill_switch(body: KillBody, who: Who = Depends(), eng: PolicyEngine = Depends(get_engine)) -> dict:
    def f():
        require(who.role, "kill_switch")
        eng.set_kill_switch(body.on, who.actor, who.role, who.t)
        eng.repo.commit()
        return {"kill_switch": eng.kill_switch}
    return _guard(f)


@app.get("/policy/blast-radius")
def blast(repo: SqlRepo = Depends(get_repo)) -> dict:
    return repo.blast_radius()


@app.get("/cases")
def cases(status: str | None = None, as_of: str | None = None, who: Who = Depends(),
          repo: SqlRepo = Depends(get_repo), cfg: dict = Depends(get_cfg)) -> list[dict]:
    """as_of='cursor' shows the cases opened up to the demo replay cursor, in the state they had then."""
    _guard(lambda: require(who.role, "read_cases"))
    t = None
    if as_of:
        t = datetime.fromisoformat(replay_ctl.current(repo)["event_time"]) if as_of == "cursor" else datetime.fromisoformat(as_of)
    if t is None:
        return repo.list_cases(status)[:500]
    rows = asof.cases_asof(repo, repo.list_cases(None, t), t, cfg["policy"]["threshold_medium"])
    return [c for c in rows if not status or c["status"] == status][:500]


@app.get("/cases/{case_id}")
def case(case_id: int, who: Who = Depends(), repo: SqlRepo = Depends(get_repo),
         cfg: dict = Depends(get_cfg)) -> dict:
    _guard(lambda: require(who.role, "read_cases"))
    c = repo.get_case(case_id)
    if c is None:
        raise HTTPException(404, "no such case")
    now = _cursor(repo)
    if now is not None:
        c = asof.cases_asof(repo, [c], now, cfg["policy"]["threshold_medium"])[0]
    c["account_class"] = repo.user_class(c["user_pseudonym"])
    return {"case": c, "alerts": asof.until(repo.alerts_of(case_id), now),
            "actions": asof.until(repo.actions_of(case_id), now),
            "appeals": repo.q("SELECT * FROM appeals WHERE case_id = %s", (case_id,)),
            "feedback": repo.q("SELECT label, analyst, note FROM feedback_labels WHERE case_id = %s ORDER BY id DESC LIMIT 1",
                               (case_id,))}


class FeedbackBody(BaseModel):
    label: str
    note: str = ""


@app.post("/cases/{case_id}/feedback")
def feedback(case_id: int, body: FeedbackBody, who: Who = Depends(), eng: PolicyEngine = Depends(get_engine)) -> dict:
    def f():
        r = appeals.submit_feedback(eng.repo, case_id, who.actor, who.role, body.label, body.note, who.t, eng.supp_days)
        eng.repo.commit()
        return r
    return _guard(f)


class AppealBody(BaseModel):
    reason: str


@app.post("/cases/{case_id}/appeal")
def appeal(case_id: int, body: AppealBody, who: Who = Depends(), eng: PolicyEngine = Depends(get_engine)) -> dict:
    def f():
        c = eng.repo.get_case(case_id)
        if c is None:
            raise ValueError("no such case")
        r = appeals.submit_appeal(eng.repo, case_id, c["user_pseudonym"], who.role, body.reason, who.t, who.actor)
        eng.repo.commit()
        return r
    return _guard(f)


class NoteBody(BaseModel):
    note: str = ""


@app.post("/cases/{case_id}/approve")
def approve(case_id: int, who: Who = Depends(), eng: PolicyEngine = Depends(get_engine)) -> dict:
    def f():
        _require_privileged(eng.repo, _case_or_404(eng.repo, case_id), who)
        r = eng.approve(case_id, who.actor, who.role, who.t)
        if r == "applied":                                  # an analyst-approved block also ends open sessions
            _end_sessions(eng, eng.repo.get_case(case_id), who)
        eng.repo.commit()
        return {"result": r}
    return _guard(f)


@app.post("/cases/{case_id}/reject")
def reject(case_id: int, body: NoteBody, who: Who = Depends(), eng: PolicyEngine = Depends(get_engine)) -> dict:
    def f():
        _require_privileged(eng.repo, _case_or_404(eng.repo, case_id), who)
        r = eng.reject(case_id, who.actor, who.role, who.t, body.note)
        eng.repo.commit()
        return {"result": r}
    return _guard(f)


def _record(eng: PolicyEngine, case: dict, who: Who, action: str, reversible: bool) -> None:
    """A manual analyst action: unique key, so freeze -> restore -> freeze works within one event hour."""
    eng.repo.add_action(case["id"], case["user_pseudonym"], who.t, "MANUAL", action, "applied",
                        f"manual by {who.actor}", {}, reversible, uuid.uuid4().hex)
    eng.repo.audit(who.t, who.actor, who.role, action, f"case:{case['id']}", {"manual": True})


def _end_sessions(eng: PolicyEngine, case: dict, who: Who) -> None:
    eng.adapter.revoke_sessions(case["user_pseudonym"], uuid.uuid4().hex, who.t)
    _record(eng, case, who, "revoke_sessions", False)


def _require_privileged(repo: SqlRepo, case: dict, who: Who) -> None:
    """Blocking a privileged account (admin, manager, on-call) is a SOC manager decision."""
    require(who.role, "approve")
    if repo.user_class(case["user_pseudonym"]) != "normal":
        require(who.role, "block_privileged")


def _require_restorable(repo: SqlRepo, case_id: int, who: Who) -> None:
    """An analyst cannot undo a manager's block, and an open appeal is decided through the appeal."""
    if repo.q("SELECT 1 AS x FROM appeals WHERE case_id = %s AND status = 'open'", (case_id,)):
        raise ValueError("Açık itiraz var: hesabı İtirazlar sayfasından karara bağlayın.")
    for a in repo.actions_of(case_id):
        if a["action"] == "disable_account" and a["status"] == "applied":
            if a["reason"].startswith(automation.REASON):              # the system's freeze is reviewed by a manager
                require(who.role, "block_privileged")
            by = a["reason"].rsplit(" by ", 1)[-1]
            manager = repo.q("SELECT 1 AS x FROM audit_log WHERE actor = %s AND role = 'admin' LIMIT 1", (by,))
            if manager:
                require(who.role, "block_privileged")


def _waiting_review(repo: SqlRepo, case_id: int, now: datetime | None) -> dict | None:
    """The automatic freeze of this case that no manager has confirmed or lifted yet."""
    for a in asof.until(repo.actions_of(case_id), now):
        if a["action"] == "disable_account" and a["status"] == "applied" and a["reason"].startswith(automation.REASON):
            return a
    return None


@app.get("/reviews")
def reviews(who: Who = Depends(), repo: SqlRepo = Depends(get_repo)) -> list[dict]:
    """Automatic freezes waiting for a SOC manager."""
    _guard(lambda: require(who.role, "read_cases"))
    now = _cursor(repo)
    rows = repo.q("SELECT case_id, user_pseudonym, ts, reason, action, status FROM incident_actions "
                  "WHERE action = 'disable_account' AND status = 'applied' AND mode = 'AUTO' ORDER BY ts DESC")
    return [r for r in asof.until(rows, now) if r["reason"].startswith(automation.REASON)]


def _case_or_404(repo: SqlRepo, case_id: int) -> dict:
    c = repo.get_case(case_id)
    if c is None:
        raise HTTPException(404, "no such case")
    return c


@app.get("/cases/{case_id}/account")
def account(case_id: int, who: Who = Depends(), eng: PolicyEngine = Depends(get_engine)) -> dict:
    """State of the case user's account in the identity system (read live, not from our database)."""
    def f():
        require(who.role, "read_cases")
        user = _case_or_404(eng.repo, case_id)["user_pseudonym"]
        if not isinstance(eng.adapter, KeycloakAdapter):
            return {"connected": False}
        kc = eng.adapter.kc
        if who.role in ("analyst", "admin"):
            kc.ensure_user(user)              # a real company already has the account; the demo creates it on first view
        secret = {"password": kc.demo_password} if who.role in ("analyst", "admin") else {}     # not for auditors
        return {"auto_pending": _waiting_review(eng.repo, case_id, _cursor(eng.repo)) is not None,
                "connected": True, "username": user, "login_url": kc.login_url, **secret, **kc.status(user)}
    return _guard(f)


class AccountBody(BaseModel):
    action: str


@app.post("/cases/{case_id}/account")
def account_action(case_id: int, body: AccountBody, who: Who = Depends(),
                   eng: PolicyEngine = Depends(get_engine)) -> dict:
    def f():
        require(who.role, "approve")
        case = _case_or_404(eng.repo, case_id)
        user, a = case["user_pseudonym"], body.action
        if a not in ("create", "require_mfa", "freeze", "restore", "confirm"):
            raise ValueError("unknown account action")
        if a == "freeze":
            _require_privileged(eng.repo, case, who)
        if a == "restore":
            _require_privileged(eng.repo, case, who)
            _require_restorable(eng.repo, case_id, who)
        if a == "confirm":
            require(who.role, "block_privileged")
            waiting = _waiting_review(eng.repo, case_id, _cursor(eng.repo))
            if not waiting:
                raise ValueError("Onay bekleyen otomatik dondurma yok.")
            eng.repo.set_action(waiting["id"], "applied", who.t, f"confirmed by {who.actor}")
            eng.repo.audit(who.t, who.actor, who.role, "confirm_freeze", f"case:{case_id}", {})
        elif a == "create":
            if not isinstance(eng.adapter, KeycloakAdapter):
                raise ValueError("kimlik sistemi bağlı değil")
            eng.adapter.kc.ensure_user(user)
            eng.repo.audit(who.t, who.actor, who.role, "create_account", f"case:{case_id}", {})
        elif a == "require_mfa":
            eng.adapter.require_mfa(user, uuid.uuid4().hex, who.t)
            _record(eng, case, who, "require_mfa", True)
            _end_sessions(eng, case, who)     # step-up: sign in again now, with the second factor
        elif a == "freeze":
            eng.adapter.disable_account(user, uuid.uuid4().hex, who.t)
            for p in eng.repo.actions_of(case_id):                  # a waiting approval is answered by the freeze
                if p["status"] == "pending_approval":
                    eng.repo.set_action(p["id"], "applied", who.t, f"approved by {who.actor}")
            _record(eng, case, who, "disable_account", True)
            _end_sessions(eng, case, who)
        else:
            eng.adapter.restore_account(user, uuid.uuid4().hex, who.t)
            for p in eng.repo.actions_of(case_id):
                if p["status"] == "applied" and p["action"] in ("disable_account", "require_mfa"):
                    eng.repo.set_action(p["id"], "reverted", who.t, f"restored by {who.actor}")
            eng.repo.audit(who.t, who.actor, who.role, "restore_account", f"case:{case_id}", {})
        eng.repo.commit()
        return {"ok": True}
    return _guard(f)


class ReviewBody(BaseModel):
    decision: str
    note: str = ""


@app.post("/appeals/{appeal_id}/review")
def review(appeal_id: int, body: ReviewBody, who: Who = Depends(), eng: PolicyEngine = Depends(get_engine)) -> dict:
    def f():
        r = appeals.review_appeal(eng.repo, eng.adapter, appeal_id, who.actor, who.role, body.decision, body.note, who.t,
                                  eng.supp_days)
        eng.repo.commit()
        return {"result": r}
    return _guard(f)


@app.get("/audit")
def audit(limit: int = 200, who: Who = Depends(), repo: SqlRepo = Depends(get_repo)) -> dict:
    _guard(lambda: require(who.role, "read_audit"))
    return {"chain_ok": repo.verify_audit_chain(), "entries": repo.audit_log(limit)}


@app.get("/replay/state")
def replay_state(repo: SqlRepo = Depends(get_repo)) -> dict:
    return repo.get_replay()


@app.get("/cases/{case_id}/timeline")
def timeline(case_id: int, who: Who = Depends(), repo: SqlRepo = Depends(get_repo)) -> dict:
    _guard(lambda: require(who.role, "read_cases"))
    now = _cursor(repo)
    return {k: asof.until(v, now) for k, v in repo.case_timeline(case_id).items()}


def _cursor(repo: SqlRepo) -> datetime | None:
    """The demo replay's event time, or None when no replay is loaded."""
    if not repo.get_replay().get("last_event_time"):
        return None
    return datetime.fromisoformat(replay_ctl.current(repo)["event_time"])


@app.get("/watchlist")
def watchlist(who: Who = Depends(), repo: SqlRepo = Depends(get_repo)) -> list[dict]:
    """Departure-risk list up to the replay cursor. Information only: it feeds no score and no action."""
    t = datetime.fromisoformat(replay_ctl.current(repo)["event_time"])
    return repo.q("SELECT user_pseudonym, ts, surge_day, visits, usual, usb_days FROM watchlist WHERE ts <= %s "
                  "ORDER BY ts DESC", (repo._ts(t),))


@app.get("/overview")
def soc_overview(who: Who = Depends(), repo: SqlRepo = Depends(get_repo), cfg: dict = Depends(get_cfg)) -> dict:
    _guard(lambda: require(who.role, "read_cases"))
    p = cfg["policy"]
    return overview.overview(repo, _cursor(repo), p["threshold_medium"], p["threshold_critical"])


@app.get("/users/{pseudonym}/profile")
def user_profile(pseudonym: str, who: Who = Depends(), eng: PolicyEngine = Depends(get_engine),
                 cfg: dict = Depends(get_cfg)) -> dict:
    _guard(lambda: require(who.role, "read_cases"))
    out = profile.profile(eng.repo, pseudonym, _cursor(eng.repo), cfg["policy"]["threshold_medium"])
    out["account"] = None
    if isinstance(eng.adapter, KeycloakAdapter) and out["identity"]:
        try:
            out["account"] = eng.adapter.kc.status(pseudonym)
        except KeycloakError:
            pass                                               # the profile is still useful without it
    return out


@app.get("/cases/{case_id}/events")
def events_of_case(case_id: int, day: str | None = None, who: Who = Depends(),
                   repo: SqlRepo = Depends(get_repo)) -> dict:
    _guard(lambda: require(who.role, "read_cases"))
    c = _case_or_404(repo, case_id)
    return _guard(lambda: case_events.timeline(repo, c, _cursor(repo), day))


@app.get("/cases/{case_id}/card")
def card(case_id: int, who: Who = Depends(), repo: SqlRepo = Depends(get_repo)) -> dict:
    _guard(lambda: require(who.role, "read_cases"))
    c = repo.case_card(case_id)
    now = _cursor(repo)
    if c is None or (now is not None and datetime.fromisoformat(str(c["ts"])) > now):
        raise HTTPException(404, "no alert card for this case")
    return c


@app.get("/users/{pseudonym}/risk")
def user_risk(pseudonym: str, who: Who = Depends(), repo: SqlRepo = Depends(get_repo)) -> list[dict]:
    _guard(lambda: require(who.role, "read_cases"))
    now = _cursor(repo)
    return [r for r in repo.user_risk(pseudonym) if now is None or str(r["day"])[:10] < now.date().isoformat()]


@app.get("/appeals")
def list_appeals(status: str | None = None, who: Who = Depends(), repo: SqlRepo = Depends(get_repo)) -> list[dict]:
    _guard(lambda: require(who.role, "read_cases"))
    rows = repo.list_appeals(status)
    for r in rows:                                             # tells the UI why the buttons are missing
        r["own_block"] = repo.get_action(r["action_id"])["reason"].endswith(f" by {who.actor}")
    return rows


class SpeedBody(BaseModel):
    speed: str = "1x"


class SeekBody(BaseModel):
    to: str


@app.post("/replay/start")
def replay_start(body: SpeedBody, repo: SqlRepo = Depends(get_repo)) -> dict:
    return _guard(lambda: replay_ctl.start(repo, body.speed))


@app.post("/replay/pause")
def replay_pause(repo: SqlRepo = Depends(get_repo)) -> dict:
    return replay_ctl.pause(repo)


@app.post("/replay/resume")
def replay_resume(body: SpeedBody | None = None, repo: SqlRepo = Depends(get_repo)) -> dict:
    return _guard(lambda: replay_ctl.resume(repo, body.speed if body else None))


@app.post("/replay/seek")
def replay_seek(body: SeekBody, repo: SqlRepo = Depends(get_repo)) -> dict:
    return _guard(lambda: replay_ctl.seek(repo, body.to))


@app.get("/replay/clock")
def replay_clock(repo: SqlRepo = Depends(get_repo)) -> dict:
    """Both clocks: event time (simulated) and system time (wall); never mixed."""
    return replay_ctl.current(repo)


@app.get("/stream")
async def stream(once: bool = False, repo: SqlRepo = Depends(get_repo)):
    """Server-sent events: clock ticks plus the alerts and actions the replay cursor passes."""
    async def gen():
        last = datetime.fromisoformat(replay_ctl.current(repo)["event_time"])
        # actions taken from now on carry an event time the cursor has already passed: follow them by row id
        first_id = seen = repo.q("SELECT coalesce(max(id), 0) AS i FROM incident_actions")[0]["i"]
        while True:
            c = replay_ctl.current(repo)
            now = datetime.fromisoformat(c["event_time"])
            last = min(last, now)          # the cursor was rewound: replay the alerts from there again
            events = [e for e in (repo.events_between(last, now) if now > last else [])
                      if ":would_" not in str(e["info"]) and not (e["kind"] == "action" and e["id"] > first_id)]
            fresh = repo.q("SELECT 'action' AS kind, id, case_id, user_pseudonym, ts, NULL AS risk, "
                           "action || ':' || status AS info, reason FROM incident_actions WHERE id > %s ORDER BY id", (seen,))
            if fresh:
                seen = fresh[-1]["id"]
                events += fresh
            yield f"event: clock\ndata: {json.dumps(c)}\n\n"
            for e in events[:200]:
                yield f"event: {e['kind']}\ndata: {json.dumps(e, default=str)}\n\n"
            last = now
            if once:
                return
            await asyncio.sleep(1.0)
    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})
