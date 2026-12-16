"""Faz 0 parts that touch the answer key. Only ueba.evaluation may read the key (see tests/test_answers_guard.py)."""
import csv
import json
import random
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

from ueba.common.config import path_of
from ueba.common.duck import connect, write_csv

FMT = "%m/%d/%Y %H:%M:%S"
DATASET = "4.2"


def _p(s: str) -> datetime:
    return datetime.strptime(s.strip(), FMT)


def load_insiders(cfg: dict) -> list[dict]:
    key = path_of(cfg, "answers")
    with open(key / "insiders.csv", newline="") as f:
        rows = [r for r in csv.DictReader(f) if r["dataset"] == DATASET]
    for r in rows:
        r["scenario"] = int(r["scenario"])
        r["start_dt"], r["end_dt"] = _p(r["start"]), _p(r["end"])
        det = key / f"r4.2-{r['scenario']}" / r["details"]
        events = []
        with open(det) as f:
            for line in f:
                parts = line.rstrip("\n").split(",", 3)
                if len(parts) >= 3:
                    events.append((parts[0], parts[1], _p(parts[2])))
        r["events"] = events
        r["attack_start"] = min(e[2] for e in events)
        r["attack_end"] = max(e[2] for e in events)
        r["attack_days"] = sorted({e[2].date() for e in events})
    return rows


def _answers_schema(cfg: dict, out: Path, rows: list[dict]) -> None:
    key = path_of(cfg, "answers")
    with open(key / "insiders.csv", newline="") as f:
        allrows = list(csv.DictReader(f))
    schema = {
        "insiders.csv_columns": list(allrows[0].keys()),
        "rows_total": len(allrows),
        "rows_by_dataset": dict(Counter(r["dataset"] for r in allrows)),
        "rows_4.2": len(rows),
        "detail_files": "one per insider under r4.2-<scenario>/; variable-length rows, first column = event type, "
                        "then id, date, user, ...; interleaved chronologically",
        "detail_event_types": dict(Counter(e[0] for r in rows for e in r["events"])),
    }
    (out / "answers_schema.json").write_text(json.dumps(schema, indent=2))


def period_candidates(rows: list[dict], dmin: date, dmax: date) -> list[dict]:
    cands = {
        "A (10/2/kalan)": (date(2010, 10, 31), date(2010, 12, 31)),
        "B (9/2/kalan)": (date(2010, 9, 30), date(2010, 11, 30)),
        "C (11/2/kalan)": (date(2010, 11, 30), date(2011, 1, 31)),
        "D (8/3/kalan)": (date(2010, 8, 31), date(2010, 11, 30)),
    }
    out = []
    for name, (tr_end, va_end) in cands.items():
        periods = {
            "train": (dmin, tr_end),
            "val": (tr_end + timedelta(days=1), va_end),
            "test": (va_end + timedelta(days=1), dmax),
        }
        rec = {"candidate": name}
        for pn, (a, b) in periods.items():
            rec[f"{pn}_range"] = f"{a}..{b}"
            act = [r for r in rows if any(a <= d <= b for d in r["attack_days"])]
            inside = [r for r in rows if a <= r["attack_start"].date() and r["attack_end"].date() <= b]
            rec[f"{pn}_insiders_active"] = len(act)
            rec[f"{pn}_insiders_fully_inside"] = len(inside)
            rec[f"{pn}_attack_days"] = sum(sum(1 for d in r["attack_days"] if a <= d <= b) for r in rows)
        rec["straddling_boundaries"] = sum(
            1 for r in rows
            if len({("train" if r["attack_start"].date() <= tr_end else "val" if r["attack_start"].date() <= va_end else "test"),
                    ("train" if r["attack_end"].date() <= tr_end else "val" if r["attack_end"].date() <= va_end else "test")}) > 1
        )
        out.append(rec)
    return out


