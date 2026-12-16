import { useEffect, useState } from "react";
import { api, Row, fmt, ROLE_LABEL } from "../api";
import { Empty, PanelHead } from "../ui";

const ACTION: Record<string, string> = {
  login: "Giriş yaptı", logout: "Çıkış yaptı", case_opened: "Vaka açıldı", case_closed: "Vaka kapandı",
  create_account: "Portal hesabı oluşturdu", require_mfa: "MFA istendi", disable_account: "Hesabı dondurdu",
  revoke_sessions: "Oturumları sonlandırdı", restore_account: "Hesabı yeniden açtı", approve: "Engellemeyi onayladı",
  reject: "Engellemeyi reddetti", approval_expired: "Onay süresi doldu", approve_refused_kill_switch: "Onay, acil durdurma nedeniyle reddedildi",
  feedback: "Geri bildirim verdi", appeal_submitted: "İtiraz kaydetti", appeal_overturn: "İtirazı kabul etti",
  appeal_uphold: "İtirazı reddetti", set_mode: "Modu değiştirdi", confirm_freeze: "Sistemin dondurmasını onayladı", kill_switch: "Acil durdurmayı değiştirdi",
};
const who = (r: string) => ROLE_LABEL[r] ?? (r === "system" ? "Sistem" : r);

export function Audit({ onOpen }: { onOpen: (id: number) => void }) {
  const [data, setData] = useState<Row | null>(null);
  const [err, setErr] = useState("");
  const [q, setQ] = useState("");
  const [people, setPeople] = useState(true);
  const [logins, setLogins] = useState(false);
  useEffect(() => { api("/audit?limit=1000").then(setData).catch((e) => setErr(String(e.message))); }, []);
  const rows: Row[] = (data?.entries ?? []).filter((e: Row) => (!people || e.role !== "system") && (logins || (e.action !== "login" && e.action !== "logout")) &&
    (!q || [e.actor, who(e.role), ACTION[e.action] ?? e.action, e.target].some((v) => String(v).toLocaleLowerCase("tr").includes(q.toLocaleLowerCase("tr")))));
  return (
    <div className="panel">
      <PanelHead title="Kim, ne zaman, ne yaptı">
        {data && <span className={"chip " + (data.chain_ok ? "ok" : "crit")}>{data.chain_ok ? "Kayıtlar değiştirilmemiş" : "Kayıt zinciri bozuk"}</span>}
        <label className="muted small" style={{ marginLeft: "auto" }}><input type="checkbox" checked={people} onChange={(e) => setPeople(e.target.checked)} /> Yalnızca kişilerin işlemleri</label>
        <label className="muted small"><input type="checkbox" checked={logins} onChange={(e) => setLogins(e.target.checked)} /> Giriş ve çıkışlar</label>
        <input placeholder="Ara: kişi, rol, işlem…" value={q} onChange={(e) => setQ(e.target.value)} />
      </PanelHead>
      {err && <div className="notice warn">{err}</div>}
      {data && rows.length === 0 ? <Empty title="Kayıt yok" /> : (
        <div className="table-wrap"><table>
          <thead><tr><th>#</th><th>Gerçek saat</th><th>Olay saati</th><th>Kişi</th><th>Rol</th><th>İşlem</th><th>Vaka</th><th>Kayıt özeti</th></tr></thead>
          <tbody>{rows.slice(0, 300).map((e) => {
            const id = String(e.target).startsWith("case:") ? Number(String(e.target).slice(5)) : null;
            return (<tr key={e.id}><td>{e.id}</td><td>{fmt(e.ts_system)}</td><td>{fmt(e.ts_event)}</td><td>{e.actor}</td><td>{who(e.role)}</td>
              <td>{ACTION[e.action] ?? e.action}</td>
              <td>{id ? <a href="#" onClick={(ev) => { ev.preventDefault(); onOpen(id); }}>#{id}</a> : "—"}</td>
              <td><code>{String(e.hash).slice(0, 10)}</code></td></tr>);
          })}</tbody>
        </table></div>)}
    </div>
  );
}
