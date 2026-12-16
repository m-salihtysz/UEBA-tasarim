"""Read-only load test of the running demo through nginx, with a real analyst/manager session."""
import http.client
import json
import statistics
import subprocess
import threading
import time
from pathlib import Path

from oturum import sessions

DURATION, LEVELS = 30, (1, 10, 25, 50, 100)
cookie = sessions("yonetici")[0]["yonetici"]


def connect():
    return http.client.HTTPConnection("localhost", 8080, timeout=60)


def get(conn, path):
    conn.request("GET", "/api" + path, headers={"Cookie": cookie})
    r = conn.getresponse()
    return r.status, r.read()


cases = json.loads(get(connect(), "/cases")[1])
case, user = cases[0]["id"], cases[0]["user_pseudonym"]
ENDPOINTS = {"Vaka listesi": "/cases", "Genel bakış": "/overview", "Vaka ayrıntısı": f"/cases/{case}",
             "Olay zaman çizelgesi": f"/cases/{case}/timeline", "Kullanıcı risk eğrisi": f"/users/{user}/risk",
             "İzleme listesi": "/watchlist", "Denetim kaydı": "/audit"}


def pct(values, q):
    return sorted(values)[min(len(values) - 1, int(round(q * (len(values) - 1))))]


def stats(times, errors, seconds):
    ms = [t * 1000 for t in times]
    return {"requests": len(ms), "errors": errors, "rps": len(ms) / seconds, "median_ms": statistics.median(ms),
            "p95_ms": pct(ms, .95), "p99_ms": pct(ms, .99), "max_ms": max(ms)}


def run(paths, users, seconds):
    results, errors, stop = [], [], time.time() + seconds

    def worker(offset):
        conn, i = connect(), offset
        while time.time() < stop:
            name, path = paths[i % len(paths)]
            i += 1
            t = time.perf_counter()
            try:
                status = get(conn, path)[0]
            except Exception as e:
                status, conn = repr(e), connect()
            results.append((name, time.perf_counter() - t))
            if status != 200:
                errors.append((name, status))

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(users)]
    started = time.time()
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return results, errors, time.time() - started


out = {"duration_s": DURATION, "cases": len(cases), "endpoints": {}, "load": {}, "errors": []}
for name, path in ENDPOINTS.items():          # single user, per endpoint
    res, err, secs = run([(name, path)], 1, 6)
    out["endpoints"][name] = {**stats([t for _, t in res], len(err), secs), "kb": len(get(connect(), path)[1]) / 1024}
    print(name, out["endpoints"][name], flush=True)
for users in LEVELS:                           # mixed traffic
    peak = []
    done = threading.Event()

    def sample():
        while not done.is_set():
            text = subprocess.run(["docker", "stats", "--no-stream", "--format", "{{.Name}};{{.CPUPerc}};{{.MemUsage}}",
                                   "tasarm3-api-1", "tasarm3-db-1", "tasarm3-frontend-1"],
                                  capture_output=True, text=True).stdout
            peak.extend(line.split(";") for line in text.splitlines())

    s = threading.Thread(target=sample)
    s.start()
    res, err, secs = run(list(ENDPOINTS.items()), users, DURATION)
    done.set()
    s.join()
    usage = {}
    for name, cpu, mem in peak:
        u = usage.setdefault(name, {"cpu": 0.0, "mem_mb": 0.0})
        value = mem.split("/")[0].strip()
        mb = float(value[:-3]) * (1024 if value.endswith("GiB") else 1)
        u["cpu"], u["mem_mb"] = max(u["cpu"], float(cpu.rstrip("%"))), max(u["mem_mb"], mb)
    out["load"][users] = {**stats([t for _, t in res], len(err), secs), "usage": usage}
    out["errors"] += [f"{users}: {n} {s}" for n, s in err[:5]]
    print(users, out["load"][users], err[:3], flush=True)
    time.sleep(5)
out["health_after"] = get(connect(), "/health")[0]
Path(__file__).with_name("yuk_sonuc.json").write_text(json.dumps(out, ensure_ascii=False, indent=1))
