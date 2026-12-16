import { useCallback, useEffect, useState } from "react";
import { api, Row, fmt, RULES } from "../api";
import { Empty, PanelHead } from "../ui";

const CHANNEL: Record<string, string> = { logon: "Oturum", device: "USB", file: "Dosya", email: "E-posta", http: "Web" };

export function Activity({ caseId }: { caseId: number }) {
  const [data, setData] = useState<Row | null>(null);
  const [day, setDay] = useState("");
  const load = useCallback(() => api(`/cases/${caseId}/events${day ? `?day=${day}` : ""}`).then(setData).catch(() => setData(null)), [caseId, day]);
  useEffect(() => { load(); const t = setInterval(load, 5000); return () => clearInterval(t); }, [load]);
  useEffect(() => { setDay(""); }, [caseId]);

  return (
    <div className="panel">
      <PanelHead title="Olay zaman çizelgesi">
        {data?.days.length > 0 && (
          <select value={data?.day} onChange={(e) => setDay(e.target.value)} aria-label="gün">
            {data?.days.map((d: Row) => <option key={d.day} value={d.day}>{d.day} · {d.events} olay{d.rules.length ? ` · K${d.rules.join(", K")}` : ""}</option>)}
          </select>)}
      </PanelHead>
      {!data?.rows.length ? <Empty title="Olay yok">Bu vaka için yüklenmiş olay bulunmuyor.</Empty> : (
        <div className="table-wrap" style={{ maxHeight: 420, overflow: "auto" }}><table>
          <thead><tr><th>Saat</th><th>Kanal</th><th>Ne yaptı</th><th>Bilgisayar</th></tr></thead>
          <tbody>{data.rows.map((r: Row, i: number) => (
            <tr key={i} style={r.rules.length ? { background: "rgba(196, 50, 31, 0.07)" } : undefined}>
              <td>{fmt(r.ts).slice(11)}</td><td>{CHANNEL[r.channel]}</td>
              <td className={r.count ? "muted" : ""}>{r.text}
                {r.note && <span className="muted small"> · {r.note}</span>}
                {r.rules.map((k: number) => <span key={k} className="chip crit" title={RULES[k]} style={{ marginLeft: 6 }}>K{k} · {RULES[k]}</span>)}</td>
              <td style={{ whiteSpace: "nowrap" }}><code>{r.pc}</code></td>
            </tr>))}</tbody>
        </table></div>)}
    </div>
  );
}
