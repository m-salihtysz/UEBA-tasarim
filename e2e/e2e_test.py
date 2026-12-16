"""End-to-end checks of the running demo: real browser, real API, real Keycloak.

Run with `make e2e` while `docker compose up` is running. The checks act on the demo (freeze, appeal, feedback,
replay, kill switch): accounts are reopened at the end, but cases and the audit log keep the records.
`docker compose down -v && docker compose up -d` brings the demo back to its initial state.
"""
import json
import os
import re
import sys
import time
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

BASE = os.environ.get("BASE", "http://localhost:8080")
PASSWORD = os.environ.get("SOC_USER_PASSWORD", "soc-1234")   # compose demo default
OUT = Path(os.environ.get("E2E_OUT", "reports/testler/e2e_sonuc.json"))
START, END = "2011-01-01 00:00:00", "2011-05-17 22:00:00"

rows: list[dict] = []
page_errors: list[str] = []


def check(group: str, name: str, ok, got="") -> None:
    rows.append({"group": group, "test": name, "pass": bool(ok), "got": str(got)[:200]})
    print("GEÇTİ" if ok else "KALDI", "|", group, "|", name, "" if ok else f"| {got}")


def until(fn, seconds: float = 20.0):
    """Polls until fn() is truthy; returns the last value."""
    end = time.time() + seconds
    while True:
        value = fn()
        if value or time.time() > end:
            return value
        time.sleep(0.5)


class Staff:
    """One SOC user with an own browser context."""

    def __init__(self, browser, name: str):
        self.ctx = browser.new_context(viewport={"width": 1400, "height": 900})
        self.page = self.ctx.new_page()
        self.page.on("pageerror", lambda e: page_errors.append(f"{name}: {e}"))
        self.page.on("dialog", lambda d: d.accept())
        self.page.goto(BASE)
        self.page.fill("input[name=username]", name, timeout=60000)
        self.page.fill("input[name=password]", PASSWORD)
        self.page.click("[type=submit]")
        self.page.wait_for_selector("aside nav button", timeout=60000)

    def get(self, path: str):
        return self.ctx.request.get(f"{BASE}/api{path}")

    def post(self, path: str, body: dict | None = None):
        return self.ctx.request.post(f"{BASE}/api{path}", data=body or {})

    def nav(self, label: str) -> None:
        self.page.locator("aside nav button", has_text=label).click()

    def nav_labels(self) -> list[str]:
        return [re.sub(r"\d+$", "", t.strip()).strip() for t in self.page.locator("aside nav button").all_inner_texts()]

    def open_case(self, case: dict) -> None:
        self.nav("Genel bakış")
        self.nav("Vakalar")
        self.page.fill("input[placeholder='Kullanıcı ara…']", case["user_pseudonym"])
        first = self.page.locator("td:first-child", has_text=re.compile(f"^#{case['id']}$"))
        self.page.locator("tbody tr").filter(has=first).click(timeout=20000)
        expect(self.page.get_by_role("heading", name=f"Vaka #{case['id']}", exact=True).last).to_be_visible(timeout=20000)

    def button(self, name: str):
        return self.page.get_by_role("button", name=name, exact=True)


def account(staff: Staff, case: dict) -> dict:
    return staff.get(f"/cases/{case['id']}/account").json()


def portal_login(browser, info: dict) -> str:
    """Signs the watched employee in at the company portal: 'ok', 'second_factor' or 'refused'."""
    ctx = browser.new_context()
    page = ctx.new_page()
    page.goto(info["login_url"])
    page.fill("input[name=username]", info["username"], timeout=60000)
    page.fill("input[name=password]", info["password"])
    page.click("[type=submit]")
    page.wait_for_load_state("networkidle")
    if page.locator("input[name=totp]").count():
        result = "second_factor"
    elif page.locator("input[name=password]").count():      # still on the sign-in form
        result = "refused"
    else:
        result = "ok"
    ctx.close()
    return result


