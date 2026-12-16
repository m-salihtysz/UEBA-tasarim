import json

from test_api import H, client  # noqa: F401  (fixture)


def _add(repo, i, ts, channel, etype, **d):
    repo.x("INSERT INTO events VALUES (%s,%s,%s,%s,%s,%s,%s)", (str(i), ts, "u1", "abcdef123456", etype, channel,
                                                             json.dumps(d)) )


def test_timeline_groups_marks_and_stops_at_the_cursor(client):  # noqa: F811
    c, repo = client                                      # case 1: opened and last signal 2011-02-01 10:00
    _add(repo, 1, "2011-02-01 08:10:00", "logon", "Logon", first_pc=True)
    _add(repo, 2, "2011-02-01 09:05:00", "http", "visit", domain="a.com")
    _add(repo, 3, "2011-02-01 09:06:00", "http", "visit", domain="b.com")
    _add(repo, 4, "2011-02-01 09:30:00", "email", "send", to=["d:x.com"], size=2_000_000, attachments=1)
    _add(repo, 5, "2011-02-01 10:30:00", "device", "Connect")          # after the case's last signal
    repo.x("INSERT INTO case_evidence VALUES (1,'2011-02-01 09:00:00',3,1,16,16,0)")
    repo.commit()
    r = c.get("/cases/1/events", headers=H("analyst")).json()
    assert [x["text"] for x in r["rows"]] == ["Oturum açtı", "2 web ziyareti", "Dış adrese e-posta: x.com"]
    assert r["rows"][0]["rules"] == [3] and r["rows"][0]["note"]
    repo.set_replay("last_event_time", "2011-02-02 00:00:00")
    repo.set_replay("demo_start", "2011-02-01 00:00:00")
    c.post("/replay/seek", json={"to": "2011-02-01 09:00:00"})
    assert [x["text"] for x in c.get("/cases/1/events", headers=H("analyst")).json()["rows"]] == ["Oturum açtı"]
    assert c.get("/cases/1/events", headers=H("anonymous")).status_code == 403
