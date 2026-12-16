import { useMemo, useState } from "react";
import { Row, fmt, ACCOUNT } from "../api";
import { Empty, LevelChip, RiskCell, Stat, StatusChip } from "../ui";

export function Queue({ cases, err, waiting, onOpen }: { waiting: number; cases: Row[]; err: string; onOpen: (id: number, u: string) => void }) {
  const [status, setStatus] = useState("all");
  const [level, setLevel] = useState("all");
  const [q, setQ] = useState("");
  const rows = useMemo(() => cases.filter((c) =>
    (status === "all" || c.status === status) && (level === "all" || c.max_level === level) &&
    (!q || c.user_pseudonym.includes(q.trim().toLowerCase())))
    .sort((a, b) => Number(b.status === "open") - Number(a.status === "open")), [cases, status, level, q]);   // open work first, then by risk
  const open = cases.filter((c) => c.status === "open");

  return (
    <>
      <div className="stats">
        <Stat label="Toplam vaka" value={cases.length} note="replay saatine kadar" />
        <Stat label="Açık vaka" value={open.length} />
        <Stat label="Kritik (açık)" value={open.filter((c) => c.max_level === "critical").length} cls="crit" />
        <Stat label="Onay bekleyen" value={waiting} note="sistemin dondurduğu hesap" />
      </div>
      <div className="panel">
        <div className="toolbar">
          <div className="seg" role="group" aria-label="durum">
            {[["all", "Tümü"], ["open", "Açık"], ["closed", "Kapalı"]].map(([k, l]) => (
              <button key={k} className={status === k ? "on" : ""} onClick={() => setStatus(k)}>{l}</button>))}
          </div>
          <select value={level} onChange={(e) => setLevel(e.target.value)} aria-label="seviye">
            <option value="all">Tüm seviyeler</option><option value="critical">Kritik</option><option value="medium">Orta</option>
          </select>
          <input placeholder="Kullanıcı ara…" value={q} onChange={(e) => setQ(e.target.value)} />
          <span className="muted small" style={{ marginLeft: "auto" }}>{rows.length} vaka gösteriliyor</span>
        </div>
        {err && <div className="notice warn">{err}</div>}
        {rows.length === 0 ? (
          <Empty title={cases.length ? "Filtreye uyan vaka yok" : "Henüz vaka yok"}>
            {cases.length ? "Filtreleri değiştirin." : "Yukarıdaki oynat düğmesiyle replay'i başlatın ya da zaman çubuğunu ilerletin."}</Empty>
        ) : (
          <div className="table-wrap"><table>
            <thead><tr><th>Vaka</th><th>Kullanıcı</th><th>Risk</th><th>Seviye</th><th>Durum</th><th>Hesap</th><th>Açılış</th><th>Son sinyal</th></tr></thead>
            <tbody>{rows.slice(0, 200).map((c) => (
              <tr key={c.id} className={"click " + (c.status === "closed" ? "closed" : "")} onClick={() => onOpen(c.id, c.user_pseudonym)}>
                <td>#{c.id}</td><td><code>{c.user_pseudonym}</code></td>
                <td><RiskCell value={Number(c.max_risk)} /></td>
                <td><LevelChip level={c.max_level} /></td><td><StatusChip status={c.status} /></td>
                <td>{ACCOUNT[c.account_class] ?? c.account_class}</td>
                <td>{fmt(c.opened_at)}</td><td>{fmt(c.last_signal_at)}</td>
              </tr>))}</tbody>
          </table></div>
        )}
      </div>
    </>
  );
}
