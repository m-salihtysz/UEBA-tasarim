import { useCallback, useEffect, useRef, useState } from "react";
import { api, session, can, Row, fmt, ROLE_LABEL } from "./api";
import { Icon, NotifyCtx } from "./ui";

type Notif = { key: string; case_id: number; user: string; ts: string; kind: "approval" | "critical"; risk: number | null; read: boolean };
import { Queue } from "./views/Queue";
import { CaseDetail } from "./views/CaseDetail";
import { UserRisk } from "./views/UserRisk";
import { Appeals } from "./views/Appeals";
import { Watchlist } from "./views/Watchlist";
import { Audit } from "./views/Audit";
import { Overview } from "./views/Overview";

type Page = "overview" | "cases" | "case" | "user" | "watch" | "appeals" | "audit";
const NAV: { page: Page; label: string; icon: string; sub: string }[] = [
  { page: "overview", label: "Genel bakış", icon: "shield", sub: "Şu an durum ne, önce kime bakmalı" },
  { page: "cases", label: "Vakalar", icon: "cases", sub: "Açık vakalar üstte, risk sırasına göre" },
  { page: "user", label: "Kullanıcı profili", icon: "user", sub: "Kim, neyi normalde yapar, geçmişi ne" },
  { page: "watch", label: "İzleme listesi", icon: "list", sub: "Ayrılma riski: risk puanından ayrı, yalnızca bilgi" },
  { page: "appeals", label: "İtirazlar", icon: "appeal", sub: "Engellenen kullanıcıların itirazları" },
  { page: "audit", label: "Denetim izi", icon: "audit", sub: "Değiştirilemez işlem kaydı" },
];
// which pages a role works with; the API enforces the matching permissions
const NEEDS: Partial<Record<Page, string>> = { audit: "read_audit" };
const allowed = (p: Page) => !NEEDS[p] || can(NEEDS[p]!);
const SPEEDS = ["1x", "10x", "50x", "max"];
const ROLES = ["analyst", "auditor", "admin"];
const ROLE_INFO: Record<string, string> = {
  analyst: "Vakaları inceler ve müdahale eder.",
  auditor: "Yalnızca okur; denetim izini inceler.",
  admin: "Otomatik önlemler, itiraz kararı, dondurma onayı.",
};

