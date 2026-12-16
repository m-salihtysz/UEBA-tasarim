from ueba.features.hourly import hourly_event_counts

CUT = "2010-03-03 12:00:00"


def test_past_features_unchanged_when_future_events_change(synthetic_events):
    con = synthetic_events
    before = hourly_event_counts(con, "ev")
    past_before = [r for r in before if str(r[1]) <= CUT]
    assert past_before

    # alter the future: delete some events after CUT and add a burst
    con.execute(f"DELETE FROM ev WHERE ts > TIMESTAMP '{CUT}' AND \"user\" = 'U1'")
    con.execute(
        f"INSERT INTO ev SELECT 'U2', TIMESTAMP '{CUT}' + INTERVAL (i) MINUTE + INTERVAL 1 HOUR "
        f"FROM range(0, 50) t(i)"
    )
    after = hourly_event_counts(con, "ev")
    past_after = [r for r in after if str(r[1]) <= CUT]

    keys_after = {(r[0], r[1]): r[2] for r in past_after}
    for user, hour, n in past_before:
        assert keys_after[(user, hour)] == n


def test_batch_features_ignore_the_future():
    import copy
    from datetime import datetime, timedelta

    from fixtures import CATEGORIES, make_events, to_duckdb
    from ueba.common.config import load_config
    from ueba.features.batch import build_hourly
    from ueba.features.spec import BUCKETS

    cfg = copy.deepcopy(load_config())
    cfg["features"]["shared_pc_min_users"] = 4
    cut = datetime(2010, 4, 5, 12, 0, 0)
    evs = make_events()
    cols = [f"b_{c}" for c in BUCKETS] + [f"f_{c}" for c in BUCKETS] + ["f_pcs"]

    def past(events):
        con = to_duckdb(events)
        build_hourly(con, cfg, categories=CATEGORIES)
        return {(r[0], r[1]): r[2:] for r in
                con.execute(f'SELECT u, h, {", ".join(cols)} FROM hourly WHERE h <= TIMESTAMP \'{cut}\'').fetchall()}

    before = past(evs)
    changed = [e for e in evs if e["ts"] <= cut or e["user"] not in ("u1", "u4")]       # drop two users' future
    for i, e in enumerate(changed):
        if e["ts"] > cut and e["channel"] == "http":
            changed[i] = {**e, "details": {**e["details"], "domain": "evil.example"}}   # rewrite future domains
    changed += [{"id": f"z{i}", "ts": cut + timedelta(hours=1 + i), "user": "u2", "pc": "pc2", "channel": "logon",
                 "event_type": "Logon", "details": {}} for i in range(30)]               # burst after the cut
    after = past(changed)
    assert before == after and len(before) > 1000
