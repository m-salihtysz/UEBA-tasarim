"""Readable activity timeline of a case: one day at a time, routine traffic grouped per hour."""
import json
from collections import Counter
from datetime import datetime, timedelta

from ueba.policy.repo import SqlRepo, _dt

LEAD = timedelta(hours=48)
# which events a rule's evidence points at: rule id -> (channel, predicate on the event)
RULE_EVENT = {
    1: ("logon", lambda e, d: e["event_type"] == "Logon"), 2: ("logon", lambda e, d: e["event_type"] == "Logon"),
    3: ("logon", lambda e, d: e["event_type"] == "Logon"), 4: ("device", lambda e, d: e["event_type"] == "Connect"),
    5: ("file", lambda e, d: True), 6: ("http", lambda e, d: d.get("signal") and d.get("new_domain")),
    7: ("email", lambda e, d: _external(d)), 9: ("email", lambda e, d: _external(d)),
}
EXT_CLASS = {"document": "belge", "archive": "arşiv", "exe": "çalıştırılabilir", "other": "diğer"}
CATEGORY = {"cloud_file_sharing": "bulut/dosya paylaşımı", "image_hosting": "görüntü barındırma",
            "remote_access": "uzaktan erişim", "leak_site": "sızdırma sitesi", "keylogger_tools": "keylogger aracı",
            "torrent_piracy": "torrent/korsan", "job_search": "iş arama"}


def _external(d: dict) -> list[str]:
    return sorted({a[2:] for k in ("to", "cc", "bcc") for a in d.get(k, []) if a.startswith("d:")})


def _bucket(ts: datetime) -> datetime:
    floor = ts.replace(minute=0, second=0, microsecond=0)
    return floor if ts == floor else floor + timedelta(hours=1)


def _pc(x: str) -> str:
    return "PC-" + (x or "?")[:6]


def timeline(repo: SqlRepo, case: dict, until: datetime | None, day: str | None) -> dict:
    end = _dt(case["last_signal_at"])
    if until is not None:
        end = min(end, until)                                  # nothing after the replay cursor
    span = (case["user_pseudonym"], repo._ts(_dt(case["opened_at"]) - LEAD), repo._ts(end))
    where = "user_pseudonym = %s AND ts BETWEEN %s AND %s"
    fired: dict = {}
    for r in repo.q("SELECT ts, rule_id FROM case_evidence WHERE case_id = %s", (case["id"],)):
        if _dt(r["ts"]) <= end:
            fired.setdefault(_dt(r["ts"]), set()).add(r["rule_id"])
    counts = Counter(str(r["ts"])[:10] for r in repo.q(f"SELECT ts FROM events WHERE {where}", span))
    days = [{"day": d, "events": n, "rules": sorted({x for h, s in fired.items() if str(h)[:10] == d for x in s})}
            for d, n in sorted(counts.items())]
    if not days:
        return {"days": [], "day": None, "rows": []}
    if day not in counts:                                      # default: the first day with most distinct rules
        day = max(days, key=lambda x: len(x["rules"]))["day"]
    lo = datetime.fromisoformat(day)
    events = repo.q(f"SELECT * FROM events WHERE {where} AND ts >= %s AND ts < %s ORDER BY ts, id",
                    (*span, repo._ts(lo), repo._ts(lo + timedelta(days=1))))
    rows, groups = [], {}
    for e in events:
        ts, d, ch = _dt(e["ts"]), json.loads(e["details"]), e["channel"]
        rules = sorted(r for r in fired.get(_bucket(ts), ()) if RULE_EVENT[r][0] == ch and RULE_EVENT[r][1](e, d))
        row = {"ts": ts.isoformat(sep=" "), "channel": ch, "pc": _pc(e["pc_pseudonym"]), "rules": rules, "note": ""}
        if ch == "logon":
            row["text"] = "Oturum açtı" if e["event_type"] == "Logon" else "Oturumu kapattı"
            row["note"] = "Bu bilgisayarı ilk kez kullanıyor" if d.get("first_pc") else ""
        elif ch == "device":
            row["text"] = "USB cihaz taktı" if e["event_type"] == "Connect" else "USB cihazı çıkardı"
        elif ch == "email" and (ext := _external(d)):
            row["text"] = "Dış adrese e-posta: " + ", ".join(ext[:3]) + (f" +{len(ext) - 3}" if len(ext) > 3 else "")
            row["note"] = f"{(d.get('size') or 0) / 1e6:.2f} MB, {d.get('attachments') or 0} ek"
        elif ch == "http" and (d.get("signal") or rules):
            row["text"] = f"{d['domain']} sitesini ziyaret etti"
            row["note"] = CATEGORY.get(d.get("category"), "") + (" · ilk kez" if d.get("new_domain") else "")
        else:                                                  # routine: one line per hour, channel and PC
            key = (ts.hour, ch, row["pc"])
            g = groups.get(key)
            if g is None:
                g = groups[key] = {**row, "count": 0, "kinds": Counter(), "rules": set()}
                rows.append(g)
            g["count"] += 1
            g["rules"] |= set(rules)
            if ch == "file":
                g["kinds"][EXT_CLASS.get(d.get("ext_class"), "diğer")] += 1
            continue
        rows.append(row)
    for r in rows:
        if "count" in r:
            label = {"file": "dosya USB'ye kopyalandı", "email": "şirket içi e-posta", "http": "web ziyareti"}[r["channel"]]
            r["text"] = f"{r['count']} {label}"
            r["note"] = ", ".join(f"{n} {k}" for k, n in r.pop("kinds").most_common())
            r["rules"] = sorted(r["rules"])
    return {"days": days, "day": day, "rows": rows}
