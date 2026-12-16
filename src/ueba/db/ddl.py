"""PostgreSQL schema (docs/TASARIM.md section 5) and a portable SQLite twin used by the tests.
JSON payloads are stored as TEXT in both dialects."""

MONTHS = [f"{y}-{m:02d}" for y, m in [(2010, i) for i in range(1, 13)] + [(2011, i) for i in range(1, 7)]]


def statements(dialect: str) -> list[str]:
    pg = dialect == "pg"
    ts = "TIMESTAMP" if pg else "TEXT"
    pk = "BIGSERIAL PRIMARY KEY" if pg else "INTEGER PRIMARY KEY AUTOINCREMENT"
    s = []
    if pg:
        s.append(f"""CREATE TABLE IF NOT EXISTS events (id TEXT NOT NULL, ts {ts} NOT NULL, user_pseudonym TEXT, pc_pseudonym TEXT,
                     event_type TEXT, channel TEXT, details TEXT, PRIMARY KEY (id, ts)) PARTITION BY RANGE (ts)""")
        for m in MONTHS:
            y, mo = int(m[:4]), int(m[5:])
            ny, nm = (y + mo // 12, mo % 12 + 1)
            s.append(f"CREATE TABLE IF NOT EXISTS events_{y}_{mo:02d} PARTITION OF events "
                     f"FOR VALUES FROM ('{y}-{mo:02d}-01') TO ('{ny}-{nm:02d}-01')")
    else:
        s.append(f"CREATE TABLE IF NOT EXISTS events (id TEXT, ts {ts}, user_pseudonym TEXT, pc_pseudonym TEXT, "
                 "event_type TEXT, channel TEXT, details TEXT)")
    s += [
        f"CREATE TABLE IF NOT EXISTS user_features (user_pseudonym TEXT, h {ts}, features TEXT, PRIMARY KEY (user_pseudonym, h))",
        f"CREATE TABLE IF NOT EXISTS user_baselines (user_pseudonym TEXT, as_of_day {ts}, feature TEXT, kind TEXT, "
        "median DOUBLE PRECISION, mad DOUBLE PRECISION, n_obs INTEGER)",
        f"CREATE TABLE IF NOT EXISTS peer_baselines (group_key TEXT, as_of_day {ts}, feature TEXT, "
        "median DOUBLE PRECISION, mad DOUBLE PRECISION, n_members INTEGER)",
        "CREATE TABLE IF NOT EXISTS users (user_pseudonym TEXT PRIMARY KEY, role TEXT, department TEXT, account_class TEXT)",
        f"CREATE TABLE IF NOT EXISTS cases (id {pk}, user_pseudonym TEXT NOT NULL, mode TEXT, status TEXT NOT NULL, "
        f"opened_at {ts} NOT NULL, closed_at {ts}, last_signal_at {ts}, max_risk DOUBLE PRECISION, max_level TEXT, "
        "unanswered_critical INTEGER DEFAULT 0)",
        f"CREATE TABLE IF NOT EXISTS alerts (id {pk}, case_id BIGINT, user_pseudonym TEXT, ts {ts}, risk DOUBLE PRECISION, "
        "level TEXT, model_version TEXT, evidence TEXT)",
        f"CREATE TABLE IF NOT EXISTS incident_actions (id {pk}, case_id BIGINT, user_pseudonym TEXT, ts {ts}, mode TEXT, "
        f"action TEXT, status TEXT, reason TEXT, conditions TEXT, reversible INTEGER, expires_at {ts}, resolved_at {ts}, "
        "idempotency_key TEXT UNIQUE)",
        f"CREATE TABLE IF NOT EXISTS adapter_calls (id {pk}, ts {ts}, user_pseudonym TEXT, action TEXT, "
        "idempotency_key TEXT, reversible INTEGER, result TEXT)",
        f"CREATE TABLE IF NOT EXISTS appeals (id {pk}, case_id BIGINT, action_id BIGINT, user_pseudonym TEXT, ts {ts}, "
        f"reason TEXT, status TEXT, reviewer TEXT, decided_at {ts}, decision_note TEXT)",
        f"CREATE TABLE IF NOT EXISTS feedback_labels (id {pk}, case_id BIGINT, analyst TEXT, label TEXT, note TEXT, ts {ts})",
        f"CREATE TABLE IF NOT EXISTS suppressions (id {pk}, user_pseudonym TEXT, rule_id INTEGER, start_ts {ts}, "
        f"end_ts {ts}, case_id BIGINT)",
        f"CREATE TABLE IF NOT EXISTS model_registry (id {pk}, version TEXT, seed INTEGER, params TEXT, train_start TEXT, "
        "train_end TEXT, registered_at TEXT)",
        f"CREATE TABLE IF NOT EXISTS audit_log (id {pk}, ts_system {ts}, ts_event {ts}, actor TEXT, role TEXT, action TEXT, "
        "target TEXT, details TEXT, prev_hash TEXT, hash TEXT)",
        "CREATE TABLE IF NOT EXISTS policy_state (key TEXT PRIMARY KEY, value TEXT)",
        f"CREATE TABLE IF NOT EXISTS watchlist (user_pseudonym TEXT, ts {ts}, surge_day {ts}, visits INTEGER, "
        "usual DOUBLE PRECISION, usb_days INTEGER)",
        "CREATE TABLE IF NOT EXISTS replay_state (key TEXT PRIMARY KEY, value TEXT)",
        f"CREATE TABLE IF NOT EXISTS user_risk_daily (user_pseudonym TEXT, day {ts}, max_risk DOUBLE PRECISION, max_q DOUBLE PRECISION, "
        "max_b DOUBLE PRECISION, max_a DOUBLE PRECISION, PRIMARY KEY (user_pseudonym, day))",
        f"CREATE TABLE IF NOT EXISTS case_risk_hourly (case_id BIGINT, ts {ts}, risk DOUBLE PRECISION, q DOUBLE PRECISION, "
        "b DOUBLE PRECISION, a DOUBLE PRECISION, d DOUBLE PRECISION, k INTEGER, PRIMARY KEY (case_id, ts))",
        f"CREATE TABLE IF NOT EXISTS case_evidence (case_id BIGINT, ts {ts}, rule_id INTEGER, n INTEGER, points DOUBLE PRECISION, "
        "points_undamped DOUBLE PRECISION, chronic_days INTEGER)",
        f"CREATE TABLE IF NOT EXISTS alert_cards (case_id BIGINT PRIMARY KEY, ts {ts}, card TEXT)",
        "CREATE TABLE IF NOT EXISTS baseline_summary (case_id BIGINT, feature TEXT, actual DOUBLE PRECISION, "
        "personal_median DOUBLE PRECISION, peer_median DOUBLE PRECISION, times_personal DOUBLE PRECISION, shap DOUBLE PRECISION)",
        "CREATE TABLE IF NOT EXISTS profile_ldap (user_pseudonym TEXT, snapshot TEXT, role TEXT, department TEXT, "
        "functional_unit TEXT, team TEXT, supervisor_pseudonym TEXT, PRIMARY KEY (user_pseudonym, snapshot))",
        "CREATE TABLE IF NOT EXISTS profile_pc_month (user_pseudonym TEXT, month TEXT, pc_pseudonym TEXT, logon_days INTEGER, "
        "PRIMARY KEY (user_pseudonym, month, pc_pseudonym))",
        "CREATE TABLE IF NOT EXISTS profile_activity_month (user_pseudonym TEXT, month TEXT, logons INTEGER, usb INTEGER, "
        "files INTEGER, ext_email INTEGER, web INTEGER, pcs INTEGER, PRIMARY KEY (user_pseudonym, month))",
        "CREATE INDEX IF NOT EXISTS ix_pcm_pc ON profile_pc_month (pc_pseudonym)",
        "CREATE INDEX IF NOT EXISTS ix_cev_case ON case_evidence (case_id)",
        "CREATE INDEX IF NOT EXISTS ix_cases_user ON cases (user_pseudonym, status)",
        "CREATE INDEX IF NOT EXISTS ix_actions_case ON incident_actions (case_id)",
        "CREATE INDEX IF NOT EXISTS ix_supp_user ON suppressions (user_pseudonym, end_ts)",
    ]
    return s


def schema_sql() -> str:
    return ";\n".join(statements("pg")) + ";\n"
