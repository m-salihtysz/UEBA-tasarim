"""Basic, non-destructive security checks of the running demo. No request here may change case or account state."""
import http.client
import json
import socket
import subprocess
from pathlib import Path

from oturum import sessions


def call(method, path, cookie=None, headers=None, body=None, port=8080):
    c = http.client.HTTPConnection("localhost", port, timeout=30)
    h = {**(headers or {}), **({"Cookie": cookie} if cookie else {})}
    if body is not None:
        h["Content-Type"] = "application/json"
    c.request(method, ("/api" if port == 8080 else "") + path, json.dumps(body) if body is not None else None, h)
    r = c.getresponse()
    data = r.read() if not path.startswith("/stream") else b""
    c.close()
    return r.status, dict(r.getheaders()), data


rows = []


def check(group, name, expected, got):
    rows.append({"group": group, "test": name, "expected": expected, "got": got, "pass": got == expected})


cookies, flags = sessions("analist", "yonetici", "denetci")
analyst, manager, auditor = cookies["analist"], cookies["yonetici"], cookies["denetci"]
state = json.loads(call("GET", "/policy/mode", manager)[2])
case_id = json.loads(call("GET", "/cases", manager)[2])[0]["id"]
user = json.loads(call("GET", "/cases", manager)[2])[0]["user_pseudonym"]

for path in ["/cases", f"/cases/{case_id}", "/overview", "/audit", "/watchlist", "/reviews", f"/users/{user}/risk",
             "/policy/mode", "/replay/state", "/stream", "/docs", "/openapi.json"]:
    check("Kimlik doğrulama", f"Oturumsuz GET {path.replace(user, '{kullanıcı}').replace(str(case_id), '{id}')}",
          401, call("GET", path)[0])
check("Kimlik doğrulama", "Oturumsuz hesap dondurma onayı (POST approve)", 401, call("POST", "/cases/999999/approve")[0])
check("Kimlik doğrulama", "Oturumsuz /health (açık uç)", 200, call("GET", "/health")[0])
check("Kimlik doğrulama", "Sahte oturum çerezi", 401, call("GET", "/cases", "ueba_session=forged-value")[0])
check("Kimlik doğrulama", "Sahte X-Role: admin başlığı (çerezsiz)", 401,
      call("GET", "/audit", headers={"X-Role": "admin", "X-Actor": "x"})[0])
check("Yetkilendirme", "Analist, sahte X-Role: admin ile denetim kaydını okuyamaz", 403,
      call("GET", "/audit", analyst, {"X-Role": "admin"})[0])
check("Yetkilendirme", "Analist denetim kaydını okuyamaz", 403, call("GET", "/audit", analyst)[0])
check("Yetkilendirme", "Analist çalışma modunu değiştiremez", 403,
      call("PUT", "/policy/mode", analyst, body={"mode": state["mode"]})[0])
check("Yetkilendirme", "Analist acil durdurma anahtarını kullanamaz", 403,
      call("POST", "/policy/kill-switch", analyst, body={"on": state["kill_switch"]})[0])
check("Yetkilendirme", "Analist itirazı karara bağlayamaz", 403,
      call("POST", "/appeals/999999/review", analyst, body={"decision": "upheld"})[0])
check("Yetkilendirme", "Denetçi denetim kaydını okur", 200, call("GET", "/audit", auditor)[0])
for method, path, body in [("POST", "/cases/999999/approve", None), ("POST", "/cases/999999/reject", {}),
                           ("POST", "/cases/999999/feedback", {"label": "true_positive"}),
                           ("POST", "/cases/999999/account", {"action": "freeze"}),
                           ("POST", "/policy/kill-switch", {"on": state["kill_switch"]})]:
    check("Yetkilendirme", f"Denetçi yazamaz: {method} {path.replace('999999', '{id}')}", 403,
          call(method, path, auditor, body=body)[0])

check("Girdi doğrulama", "SQL enjeksiyonu: durum süzgeci", 200,
      call("GET", "/cases?status=%27%20OR%201%3D1--", analyst)[0])
check("Girdi doğrulama", "SQL enjeksiyonu süzgeci kayıt döndürmez", 0,
      len(json.loads(call("GET", "/cases?status=%27%20OR%201%3D1--", analyst)[2])))
check("Girdi doğrulama", "Sayısal olmayan vaka numarası", 422, call("GET", "/cases/1%20OR%201=1", analyst)[0])
check("Girdi doğrulama", "Olmayan vaka", 404, call("GET", "/cases/999999", analyst)[0])
check("Girdi doğrulama", "Hatalı gövde (kill switch)", 422,
      call("POST", "/policy/kill-switch", manager, body={"on": "maybe"})[0])

check("Oturum", "Oturum çerezi HttpOnly", True, flags["analist"]["httpOnly"])
check("Oturum", "Oturum çerezi SameSite=Lax/Strict", True, flags["analist"]["sameSite"] in ("Lax", "Strict"))
check("Oturum", "Oturum çerezi Secure (yerel HTTP demoda beklenmez)", True, flags["analist"]["secure"])
head = call("GET", "/health")[1]
page = http.client.HTTPConnection("localhost", 8080, timeout=30)
page.request("GET", "/")
resp = page.getresponse()
resp.read()
page_headers = {k.lower(): v for k, v in resp.getheaders()}
for name in ["content-security-policy", "x-frame-options", "x-content-type-options", "referrer-policy"]:
    check("HTTP başlıkları", f"Arayüzde {name}", True, name in page_headers)
check("HTTP başlıkları", "Sunucu sürüm bilgisi gizli", True, "/" not in page_headers.get("server", ""))

ip = subprocess.run(["ipconfig", "getifaddr", "en0"], capture_output=True, text=True).stdout.strip()
for port in (8080, 8000, 8081, 5432):
    s = socket.socket()
    s.settimeout(3)
    closed = s.connect_ex((ip, port)) != 0 if ip else None
    s.close()
    check("Ağ", f"Port {port} yerel ağ adresinden erişilemez", True, closed)

Path(__file__).with_name("guvenlik_sonuc.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1))
for r in rows:
    print("GEÇTİ" if r["pass"] else "KALDI", r["group"], "|", r["test"], "|", r["expected"], r["got"])
print(sum(r["pass"] for r in rows), "/", len(rows))