def login_and_roles(browser) -> dict[str, Staff]:
    anonymous = browser.new_context()
    for path in ("/cases", "/audit", "/overview"):
        status = anonymous.request.get(f"{BASE}/api{path}").status
        check("Giriş ve roller", f"Oturumsuz GET {path} reddedilir", status == 401, status)
    anonymous.close()
    staff = {n: Staff(browser, n) for n in ("analist", "yonetici", "yonetici2", "denetci")}
    for name, s in staff.items():
        check("Giriş ve roller", f"{name} Keycloak ile giriş yapar", s.get("/auth/me").status == 200)
    check("Giriş ve roller", "Analist menüsünde denetim izi yok", "Denetim izi" not in staff["analist"].nav_labels())
    check("Giriş ve roller", "Yönetici menüsünde denetim izi var", "Denetim izi" in staff["yonetici"].nav_labels())
    check("Giriş ve roller", "Denetçi ilk olarak denetim izini görür",
          staff["denetci"].nav_labels()[0] == "Denetim izi", staff["denetci"].nav_labels())
    status = staff["analist"].get("/audit").status
    check("Giriş ve roller", "Analist denetim kaydını okuyamaz", status == 403, status)
    return staff


def screens(staff: dict[str, Staff], cases: list[dict]) -> None:
    m, page = staff["yonetici"], staff["yonetici"].page
    m.nav("Genel bakış")
    expect(page.get_by_text("En riskli kişiler")).to_be_visible()
    check("Ekranlar", "Genel bakış iki grafik çizer", until(lambda: page.locator("canvas").count() >= 2))
    m.nav("Vakalar")
    check("Ekranlar", "Vaka listesi dolu", until(lambda: page.locator("tbody tr").count() > 0))
    page.get_by_role("button", name="Açık", exact=True).click()
    shown = page.locator("tbody tr").count()
    check("Ekranlar", "Durum süzgeci yalnızca açık vakaları gösterir",
          page.locator("tbody tr.closed").count() == 0 and shown > 0, shown)
    m.open_case(cases[0])
    for title in ("Risk zaman çizelgesi", "Tetiklenen kurallar", "Neden bu skor?", "Kimlik sistemi (Keycloak)",
                  "Eylem geçmişi"):
        check("Ekranlar", f"Vaka ayrıntısında '{title}' bölümü", until(lambda: page.get_by_text(title).count() > 0))
    page.get_by_role("button", name="Kullanıcı profili").last.click()
    check("Ekranlar", "Kullanıcı profili risk geçmişini ve bilgisayarları gösterir",
          until(lambda: page.get_by_text("Risk geçmişi").count() and page.get_by_text("Kullandığı bilgisayarlar").count()))
    m.nav("İzleme listesi")
    check("Ekranlar", "İzleme listesi dolu", until(lambda: page.locator("tbody tr").count() > 0))
    events = m.get(f"/cases/{cases[0]['id']}/events").json()
    check("Ekranlar", "Olay zaman çizelgesi replay saatinden sonrasını göstermez",
          events and not re.search(r"2011-05-(18|19|2\d|3\d)|2011-0[6-9]", json.dumps(events)))


def manual_actions(browser, staff: dict[str, Staff], case: dict, privileged: dict) -> None:
    a = staff["analist"]
    a.open_case(case)
    until(lambda: account(a, case).get("exists"))
    info = account(a, case)
    check("Müdahale", "Çalışan portala giriş yapabilir", portal_login(browser, info) == "ok")

    a.button("Yeniden doğrulama iste (MFA)").click()
    check("Müdahale", "MFA isteği kimlik sistemine yazılır", until(lambda: account(a, case)["mfa_pending"]))
    got = portal_login(browser, info)
    check("Müdahale", "Portal ikinci faktör kurulumu ister", got == "second_factor", got)

    a.button("Hesabı dondur").click()
    check("Müdahale", "Hesap kimlik sisteminde kapatılır", until(lambda: account(a, case)["enabled"] is False))
    got = portal_login(browser, info)
    check("Müdahale", "Dondurulan hesap portala giremez", got == "refused", got)

    a.button("Hesabı yeniden aç").click()
    check("Müdahale", "Hesap yeniden açılır", until(lambda: account(a, case)["enabled"] is True))
    got = portal_login(browser, info)
    check("Müdahale", "Açılan hesap portala yeniden girer", got == "ok", got)

    status = a.post(f"/cases/{privileged['id']}/account", {"action": "freeze"}).status
    check("Müdahale", "Analist yetkili hesabı donduramaz", status == 403, status)
    status = staff["denetci"].post(f"/cases/{case['id']}/account", {"action": "freeze"}).status
    check("Müdahale", "Denetçi hesap donduramaz", status == 403, status)

    a.button("Gerçek tehdit").click()
    check("Müdahale", "Analist kararı kaydedilir",
          until(lambda: a.get(f"/cases/{case['id']}").json()["feedback"][:1] and
                a.get(f"/cases/{case['id']}").json()["feedback"][0]["label"] == "true_positive"))


