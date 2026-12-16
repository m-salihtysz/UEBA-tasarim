from test_api import H, client  # noqa: F401  (fixture)


def test_overview_counts_only_what_had_happened(client):  # noqa: F811
    c, repo = client                                   # case 1 opened 2011-02-01 10:00 with a critical alert
    for user, day, risk in (("u1", "2011-01-31", 55), ("u2", "2011-01-31", 80), ("u3", "2011-02-05", 99)):
        repo.x("INSERT INTO user_risk_daily VALUES (%s,%s,%s,0,0,0)", (user, day + " 00:00:00", risk))
    repo.x("INSERT INTO case_evidence VALUES (1,'2011-02-01 09:00:00',4,1,10,10,0)")
    repo.x("UPDATE cases SET closed_at = '2011-02-20 00:00:00', status = 'closed'")
    repo.set_replay("last_event_time", "2011-03-01 00:00:00")
    repo.set_replay("demo_start", "2011-01-01 00:00:00")
    c.post("/replay/seek", json={"to": "2011-02-01 12:00:00"})
    o = c.get("/overview", headers=H("analyst")).json()
    assert o["stats"] == {"open": 1, "open_critical": 1, "new_week": 1, "above_medium": 2, "risk_day": "2011-01-31"}
    assert [t["user"] for t in o["top"]] == ["u2", "u1"] and o["rules"] == [{"rule": 4, "count": 1}]
    c.post("/replay/seek", json={"to": "2011-01-15 00:00:00"})
    before = c.get("/overview", headers=H("analyst")).json()
    assert before["stats"]["open"] == 0 and before["top"] == [] and before["rules"] == []
    assert c.get("/overview", headers=H("anonymous")).status_code == 403


def test_case_list_and_detail_do_not_show_the_future(client):  # noqa: F811
    c, repo = client                                   # case 1 opened 02-01 10:00
    for ts, risk in (("2011-02-01 10:00:00", 61), ("2011-02-03 10:00:00", 97)):
        repo.x("INSERT INTO case_risk_hourly VALUES (1,%s,%s,0,0,0,0,0)", (ts, risk))
    repo.x("UPDATE cases SET status='closed', closed_at='2011-02-09 00:00:00', last_signal_at='2011-02-03 10:00:00', max_risk=97")
    repo.set_replay("last_event_time", "2011-03-01 00:00:00")
    repo.set_replay("demo_start", "2011-01-01 00:00:00")
    c.post("/replay/seek", json={"to": "2011-02-02 00:00:00"})
    row = c.get("/cases?as_of=cursor", headers=H("analyst")).json()[0]
    assert (row["status"], row["max_risk"], row["closed_at"]) == ("open", 61, None)
    detail = c.get("/cases/1", headers=H("analyst")).json()
    assert detail["case"]["max_risk"] == 61
    assert [x["risk"] for x in c.get("/cases/1/timeline", headers=H("analyst")).json()["risk"]] == [61]
    c.post("/replay/seek", json={"to": "2011-02-20 00:00:00"})
    row = c.get("/cases?as_of=cursor", headers=H("analyst")).json()[0]
    assert (row["status"], row["max_risk"]) == ("closed", 97)
