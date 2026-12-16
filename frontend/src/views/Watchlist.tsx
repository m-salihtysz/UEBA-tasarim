import { useEffect, useState } from "react";
import { api, Row, fmt } from "../api";
import { Empty, PanelHead } from "../ui";

export function Watchlist({ at, onUser }: { at?: string; onUser: (u: string) => void }) {
  const [rows, setRows] = useState<Row[]>([]);
  const [err, setErr] = useState("");
  useEffect(() => {
    api<Row[]>("/watchlist").then((r) => { setRows(r); setErr(""); }).catch((e) => setErr(String(e.message)));
  }, [at?.slice(0, 13)]);                                    // reload when the replay hour changes
  return (
    <div className="panel">
      <PanelHead title="Ayrılma riski izleme listesi">
        <span className="muted small">İş arama artışının ardından art arda günlerde USB kullananlar. Risk puanını etkilemez, otomatik eylem başlatmaz.</span>
      </PanelHead>
      {err && <div className="notice warn">{err}</div>}
      {rows.length === 0 ? <Empty title="Listede kimse yok">Replay ilerledikçe koşulu sağlayan kullanıcılar burada görünür.</Empty> : (
        <div className="table-wrap"><table>
          <thead><tr><th>Listeye giriş</th><th>Kullanıcı</th><th>İş arama artışı</th><th>3 günde kariyer sitesi ziyareti</th><th>Kendi normali</th><th>Art arda USB</th></tr></thead>
          <tbody>{rows.map((r) => (<tr key={r.user_pseudonym + r.ts}>
            <td>{fmt(r.ts)}</td>
            <td><a href="#" onClick={(e) => { e.preventDefault(); onUser(r.user_pseudonym); }}><code>{r.user_pseudonym}</code></a></td>
            <td>{fmt(r.surge_day).slice(0, 10)}</td><td>{r.visits}</td><td>{r.usual}</td><td>{r.usb_days} gün</td></tr>))}</tbody>
        </table></div>)}
    </div>
  );
}