def open_appeal(staff: Staff, case: dict) -> dict | None:
    return next((x for x in staff.get("/appeals?status=open").json() if x["case_id"] == case["id"]), None)


def record_appeal(analyst: Staff, case: dict) -> dict:
    analyst.open_case(case)
    analyst.page.fill("input[placeholder='Kullanıcının gerekçesi']", "E2E: yetkili bir iş yapıyordum")
    analyst.button("İtiraz kaydı aç").click()
    return until(lambda: open_appeal(analyst, case))


def appeals(browser, staff: dict[str, Staff], first: dict, second: dict) -> None:
    a, m, m2 = staff["analist"], staff["yonetici"], staff["yonetici2"]
    a.open_case(first)
    a.button("Hesabı dondur").click()
    until(lambda: account(a, first).get("enabled") is False)
    appeal = record_appeal(a, first)
    check("İtiraz", "İtiraz kaydedilir", appeal)
    status = a.post(f"/cases/{first['id']}/account", {"action": "restore"}).status
    check("İtiraz", "Açık itiraz varken hesap doğrudan açılamaz", status == 400, status)
    status = a.post(f"/appeals/{appeal['id']}/review", {"decision": "overturn"}).status
    check("İtiraz", "Analist itirazı karara bağlayamaz", status == 403, status)
    m.nav("İtirazlar")
    m.page.locator("tbody tr", has_text=first["user_pseudonym"]).get_by_role("button", name="Kabul et").click()
    check("İtiraz", "Yönetici itirazı kabul edince hesap açılır",
          until(lambda: account(a, first)["enabled"] is True))

    m.open_case(second)
    until(lambda: account(m, second).get("exists"))
    m.button("Hesabı dondur").click()
    until(lambda: account(m, second).get("enabled") is False)
    appeal = record_appeal(a, second)
    check("İtiraz", "İkinci itiraz kaydedilir", appeal)
    status = m.post(f"/appeals/{appeal['id']}/review", {"decision": "uphold"}).status
    check("İtiraz", "Engeli uygulayan yönetici kendi itirazını karara bağlayamaz", status == 403, status)
    m2.nav("İtirazlar")
    m2.page.locator("tbody tr", has_text=second["user_pseudonym"]).get_by_role("button", name="Reddet").click()
    check("İtiraz", "İkinci yönetici itirazı reddeder", until(lambda: open_appeal(m2, second) is None))
    check("İtiraz", "Reddedilen itirazda hesap kapalı kalır", account(a, second)["enabled"] is False)
    m.open_case(second)
    m.button("Hesabı yeniden aç").click()
    check("İtiraz", "Yönetici sonradan hesabı açabilir", until(lambda: account(a, second)["enabled"] is True))


def system_actions(staff: Staff) -> int:
    entries = staff.get("/audit?limit=2000").json()["entries"]
    return sum(1 for e in entries if e["actor"] == "sistem")


def play(staff: Staff, seconds: float) -> None:
    staff.post("/replay/pause")
    staff.post("/replay/seek", {"to": START})
    staff.post("/replay/resume", {"speed": "10x"})
    time.sleep(seconds)
    staff.post("/replay/pause")