export function App() {
  const [page, setPage] = useState<Page>(session.role === "auditor" ? "audit" : "overview");
  const [clock, setClock] = useState<Row | null>(null);
  const [mode, setMode] = useState<Row | null>(null);
  const [blast, setBlast] = useState<Row | null>(null);
  const [cases, setCases] = useState<Row[]>([]);
  const [casesErr, setCasesErr] = useState("");
  const [caseId, setCaseId] = useState<number | null>(null);
  const [user, setUser] = useState("");
  const [role, setRole] = useState(session.role);
  const [speed, setSpeed] = useState("10x");
  const [events, setEvents] = useState<Row[]>([]);
  const [toast, setToast] = useState<{ text: string; kind: string; open?: { id: number; user: string } } | null>(null);
  const [notifs, setNotifs] = useState<Notif[]>([]);
  const [bell, setBell] = useState(false);
  const lastPop = useRef(0);
  const seenReviews = useRef(new Set<string>());
  const [waiting, setWaiting] = useState(0);
  const timer = useRef<number>();

  const notify = useCallback((text: string, kind: "ok" | "error" = "ok", open?: { id: number; user: string }) => {
    setToast({ text, kind, open });
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => setToast(null), 4000);
  }, []);

  const refresh = useCallback(async () => {
    try {
      setClock(await api("/replay/clock"));
      setMode(await api("/policy/mode"));
      setBlast(await api("/policy/blast-radius"));
    } catch { /* api not ready yet */ }
    try {
      // the system froze an account: tell whoever is on screen
      const reviews = await api<Row[]>("/reviews");
      setWaiting(reviews.length);
      for (const r of can("operate") ? reviews : []) {
        const key = `${r.case_id}:auto:${r.ts}`;
        if (seenReviews.current.has(key)) continue;
        seenReviews.current.add(key);
        setNotifs((old) => [{ key, case_id: r.case_id, user: r.user_pseudonym, ts: r.ts, kind: "approval" as const, risk: null, read: false }, ...old].slice(0, 50));
        notify(`Sistem bir hesabı geçici dondurdu: vaka #${r.case_id}`, "error", { id: r.case_id, user: r.user_pseudonym });
      }
    } catch { /* shown by the next poll */ }
    try { setCases(await api<Row[]>("/cases?as_of=cursor")); setCasesErr(""); }
    catch (e: any) { setCases([]); setCasesErr(String(e.message)); }
  }, []);

  useEffect(() => { refresh(); }, [role, refresh]);
  // rewinding the replay drops what was collected "after" the new time
  const seenTime = useRef("");
  useEffect(() => {
    const t: string = clock?.event_time ?? "";
    if (t && seenTime.current && t < seenTime.current) { setEvents([]); setNotifs([]); seenReviews.current.clear(); }
    if (t) seenTime.current = t;
  }, [clock?.event_time]);
  useEffect(() => {
    const id = setInterval(refresh, 2000);
    return () => clearInterval(id);
  }, [refresh]);
  useEffect(() => { if (!allowed(page === "case" ? "cases" : page)) setPage("overview"); }, [role, page]);

  useEffect(() => {
    const es = new EventSource("/api/stream");
    const push = (kind: string) => (e: MessageEvent) => {
      const ev = { kind, ...JSON.parse(e.data) };
      setEvents((old) => [ev, ...old].slice(0, 100));
      // only what needs a human: critical alerts (freezes waiting for a manager come from /reviews)
      if (kind !== "alert" || ev.info !== "critical") return;
      const need = "critical" as const;
      const key = `${ev.case_id}:${need}`;
      setNotifs((old) => {
        const i = old.findIndex((n) => n.key === key);
        if (i >= 0) { const c = old.slice(); c[i] = { ...c[i], ts: ev.ts, risk: ev.risk ? Number(ev.risk) : c[i].risk }; return c; }
        const n: Notif = { key, case_id: ev.case_id, user: ev.user_pseudonym, ts: ev.ts, kind: need, risk: ev.risk ? Number(ev.risk) : null, read: false };
        if (Date.now() - lastPop.current > 3000) {
          lastPop.current = Date.now();
          notify(`Kritik alarm: vaka #${n.case_id}${n.risk ? ` (risk ${n.risk.toFixed(1)})` : ""}`,
            "error", { id: n.case_id, user: n.user });
        }
        return [n, ...old].slice(0, 50);
      });
    };
    es.addEventListener("alert", push("alert"));
    es.addEventListener("action", push("action"));
    return () => es.close();
  }, [notify]);

  const ctl = async (path: string, body?: unknown) => {
    try { setClock(await api(path, { method: "POST", body })); } catch (e: any) { notify(e.message, "error"); }
  };
  const openCase = (id: number, u: string) => { setCaseId(id); setUser(u); setPage("case"); setBell(false); setNotifs((o) => o.map((n) => (n.case_id === id ? { ...n, read: true } : n))); setToast(null); };
  const unread = notifs.filter((n) => !n.read).length;
  const openUser = (u: string) => { setUser(u); setPage("user"); };
  const seekPct = (pct: number) => {
    if (!clock) return;
    const a = new Date(clock.start.replace(" ", "T")).getTime(), b = new Date(clock.end.replace(" ", "T")).getTime();
    ctl("/replay/seek", { to: new Date(a + ((b - a) * pct) / 100).toISOString().slice(0, 19).replace("T", " ") });
  };
  const pct = clock
    ? ((new Date(clock.event_time.replace(" ", "T")).getTime() - new Date(clock.start.replace(" ", "T")).getTime()) /
        (new Date(clock.end.replace(" ", "T")).getTime() - new Date(clock.start.replace(" ", "T")).getTime())) * 100
    : 0;

  const nav = NAV.filter((n) => allowed(n.page))
    .sort((a, b) => (role === "auditor" ? Number(b.page === "audit") - Number(a.page === "audit") : 0));
  const active = page === "case" ? "cases" : page;
  const cur = page === "case" ? { label: `Vaka #${caseId}`, sub: "Vaka ayrıntısı" } : NAV.find((n) => n.page === page)!;
  const openCount = cases.filter((c) => c.status === "open").length;

  return (
    <NotifyCtx.Provider value={notify}>
      <div className="shell">
        <aside className="side">
          <div className="brand">
            <span className="logo"><Icon name="shield" size={18} /></span>
            <span><b>Sezgi</b><small>İç tehdit tespit ve müdahale</small></span>
          </div>
          <nav className="nav">
            <span className="nav-label">Çalışma alanı</span>
            {nav.map((n) => (
              <button key={n.page} className={n.page === active ? "on" : ""} onClick={() => setPage(n.page)}>
                <Icon name={n.icon} />{n.label}
                {n.page === "cases" && openCount > 0 && <span className="count">{openCount}</span>}
              </button>))}
          </nav>
          <div className="side-foot">
            {session.auth ? (<>
              <div className="who"><b>{session.name || session.actor}</b>{ROLE_LABEL[role]}</div>
              <span className="hint">{ROLE_INFO[role]}</span>
              <a className="btn" style={{ textDecoration: "none", justifyContent: "center" }} href="/api/auth/logout">Çıkış yap</a></>) : (<>
              <label htmlFor="role">Rol (giriş kapalı)</label>
              <select id="role" value={role} onChange={(e) => { session.role = e.target.value; setRole(e.target.value); }}>
                {ROLES.map((r) => <option key={r} value={r}>{ROLE_LABEL[r]}</option>)}</select>
              <span className="hint">{ROLE_INFO[role]}</span></>)}
          </div>
        </aside>

        <div className="content">
          <header className="topbar">
            <div><h1>{cur.label}</h1><div className="sub">{cur.sub}</div></div>
            <span className="spacer" />
            {can("operate") && <div className="bellwrap">
              <button className="iconbtn" title="Bildirimler" onClick={() => setBell((b) => !b)}>
                <Icon name="bell" size={17} />{unread > 0 && <span className="badge-dot">{unread > 99 ? "99+" : unread}</span>}</button>
              {bell && (
                <div className="bellmenu" role="dialog" aria-label="Bildirimler">
                  <div className="bellhead"><b>Karar bekleyenler</b>
                    <button className="btn ghost" disabled={!unread} onClick={() => setNotifs((o) => o.map((n) => ({ ...n, read: true })))}>Tümünü okundu say</button></div>
                  {notifs.length === 0 ? <div className="empty small">Yeni uyarı yok. Replay çalışırken kritik alarmlar ve sistemin dondurduğu hesaplar burada görünür.</div> : (
                    <ul>{notifs.map((n) => (
                      <li key={n.key} className={n.read ? "" : "unread"} onClick={() => openCase(n.case_id, n.user)}>
                        <span className={"chip " + (n.kind === "approval" ? "high" : "crit")}>{n.kind === "approval" ? "Onay bekliyor" : "Kritik"}</span>
                        <span><b>Vaka #{n.case_id}</b> <code>{n.user}</code><br />
                          <span className="muted small">{fmt(n.ts)}{n.risk ? ` · risk ${n.risk.toFixed(1)}` : ""}</span></span>
                      </li>))}</ul>)}
                </div>)}
            </div>}
            {mode?.kill_switch && <span className="chip crit">Otomatik önlemler durduruldu</span>}
            <span className="chip" title="Engellenmiş hesap sayısı / toplam kullanıcı">
              Engellenen hesap: {blast?.blocked_accounts ?? 0} / {blast?.total_users ?? "—"}</span>
          </header>

          <div className="replay">
            {can("operate") ? (<>
            <button className="iconbtn primary" title={clock?.running ? "Duraklat" : "Başlat / sürdür"}
              onClick={() => (clock?.running ? ctl("/replay/pause") : ctl("/replay/resume", { speed }))}>
              <Icon name={clock?.running ? "pause" : "play"} size={16} /></button>
            <button className="iconbtn" title="Baştan başlat" onClick={() => ctl("/replay/start", { speed })}><Icon name="restart" size={16} /></button>
            <div className="seg" role="group" aria-label="hız">
              {SPEEDS.map((s) => (
                <button key={s} className={speed === s ? "on" : ""}
                  onClick={() => { setSpeed(s); if (clock?.running) ctl("/replay/resume", { speed: s }); }}>{s}</button>))}
            </div>
            <input type="range" min={0} max={100} step={0.5} value={pct} onChange={(e) => seekPct(Number(e.target.value))} aria-label="tarihe atla" />
            </>) : <span className="muted small">Kayıtlı veri · zamanı SOC ekibi yönetir</span>}
            <div className="clock"><b>{fmt(clock?.event_time)}</b><small>olay saati · sistem {fmt(clock?.system_time)}</small></div>
          </div>

          <main key={role}>
            {page === "overview" && <Overview events={events} onClear={() => setEvents([])} onUser={openUser} onCases={() => setPage("cases")} onOpen={openCase} stopped={!!mode?.kill_switch} onChange={refresh} />}
            {page === "cases" && <Queue cases={cases} err={casesErr} waiting={waiting} onOpen={openCase} />}
            {page === "case" && <CaseDetail id={caseId} onUser={openUser} onBack={() => setPage("cases")} onChange={refresh} />}
            {page === "user" && <UserRisk user={user} setUser={setUser} cases={cases} onOpen={openCase} />}
            {page === "watch" && <Watchlist at={clock?.event_time} onUser={openUser} />}
            {page === "appeals" && <Appeals onOpen={openCase} />}
            {page === "audit" && <Audit onOpen={(id) => openCase(id, "")} />}
          </main>
        </div>
        {toast && <div className={"toast " + (toast.kind === "error" ? "error" : "") + (toast.open ? " click" : "")} role="status"
          onClick={() => toast.open && openCase(toast.open.id, toast.open.user)}>{toast.text}{toast.open && <u> · İncele</u>}</div>}
      </div>
    </NotifyCtx.Provider>
  );
}
