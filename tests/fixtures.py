"""Synthetic events in the Faz 1 schema, 45 days, 8 users. Deterministic; exercises every feature."""
import json
import random
from datetime import datetime, timedelta

import duckdb

D0 = datetime(2010, 3, 1)


def make_events(days: int = 60, seed: int = 7) -> list[dict]:
    rng = random.Random(seed)
    users = [f"u{i}" for i in range(8)]
    own = {u: f"pc{i}" for i, u in enumerate(users)}
    shared_pc = "pcS"
    ev, n = [], 0

    def add(ts, u, pc, channel, event_type, details=None):
        nonlocal n
        n += 1
        ev.append({"id": f"e{n:06d}", "ts": ts, "user": u, "pc": pc, "channel": channel,
                   "event_type": event_type, "details": details or {}})

    for d in range(days):
        day = D0 + timedelta(days=d)
        for i, u in enumerate(users):
            if day.weekday() >= 5 and rng.random() < 0.8:
                continue
            pc = own[u]
            if d > 40 and i in (1, 2) and rng.random() < 0.5:
                pc = own[users[(i + 3) % 8]]                       # foreign PC (others' usual)
            if rng.random() < 0.15:
                pc = shared_pc                                     # multi-user PC
            t0 = day + timedelta(hours=rng.choice([7, 8, 8, 9]), minutes=rng.randrange(60), seconds=rng.randrange(60))
            if d in (36, 40) and i == 3:
                t0 = day + timedelta(hours=2, minutes=13)          # off-hours
            add(t0, u, pc, "logon", "Logon")
            if d > 35 and i == 4:                                  # concurrent second PC
                add(t0 + timedelta(minutes=20), u, own[users[5]], "logon", "Logon")
            for k in range(rng.randrange(3, 9)):
                dom = f"site{rng.randrange(0, 12 + d // 3)}.com"
                add(t0 + timedelta(minutes=10 * k + 1, seconds=k), u, pc, "http", "visit",
                    {"domain": dom, "ext_class": "other"})
            if rng.random() < 0.5:
                ext = [f"d:ext{rng.randrange(0, 4 + d // 5)}.com"]
                to = ext + (["u:aaaa"] if rng.random() < 0.5 else [])
                add(t0 + timedelta(hours=1, seconds=rng.randrange(600)), u, pc, "email", "send",
                    {"from": "u:bbbb", "to": to, "cc": [], "bcc": [], "size": rng.randrange(10_000, 3_000_000),
                     "attachments": rng.randrange(0, 3)})
            if i < 4 and rng.random() < 0.6:
                tc = t0 + timedelta(hours=2)
                add(tc, u, pc, "device", "Connect")
                for k in range(rng.randrange(0, 6)):
                    add(tc + timedelta(minutes=k), u, pc, "file", "access", {"ext": "doc"})
                if k == 0 or rng.random() < 0.9:
                    add(tc + timedelta(minutes=30), u, pc, "device", "Disconnect")
            if rng.random() < 0.05:                                # file at the same second as a Connect
                tt = t0 + timedelta(hours=3)
                add(tt, u, pc, "device", "Connect")
                add(tt, u, pc, "file", "access", {"ext": "pdf"})
            if d in (38, 41) and i < 3:
                add(day + timedelta(hours=3, minutes=5 * i), u, pc, "device", "Connect")   # night USB
            if rng.random() < 0.9:
                add(t0 + timedelta(hours=9), u, pc, "logon", "Logoff")
    return ev


def to_duckdb(events: list[dict]):
    con = duckdb.connect(":memory:")
    con.execute("""CREATE TABLE events (id VARCHAR, ts TIMESTAMP, user_pseudonym VARCHAR, pc_pseudonym VARCHAR,
                   event_type VARCHAR, channel VARCHAR, details VARCHAR, month VARCHAR)""")
    con.executemany("INSERT INTO events VALUES (?,?,?,?,?,?,?,?)",
                    [(e["id"], e["ts"], e["user"], e["pc"], e["event_type"], e["channel"],
                      json.dumps(e["details"]), e["ts"].strftime("%Y-%m")) for e in events])
    return con


CATEGORIES = {"site3.com": "cloud_file_sharing", "site6.com": "remote_access", "site5.com": "job_search", "site9.com": "news_tech_media"}