def run_answers_analysis(cfg: dict) -> None:
    out = path_of(cfg, "reports") / "faz0"
    rows = load_insiders(cfg)
    _answers_schema(cfg, out, rows)
    types = sorted({e[0] for r in rows for e in r["events"]})
    cols = ["user", "scenario", "start_csv", "end_csv", "attack_start", "attack_end", "matches_csv",
            "attack_days", "span_days"] + [f"n_{t}" for t in types]
    recs = []
    for r in sorted(rows, key=lambda r: (r["scenario"], r["user"])):
        c = Counter(e[0] for e in r["events"])
        recs.append([r["user"], r["scenario"], r["start"], r["end"], r["attack_start"], r["attack_end"],
                     r["attack_start"] == r["start_dt"] and r["attack_end"] == r["end_dt"],
                     len(r["attack_days"]), (r["attack_end"].date() - r["attack_start"].date()).days + 1]
                    + [c.get(t, 0) for t in types])
    write_csv(out / "insiders_42.csv", cols, recs)
    sc = defaultdict(list)
    for r in rows:
        sc[r["scenario"]].append(r)
    write_csv(out / "scenario_distribution.csv",
              ["scenario", "insiders", "median_span_days", "median_attack_days", "median_events"],
              [(s, len(v), sorted((x["attack_end"] - x["attack_start"]).days + 1 for x in v)[len(v) // 2],
                sorted(len(x["attack_days"]) for x in v)[len(v) // 2],
                sorted(len(x["events"]) for x in v)[len(v) // 2]) for s, v in sorted(sc.items())])
    with open(out / "file_summary.csv") as f:
        summ = {r["file"]: r for r in csv.DictReader(f)}
    dmin = datetime.fromisoformat(summ["logon"]["ts_min"]).date()
    dmax = datetime.fromisoformat(summ["logon"]["ts_max"]).date()
    cands = period_candidates(rows, dmin, dmax)
    write_csv(out / "period_candidates.csv", list(cands[0].keys()), [list(c.values()) for c in cands])
    # monthly distribution of attack starts / days for the proposal
    m = Counter()
    for r in rows:
        for d in r["attack_days"]:
            m[d.strftime("%Y-%m")] += 1
    ms = Counter(r["attack_start"].strftime("%Y-%m") for r in rows)
    me = Counter(r["attack_end"].strftime("%Y-%m") for r in rows)
    write_csv(out / "attack_by_month.csv", ["month", "insider_starts", "insider_ends", "attack_days"],
              [(k, ms.get(k, 0), me.get(k, 0), m.get(k, 0)) for k in sorted(set(m) | set(ms) | set(me))])


def build_sample(cfg: dict, n_users: int = 30, n_insiders: int = 5) -> None:
    """data/sample: ~30 users (5 insiders), full period, raw schema; content fields blanked."""
    raw, key_out = path_of(cfg, "raw"), path_of(cfg, "sample")
    rng = random.Random(cfg["seed"])
    rows = load_insiders(cfg)
    by_sc = defaultdict(list)
    for r in sorted(rows, key=lambda r: r["user"]):
        by_sc[r["scenario"]].append(r["user"])
    picked = [rng.choice(by_sc[s]) for s in sorted(by_sc)][:n_insiders]
    rest = sorted(u for v in by_sc.values() for u in v if u not in picked)
    while len(picked) < n_insiders:
        picked.append(rng.choice(rest)); rest.remove(picked[-1])
    con = connect(cfg)
    ldap_users = sorted({r[0] for r in con.execute(
        f"SELECT DISTINCT user_id FROM read_csv('{raw / 'LDAP' / '*.csv'}', header=true, all_varchar=true)").fetchall()})
    all_insiders = {r["user"] for r in rows}
    normals = rng.sample([u for u in ldap_users if u not in all_insiders], n_users - n_insiders)
    users = sorted(picked + normals)
    ulist = ", ".join(f"'{u}'" for u in users)
    key_out.mkdir(parents=True, exist_ok=True)
    spec = {
        "logon": "id,date,user,pc,activity",
        "device": "id,date,user,pc,activity",
        "file": "id,date,user,pc,filename,content",
        "email": "id,date,user,pc,to,cc,bcc,from,size,attachments,content",
        "http": "id,date,user,pc,url,content",
    }
    for name, cols in spec.items():
        cl = cols.split(",")
        colspec = "{" + ", ".join(f"'{c}': 'VARCHAR'" for c in cl) + "}"
        sel = ", ".join("'' AS content" if c == "content" else f'"{c}"' for c in cl)
        dst = key_out / f"{name}.csv"
        con.execute(
            f"COPY (SELECT {sel} FROM read_csv('{raw / (name + '.csv')}', header=true, columns={colspec}) "
            f"WHERE \"user\" IN ({ulist})) TO '{dst}' (HEADER, DELIMITER ',')"
        )
        print(f"sample/{name}.csv written", flush=True)
    (key_out / "LDAP").mkdir(exist_ok=True)
    for f in sorted((raw / "LDAP").glob("*.csv")):
        con.execute(
            f"COPY (SELECT * FROM read_csv('{f}', header=true, all_varchar=true) WHERE user_id IN ({ulist})) "
            f"TO '{key_out / 'LDAP' / f.name}' (HEADER, DELIMITER ',')"
        )
    isi = set(picked)
    write_csv(path_of(cfg, "reports") / "faz0" / "sample_users.csv", ["user", "is_insider"],
              [(u, u in isi) for u in users])
    print(f"sample users: {len(users)}, insiders: {sorted(isi)}", flush=True)


def _md_table(path: Path, max_rows: int = 40, cols: list[str] | None = None) -> str:
    with open(path, newline="") as f:
        rows = list(csv.reader(f))
    if not rows:
        return "_boş_\n"
    head, body = rows[0], rows[1:]
    idx = [head.index(c) for c in cols] if cols else list(range(len(head)))
    lines = ["| " + " | ".join(head[i] for i in idx) + " |", "|" + "---|" * len(idx)]
    for r in body[:max_rows]:
        lines.append("| " + " | ".join(r[i] for i in idx) + " |")
    if len(body) > max_rows:
        lines.append(f"\n_(toplam {len(body)} satır; ilk {max_rows} gösterildi, tamamı CSV'de)_")
    return "\n".join(lines) + "\n"


def write_report(cfg: dict) -> None:
    out = path_of(cfg, "reports") / "faz0"
    schemas = json.loads((out / "schemas.json").read_text())
    md = ["# Faz 0 — Veri keşfi raporu", "",
          "Üretim: `ueba discover` (DuckDB akış okuma). Ham sayılar `reports/faz0/*.csv` içindedir.", "",
          "## (a) Dosya şemaları ve özet", ""]
    for name, cols in schemas.items():
        md.append(f"- **{name}**: " + ", ".join(f"`{c['column']}` ({c['type']})" for c in cols))
    md += ["", _md_table(out / "file_summary.csv"), "",
           "Tarih biçimi: `MM/DD/YYYY HH:MM:SS` (ayı gün sanma yok: `10/23/2010` örnekleri doğruluyor).", "",
           "LDAP anlık görüntüleri:", "", _md_table(out / "ldap_snapshots.csv"), "",
           "## (c) Cevap anahtarı", "", "```json", (out / "answers_schema.json").read_text(), "```", "",
           "Senaryo dağılımı:", "", _md_table(out / "scenario_distribution.csv"), "",
           "Insider başına attack_start / attack_end (`attack_*` = ayrıntı dosyalarındaki ilk/son olay; "
           "`start_csv/end_csv` = insiders.csv):", "", _md_table(out / "insiders_42.csv", 80), "",
           "## (d) Aylık olay hacmi", ""]
    with open(out / "monthly_volume.csv") as f:
        mv = list(csv.DictReader(f))
    months = sorted({r["month"] for r in mv})
    files = ["logon", "device", "file", "email", "http"]
    tbl = {(r["month"], r["file"]): r["events"] for r in mv}
    md += ["| ay | " + " | ".join(files) + " |", "|" + "---|" * (len(files) + 1)]
    md += [f"| {m} | " + " | ".join(tbl.get((m, fn), "0") for fn in files) + " |" for m in months]
    md += ["", "## (e) LDAP peer grup büyüklükleri", "",
           "Tanım bazında özet (ilk ve son anlık görüntü):", ""]
    with open(out / "ldap_peer_summary.csv") as f:
        ps = list(csv.reader(f))
    snaps = sorted({r[1] for r in ps[1:]})
    sel = [ps[0]] + [r for r in ps[1:] if r[1] in (snaps[0], snaps[-1])]
    md += ["| " + " | ".join(sel[0]) + " |", "|" + "---|" * len(sel[0])]
    md += ["| " + " | ".join(r) + " |" for r in sel[1:]]
    md += ["", "Boyut dilimleri (son anlık görüntü):", ""]
    with open(out / "ldap_peer_size_buckets.csv") as f:
        bs = [r for r in csv.reader(f)]
    md += ["| tanım | dilim | grup | kullanıcı |", "|---|---|---|---|"]
    md += [f"| {r[0]} | {r[2]} | {r[3]} | {r[4]} |" for r in bs[1:] if r[1] == snaps[-1]]
    md += ["", "## (f) Paylaşılan PC'ler", "", "Kullanıcı sayısına göre PC dağılımı (logon):", "",
           _md_table(out / "pc_user_distribution.csv"), "", "Kullanıcı başına PC sayısı:", "",
           _md_table(out / "user_pc_distribution.csv"), "", "Paylaşılan PC'ler (ilk 25):", "",
           _md_table(out / "shared_pcs.csv", 25), "",
           "## (g) http", "", "URL kalıpları:", "", _md_table(out / "http_url_patterns.csv"), "",
           "Uzantılar (ilk 15):", "", _md_table(out / "http_ext.csv", 15), "",
           "Sinyal taşıyabilecek alan adları:", "", _md_table(out / "http_signal_domains.csv", 30), "",
           "En sık 300 alan adı: `reports/faz0/top_domains.csv` (`category` sütunu kullanıcı onayı için boş).", "",
           "E-posta profili:", "", _md_table(out / "email_profile.csv"), "",
           "## (h) Aday dönem bölmeleri", "", _md_table(out / "period_candidates.csv"), "",
           "Saldırının aylara dağılımı:", "", _md_table(out / "attack_by_month.csv"), "",
           "## (i) Örnek dilim", "",
           "`uv run ueba sample` → `data/sample/` (git dışı); kullanıcı listesi `reports/faz0/sample_users.csv`.", ""]
    yorum = path_of(cfg, "reports") / "faz0" / "yorum.md"
    if yorum.exists():
        md += ["", yorum.read_text()]
    (path_of(cfg, "reports") / "faz0_veri_kesfi.md").write_text("\n".join(md))
