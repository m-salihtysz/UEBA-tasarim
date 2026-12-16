import { Row, fmt, actionLabel } from "../api";
import { Empty, PanelHead } from "../ui";

const WHAT: Record<string, string> = { disable_account: "Hesap dondurma", require_mfa: "MFA isteği", revoke_sessions: "Oturum kapatma" };
const LEVEL: Record<string, string> = { critical: "kritik", medium: "orta" };
const describe = (e: Row) => {
  if (e.kind === "alert") return `${LEVEL[e.info] ?? e.info} alarm`;
  const [action, status] = String(e.info).split(":");
  return `${WHAT[action] ?? action} · ${actionLabel({ status, reason: e.reason })}`;
};

export function Live({ events, onClear, onOpen }: { events: Row[]; onClear: () => void; onOpen: (id: number, u: string) => void }) {
  return (
    <div className="panel">
      <PanelHead title="Canlı akış">
        <span className="muted small">replay oynarken, en yeni üstte</span>
        <button className="btn ghost" style={{ marginLeft: "auto" }} onClick={onClear} disabled={!events.length}>Temizle</button>
      </PanelHead>
      {events.length === 0 ? <Empty title="Henüz olay yok">Replay ilerledikçe alarmlar ve eylemler burada görünür.</Empty> : (
        <ul className="feed" style={{ maxHeight: 300 }}>{events.map((e, i) => (
          <li key={i}>
            <time>{fmt(e.ts)}</time>
            <span className={"chip " + (e.kind === "alert" ? "high" : "accent")}>{e.kind === "alert" ? "Alarm" : "Eylem"}</span>
            <span><a href="#" onClick={(ev) => { ev.preventDefault(); onOpen(e.case_id, e.user_pseudonym); }}>Vaka #{e.case_id}</a>{" "}
              <code>{e.user_pseudonym}</code> <span className="muted">{describe(e)}{e.risk ? ` · risk ${Number(e.risk).toFixed(1)}` : ""}</span></span>
          </li>))}
        </ul>)}
    </div>
  );
}
