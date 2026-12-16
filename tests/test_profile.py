from test_api import H, client  # noqa: F401  (fixture)


def test_profile_uses_only_months_before_the_cursor(client):  # noqa: F811
    c, repo = client
    for u in ("u1", "u2", "u3"):
        for snap in ("2010-12", "2011-01", "2011-02"):
            repo.x("INSERT INTO profile_ldap VALUES (%s,%s,%s,'Sales','FU','T1',NULL)",
                   (u, snap, "Lead" if snap == "2011-02" else "Clerk"))
    for u, month, usb in (("u1", "2011-01", 9), ("u2", "2011-01", 1), ("u3", "2011-01", 3), ("u1", "2011-02", 99)):
        repo.x("INSERT INTO profile_activity_month VALUES (%s,%s,0,%s,0,0,0,1)", (u, month, usb))
    repo.x("INSERT INTO profile_pc_month VALUES ('u1','2011-01','pcA',5)")
    repo.x("INSERT INTO profile_pc_month VALUES ('u1','2011-02','pcLATER',1)")
    repo.set_replay("last_event_time", "2011-03-01 00:00:00")
    repo.set_replay("demo_start", "2011-01-01 00:00:00")
    c.post("/replay/seek", json={"to": "2011-02-10 00:00:00"})
    repo.x("UPDATE cases SET status = 'closed', closed_at = '2011-02-20 00:00:00'")
    p = c.get("/users/u1/profile", headers=H("analyst")).json()
    assert p["cases"][0]["status"] == "open"            # closed only after the cursor
    assert p["identity"]["snapshot"] == "2011-01" and p["identity"]["role"] == "Clerk"
    usb = next(r for r in p["activity"]["rows"] if r["label"] == "USB takma")
    assert (p["activity"]["month"], usb["user"], usb["group_median"]) == ("2011-01", 9, 2)
    assert [x["pc"] for x in p["pcs"]] == ["pcA"] and len(p["cases"]) == 1
    assert c.get("/users/nobody/profile", headers=H("analyst")).json()["identity"] is None
    assert c.get("/users/u1/profile", headers=H("anonymous")).status_code == 403
