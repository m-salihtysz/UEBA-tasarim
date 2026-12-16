"""Repository over the policy tables. One implementation for PostgreSQL (psycopg) and SQLite (tests, simulations)."""
import hashlib
import json
import sqlite3
import time
from datetime import datetime

from ueba.db.ddl import statements

AUDIT_GENESIS = "0" * 64


def _dt(x):
    if x is None or isinstance(x, datetime):
        return x
    return datetime.fromisoformat(str(x))


class SqlRepo:
    def __init__(self, conn, dialect: str):
        self.conn, self.dialect = conn, dialect
        self.ph = "%s" if dialect == "pg" else "?"

    # --- plumbing ---
    @classmethod
    def sqlite(cls, path: str = ":memory:") -> "SqlRepo":
        r = cls(sqlite3.connect(path, check_same_thread=False), "sqlite")
        r.init()
        return r

    @classmethod
    def postgres(cls, url: str, autocommit: bool = False) -> "SqlRepo":
        import psycopg
        r = cls(psycopg.connect(url, autocommit=autocommit), "pg")
        r.init()
        return r

    def init(self) -> None:
        for st in statements(self.dialect):
            self.conn.cursor().execute(st)
        self.conn.commit()

    def _ts(self, t):
        return t if (self.dialect == "pg" or t is None) else t.isoformat(sep=" ")

    def q(self, sql: str, params=()) -> list[dict]:
        cur = self.conn.cursor()
        cur.execute(sql.replace("%s", self.ph), tuple(params))
        if cur.description is None:
            return []
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]

    def x(self, sql: str, params=()) -> int:
        cur = self.conn.cursor()
        cur.execute(sql.replace("%s", self.ph) + (" RETURNING id" if sql.lstrip().upper().startswith("INSERT")
                                                    and "ON CONFLICT" not in sql.upper() and self.dialect == "pg" else ""),
                    tuple(params))
        if sql.lstrip().upper().startswith("INSERT") and "ON CONFLICT" not in sql.upper():
            return cur.fetchone()[0] if self.dialect == "pg" else cur.lastrowid
        return cur.rowcount

    def commit(self) -> None:
        self.conn.commit()

    # --- state ---
    def get_state(self, key: str, default=None):
        r = self.q("SELECT value FROM policy_state WHERE key = %s", (key,))
        return json.loads(r[0]["value"]) if r else default

    def set_state(self, key: str, value) -> None:
        self.x("INSERT INTO policy_state (key, value) VALUES (%s, %s) ON CONFLICT (key) DO UPDATE SET value = excluded.value",
               (key, json.dumps(value)))

    def set_replay(self, key: str, value) -> None:
        self.x("INSERT INTO replay_state (key, value) VALUES (%s, %s) ON CONFLICT (key) DO UPDATE SET value = excluded.value",
               (key, json.dumps(value)))

    def get_replay(self) -> dict:
        return {r["key"]: json.loads(r["value"]) for r in self.q("SELECT key, value FROM replay_state")}

    # --- users, cases, alerts ---
    def upsert_user(self, user: str, role: str, department: str, account_class: str) -> None:
        self.x("INSERT INTO users VALUES (%s, %s, %s, %s) ON CONFLICT (user_pseudonym) DO UPDATE SET role = excluded.role, "
               "department = excluded.department, account_class = excluded.account_class", (user, role, department, account_class))

    def user_class(self, user: str) -> str:
        r = self.q("SELECT account_class FROM users WHERE user_pseudonym = %s", (user,))
        return r[0]["account_class"] if r else "normal"

    def open_case(self, user: str):
        r = self.q("SELECT * FROM cases WHERE user_pseudonym = %s AND status <> 'closed' ORDER BY id DESC LIMIT 1", (user,))
        return r[0] if r else None

    def new_case(self, user: str, t: datetime, mode: str, risk: float, level: str) -> dict:
        cid = self.x("INSERT INTO cases (user_pseudonym, mode, status, opened_at, last_signal_at, max_risk, max_level) "
                     "VALUES (%s, %s, 'open', %s, %s, %s, %s)", (user, mode, self._ts(t), self._ts(t), risk, level))
        return self.get_case(cid)

    def get_case(self, cid: int):
        r = self.q("SELECT * FROM cases WHERE id = %s", (cid,))
        return r[0] if r else None

    def update_case(self, cid: int, **kw) -> None:
        sets = ", ".join(f"{k} = %s" for k in kw)
        vals = [self._ts(v) if isinstance(v, datetime) else v for v in kw.values()]
        self.x(f"UPDATE cases SET {sets} WHERE id = %s", (*vals, cid))

    def stale_open_cases(self, before: datetime) -> list[dict]:
        return self.q("SELECT * FROM cases WHERE status <> 'closed' AND last_signal_at < %s", (self._ts(before),))

    def list_cases(self, status=None, as_of=None) -> list[dict]:
        sql, params = "SELECT c.*, u.account_class FROM cases c LEFT JOIN users u ON u.user_pseudonym = c.user_pseudonym", []
        cond = []
        if status:
            cond.append("c.status = %s"); params.append(status)
        if as_of is not None:
            cond.append("c.opened_at <= %s"); params.append(self._ts(as_of))
        if cond:
            sql += " WHERE " + " AND ".join(cond)
        return self.q(sql + " ORDER BY c.max_risk DESC, c.id", params)

    def add_alert(self, case_id: int, user: str, t: datetime, risk: float, level: str, model_version: str, evidence) -> int:
        return self.x("INSERT INTO alerts (case_id, user_pseudonym, ts, risk, level, model_version, evidence) "
                      "VALUES (%s, %s, %s, %s, %s, %s, %s)",
                      (case_id, user, self._ts(t), risk, level, model_version, json.dumps(evidence, default=str)))

    def alerts_of(self, case_id: int) -> list[dict]:
        return self.q("SELECT * FROM alerts WHERE case_id = %s ORDER BY id", (case_id,))

    def last_alert_ts(self, case_id: int):
        r = self.q("SELECT max(ts) AS t FROM alerts WHERE case_id = %s", (case_id,))
        return _dt(r[0]["t"]) if r and r[0]["t"] else None

    # --- actions ---
    def add_action(self, case_id, user, t, mode, action, status, reason, conditions, reversible, key, expires_at=None):
        """Idempotent: returns None (and writes nothing) if the idempotency key already exists."""
        if self.q("SELECT 1 AS x FROM incident_actions WHERE idempotency_key = %s", (key,)):
            return None
        return self.x("INSERT INTO incident_actions (case_id, user_pseudonym, ts, mode, action, status, reason, conditions, "
                      "reversible, expires_at, idempotency_key) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                      (case_id, user, self._ts(t), mode, action, status, reason, json.dumps(conditions),
                       int(reversible), self._ts(expires_at), key))

    def set_action(self, aid: int, status: str, t: datetime, reason: str | None = None) -> None:
        self.x("UPDATE incident_actions SET status = %s, resolved_at = %s, reason = coalesce(%s, reason) WHERE id = %s",
               (status, self._ts(t), reason, aid))

    def get_action(self, aid: int):
        r = self.q("SELECT * FROM incident_actions WHERE id = %s", (aid,))
        return r[0] if r else None

    def actions_of(self, case_id: int) -> list[dict]:
        return self.q("SELECT * FROM incident_actions WHERE case_id = %s ORDER BY id", (case_id,))

    def pending_expired(self, t: datetime) -> list[dict]:
        return self.q("SELECT * FROM incident_actions WHERE status = 'pending_approval' AND expires_at <= %s", (self._ts(t),))

    def count_blocks_since(self, since: datetime, statuses=("applied", "would_apply")) -> int:
        ph = ", ".join(["%s"] * len(statuses))
        return self.q(f"SELECT count(*) AS n FROM incident_actions WHERE action = 'disable_account' AND ts > %s "
                      f"AND reason LIKE 'autonomous%%' AND status IN ({ph})", (self._ts(since), *statuses))[0]["n"]

    def blast_radius(self) -> dict:
        r = self.q("SELECT action, count(DISTINCT user_pseudonym) AS n FROM incident_actions "
                   "WHERE status IN ('applied') GROUP BY action")
        n = {x["action"]: x["n"] for x in r}
        total = self.get_state("total_users", 0) or 0
        return {"blocked_accounts": n.get("disable_account", 0), "mfa_required": n.get("require_mfa", 0),
                "sessions_revoked": n.get("revoke_sessions", 0), "total_users": total,
                "blocked_share": (n.get("disable_account", 0) / total) if total else None}

    # --- adapter, appeals, feedback, suppressions ---
    def log_adapter(self, t, user, action, key, reversible, result) -> None:
        self.x("INSERT INTO adapter_calls (ts, user_pseudonym, action, idempotency_key, reversible, result) VALUES (%s,%s,%s,%s,%s,%s)",
               (self._ts(t), user, action, key, int(reversible), result))

    def add_appeal(self, case_id, action_id, user, t, reason) -> int:
        return self.x("INSERT INTO appeals (case_id, action_id, user_pseudonym, ts, reason, status) VALUES (%s,%s,%s,%s,%s,'open')",
                      (case_id, action_id, user, self._ts(t), reason))

    def get_appeal(self, aid: int):
        r = self.q("SELECT * FROM appeals WHERE id = %s", (aid,))
        return r[0] if r else None

    def decide_appeal(self, aid: int, status: str, reviewer: str, t: datetime, note: str) -> None:
        self.x("UPDATE appeals SET status = %s, reviewer = %s, decided_at = %s, decision_note = %s WHERE id = %s",
               (status, reviewer, self._ts(t), note, aid))

    def add_feedback(self, case_id, analyst, label, note, t) -> int:
        return self.x("INSERT INTO feedback_labels (case_id, analyst, label, note, ts) VALUES (%s,%s,%s,%s,%s)",
                      (case_id, analyst, label, note, self._ts(t)))

    def add_suppression(self, user, rule_id, start, end, case_id) -> int:
        return self.x("INSERT INTO suppressions (user_pseudonym, rule_id, start_ts, end_ts, case_id) VALUES (%s,%s,%s,%s,%s)",
                      (user, rule_id, self._ts(start), self._ts(end), case_id))

    def active_suppressions(self, user: str, t: datetime) -> set[int]:
        r = self.q("SELECT rule_id FROM suppressions WHERE user_pseudonym = %s AND start_ts <= %s AND end_ts > %s",
                   (user, self._ts(t), self._ts(t)))
        return {x["rule_id"] for x in r}

    # --- audit trail (hash chained) ---
    def audit(self, t_event: datetime | None, actor: str, role: str, action: str, target: str, details: dict | None = None) -> str:
        last = self.q("SELECT hash FROM audit_log ORDER BY id DESC LIMIT 1")
        prev = last[0]["hash"] if last else AUDIT_GENESIS
        now = self._ts(datetime.fromtimestamp(time.time()))
        body = json.dumps({"te": str(t_event), "ts": str(now), "actor": actor, "role": role, "action": action,
                           "target": target, "details": details or {}}, sort_keys=True, default=str)
        h = hashlib.sha256((prev + body).encode()).hexdigest()
        self.x("INSERT INTO audit_log (ts_system, ts_event, actor, role, action, target, details, prev_hash, hash) "
               "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
               (now, self._ts(t_event), actor, role, action, target, body, prev, h))
        return h

    def audit_log(self, limit: int = 1000) -> list[dict]:
        return self.q("SELECT * FROM audit_log ORDER BY id DESC LIMIT %s", (limit,))

    def verify_audit_chain(self) -> bool:
        prev = AUDIT_GENESIS
        for r in self.q("SELECT * FROM audit_log ORDER BY id"):
            if r["prev_hash"] != prev or hashlib.sha256((prev + r["details"]).encode()).hexdigest() != r["hash"]:
                return False
            # the hash covers the body; the columns shown on screen must still say what the body says
            body = json.loads(r["details"])
            if any(body[k] != r[k] for k in ("actor", "role", "action", "target")) or body["te"] != str(r["ts_event"]):
                return False
            if "ts" in body and body["ts"] != str(r["ts_system"]):       # records written before "ts" was added lack it
                return False
            prev = r["hash"]
        return True

    def export(self, table: str) -> list[dict]:
        return self.q(f"SELECT * FROM {table}")


    # --- demo / dashboard read models (filled from the replay) ---
    def bulk(self, sql: str, rows: list[tuple]) -> None:
        cur = self.conn.cursor()
        cur.executemany(sql.replace("%s", self.ph), rows)

    def user_risk(self, user: str, since=None) -> list[dict]:
        return self.q("SELECT day, max_risk, max_q, max_b, max_a FROM user_risk_daily WHERE user_pseudonym = %s ORDER BY day", (user,))

    def case_timeline(self, case_id: int) -> dict:
        return {"risk": self.q("SELECT ts, risk, q, b, a, d, k FROM case_risk_hourly WHERE case_id = %s ORDER BY ts", (case_id,)),
                "evidence": self.q("SELECT ts, rule_id, n, points, points_undamped, chronic_days FROM case_evidence "
                                   "WHERE case_id = %s ORDER BY ts", (case_id,)),
                "actions": self.actions_of(case_id), "alerts": self.alerts_of(case_id)}

    def case_card(self, case_id: int):
        r = self.q("SELECT ts, card FROM alert_cards WHERE case_id = %s", (case_id,))
        return {"ts": r[0]["ts"], **json.loads(r[0]["card"])} if r else None

    def list_appeals(self, status=None) -> list[dict]:
        if status:
            return self.q("SELECT * FROM appeals WHERE status = %s ORDER BY id DESC", (status,))
        return self.q("SELECT * FROM appeals ORDER BY id DESC")

    def events_between(self, a, b) -> list[dict]:
        out = []
        for r in self.q("SELECT 'alert' AS kind, id, case_id, user_pseudonym, ts, risk, level AS info FROM alerts "
                        "WHERE ts > %s AND ts <= %s ORDER BY ts", (self._ts(a), self._ts(b))):
            out.append(r)
        for r in self.q("SELECT 'action' AS kind, id, case_id, user_pseudonym, ts, NULL AS risk, action || ':' || status AS info "
                        "FROM incident_actions WHERE ts > %s AND ts <= %s ORDER BY ts", (self._ts(a), self._ts(b))):
            out.append(r)
        return sorted(out, key=lambda r: str(r["ts"]))