def automation_and_replay(staff: dict[str, Staff], fresh: bool) -> None:
    m, page = staff["yonetici"], staff["yonetici"].page
    m.post("/replay/seek", {"to": START})
    before = m.get("/replay/clock").json()["event_time"]
    page.locator("button[title='Başlat / sürdür']").click()
    check("Replay", "Oynat düğmesi olay saatini ilerletir",
          until(lambda: m.get("/replay/clock").json()["event_time"] > before))
    page.locator("button[title='Duraklat']").click()
    check("Replay", "Duraklat düğmesi durdurur", until(lambda: m.get("/replay/clock").json()["running"] is False))

    m.nav("Genel bakış")
    if not fresh:                       # the system acts once per case and day: a played demo has nothing left to do
        print("ATLANDI | Acil durdurma ve otomatik önlem: temiz demo gerekir (docker compose down -v)")
        return
    m.button("Acil durdur").click()
    check("Acil durdurma", "Düğme otomatik önlemleri durdurur", until(lambda: m.get("/policy/mode").json()["kill_switch"]))
    count = system_actions(m)
    play(m, 12)
    check("Acil durdurma", "Durdurulmuşken sistem önlem almaz", system_actions(m) == count, system_actions(m) - count)
    m.button("Yeniden aç").click()
    check("Acil durdurma", "Düğme önlemleri yeniden açar",
          until(lambda: not m.get("/policy/mode").json()["kill_switch"]))
    play(m, 15)
    check("Otomatik önlem", "Kritik riskte sistem kendiliğinden MFA ister", system_actions(m) > count,
          system_actions(m) - count)


def audit(staff: dict[str, Staff]) -> None:
    d = staff["denetci"]
    body = d.get("/audit?limit=2000").json()
    check("Denetim izi", "Zincir bütünlüğü doğrulanır", body["chain_ok"])
    actions = {e["action"] for e in body["entries"]}
    for action in ("login", "require_mfa", "disable_account", "restore_account", "feedback", "appeal_submitted",
                   "appeal_overturn", "appeal_uphold", "kill_switch"):
        check("Denetim izi", f"'{action}' kayda geçmiş", action in actions)
    d.nav("Denetim izi")
    check("Denetim izi", "Denetçi ekranında bütünlük göstergesi",
          until(lambda: d.page.get_by_text("Kayıtlar değiştirilmemiş").count() > 0))


def pick_cases(manager: Staff) -> tuple[list[dict], dict]:
    """Three normal accounts without an active block, and one privileged account."""
    free, privileged, users = [], None, set()
    for c in manager.get("/cases").json():
        if c["user_pseudonym"] in users:
            continue
        actions = manager.get(f"/cases/{c['id']}").json()["actions"]
        if any(x["action"] == "disable_account" and x["status"] == "applied" for x in actions):
            continue
        users.add(c["user_pseudonym"])
        if c["account_class"] == "normal" and len(free) < 3:
            free.append(c)
        elif c["account_class"] != "normal" and privileged is None:
            privileged = c
        if len(free) == 3 and privileged:
            return free, privileged
    raise SystemExit("not enough cases in the demo data")


def main() -> None:
    with sync_playwright() as p:
        browser = p.chromium.launch()
        staff = login_and_roles(browser)
        m = staff["yonetici"]
        m.post("/replay/pause")
        m.post("/replay/seek", {"to": END})
        m.post("/policy/kill-switch", {"on": False})
        cases, privileged = pick_cases(m)
        fresh = system_actions(m) == 0
        for c in cases:                 # the identity system keeps state of earlier runs: start from open accounts
            m.post(f"/cases/{c['id']}/account", {"action": "restore"})
        steps = [("Ekranlar", lambda: screens(staff, cases)),
                 ("Müdahale", lambda: manual_actions(browser, staff, cases[0], privileged)),
                 ("İtiraz", lambda: appeals(browser, staff, cases[1], cases[2])),
                 ("Replay ve otomatik önlem", lambda: automation_and_replay(staff, fresh)),
                 ("Denetim izi", lambda: audit(staff))]
        try:
            for name, step in steps:
                try:
                    step()
                except Exception as e:                      # one broken flow must not hide the others
                    check(name, "Adım tamamlanır", False, e)
        finally:
            m.post("/replay/pause")
            m.post("/policy/kill-switch", {"on": False})
            for c in cases:                                 # leave no demo account blocked
                m.post(f"/cases/{c['id']}/account", {"action": "restore"})
        check("Arayüz", "Tarayıcıda yakalanmamış hata yok", not page_errors, page_errors)
        staff["analist"].page.get_by_text("Çıkış yap").click()
        check("Giriş ve roller", "Çıkış oturumu kapatır",
              until(lambda: staff["analist"].get("/cases").status == 401))
        browser.close()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(rows, ensure_ascii=False, indent=1))
    passed = sum(r["pass"] for r in rows)
    print(f"{passed} / {len(rows)}")
    sys.exit(0 if passed == len(rows) else 1)


if __name__ == "__main__":
    main()
