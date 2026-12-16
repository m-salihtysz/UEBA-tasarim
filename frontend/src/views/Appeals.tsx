import { useEffect, useState } from "react";
import { api, can, Row, fmt } from "../api";
import { Empty, PanelHead, StatusChip, useNotify } from "../ui";

export function Appeals({ onOpen }: { onOpen: (id: number, u: string) => void }) {
  const [rows, setRows] = useState<Row[]>([]);
  const [err, setErr] = useState("");
  const [note, setNote] = useState("");
  const notify = useNotify();
  const load = () => api<Row[]>("/appeals").then(setRows).catch((e) => setErr(String(e.message)));
  useEffect(() => { load(); }, []);
  const review = async (id: number, decision: "overturn" | "uphold") => {
    try {
      await api(`/appeals/${id}/review`, { method: "POST", body: { decision, note } });
      notify(decision === "overturn" ? "İtiraz kabul edildi, engel kaldırıldı." : "İtiraz reddedildi, engel korundu.");
      setNote(""); load();
    } catch (e: any) { notify(e.message, "error"); }
  };
  const canReview = can("appeal_review");
  return (
    <div className="panel">
      <PanelHead title="İtirazlar">
        <span className="muted small">Yalnızca uygulanmış bir engellemeye itiraz edilebilir.</span>
        {canReview && <input style={{ marginLeft: "auto", minWidth: 260 }} placeholder="İnceleme notu (isteğe bağlı)" value={note} onChange={(e) => setNote(e.target.value)} />}
      </PanelHead>
      {err && <div className="notice warn">{err}</div>}
      {!canReview && <div className="notice">İtirazları yalnızca SOC yöneticisi karara bağlar.</div>}
      {rows.length === 0 ? <Empty title="Henüz itiraz yok">İtiraz, engellemesi uygulanmış bir vakanın sayfasından kaydedilir.</Empty> : (
        <div className="table-wrap"><table>
          <thead><tr><th>#</th><th>Vaka</th><th>Kullanıcı</th><th>Gerekçe</th><th>Durum</th><th>Zaman</th><th></th></tr></thead>
          <tbody>{rows.map((a) => (<tr key={a.id}><td>{a.id}</td>
            <td><a href="#" onClick={(e) => { e.preventDefault(); onOpen(a.case_id, a.user_pseudonym); }}>#{a.case_id}</a></td>
            <td><code>{a.user_pseudonym}</code></td><td>{a.reason}</td><td><StatusChip status={a.status} /></td><td>{fmt(a.ts)}</td>
            <td>{canReview && a.status === "open" && a.own_block && <span className="muted small">Engeli siz uyguladınız; başka bir yönetici karar verir.</span>}
              {canReview && a.status === "open" && !a.own_block && <div className="row">
              <button className="btn" onClick={() => review(a.id, "overturn")}>Kabul et</button>
              <button className="btn" onClick={() => review(a.id, "uphold")}>Reddet</button></div>}</td></tr>))}</tbody>
        </table></div>)}
    </div>
  );
}
