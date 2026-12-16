import { useEffect, useMemo, useState } from "react";
import { api, can, fmt, Row, RULES } from "../api";
import { dayMonth } from "../charts";
import { Live } from "./Live";
import { Chart } from "../Chart";
import { Empty, PanelHead, RiskCell, Stat, useNotify } from "../ui";

const bars = (rows: Row[]) => ({
  color: ["#3f4a5a"], tooltip: {}, grid: { left: 8, right: 34, top: 6, bottom: 6, containLabel: true },
  xAxis: { type: "value", minInterval: 1 }, yAxis: { type: "category", data: rows.map((r) => RULES[r.rule] ?? `K${r.rule}`).reverse() },
  series: [{ type: "bar", data: rows.map((r) => r.count).reverse(), label: { show: true, position: "right" }, barMaxWidth: 22 }],
});

export function Overview({ events, onClear, onUser, onCases, onOpen, stopped, onChange }: { events: Row[]; onClear: () => void; onUser: (u: string) => void; onCases: () => void; onOpen: (id: number, u: string) => void; stopped: boolean; onChange: () => void }) {
  const [d, setData] = useState<Row | null>(null);
  const [waiting, setWaiting] = useState<Row[]>([]);
  const notify = useNotify();
  const toggle = async () => {
    if (!window.confirm(stopped ? "Otomatik önlemler yeniden açılsın mı?" : "Sistemin kendi aldığı tüm önlemler durdurulsun mu?")) return;
    try { await api("/policy/kill-switch", { method: "POST", body: { on: !stopped } }); onChange(); }
    catch (e: any) { notify(e.message, "error"); }
  };
  useEffect(() => {
    const load = () => { api("/overview").then(setData).catch(() => {}); api<Row[]>("/reviews").then(setWaiting).catch(() => {}); };
    load(); const t = setInterval(load, 4000); return () => clearInterval(t);
  }, []);
  const trend = useMemo(() => !d ? {} : ({
    color: ["#c2570c", "#c4321f"], tooltip: { trigger: "axis" }, legend: { top: 0 }, grid: { left: 40, right: 16, top: 34, bottom: 28 },
    xAxis: { type: "category", data: d.trend.map((r: Row) => dayMonth(r.day)) }, yAxis: { type: "value", minInterval: 1 },
    series: [{ name: "Orta riskli kişi", type: "bar", stack: "n", data: d.trend.map((r: Row) => r.medium) },
             { name: "Kritik riskli kişi", type: "bar", stack: "n", data: d.trend.map((r: Row) => r.critical) }],
  }), [d]);
  if (!d) return <div className="panel">Yükleniyor…</div>;
  const s = d.stats;
  return (
    <>
      {waiting.length > 0 && (
        <div className="panel">
          <PanelHead title="Sistemin dondurduğu hesaplar"><span className="chip high">SOC yöneticisi kararı bekliyor</span></PanelHead>
          <div className="table-wrap"><table><tbody>{waiting.map((r) => (
            <tr key={`${r.case_id}-${r.ts}`} className="click" onClick={() => onOpen(r.case_id, r.user_pseudonym)}>
              <td>Vaka #{r.case_id}</td><td><code>{r.user_pseudonym}</code></td><td>{fmt(r.ts)}</td></tr>))}</tbody></table></div>
        </div>)}
      <div className="panel kill">
        <span className={"chip " + (stopped ? "crit" : "ok")}>{stopped ? "Otomatik önlemler durduruldu" : "Otomatik önlemler açık"}</span>
        <span className="muted small">Kritik riskte MFA istenir; istisnai durumda hesap geçici dondurulur. Diğer kararlar analistindir.</span>
        {can("kill_switch") && <button className={"btn " + (stopped ? "" : "danger")} style={{ marginLeft: "auto" }} onClick={toggle}>{stopped ? "Yeniden aç" : "Acil durdur"}</button>}
      </div>
      <div className="stats">
        <Stat label="Açık vaka" value={s.open} />
        <Stat label="Kritik (açık)" value={s.open_critical} cls="crit" />
        <Stat label="Son 7 günde yeni vaka" value={s.new_week} />
        <Stat label="Dün riskli kişi" value={s.above_medium} note={s.risk_day ? `${fmt(s.risk_day)} · risk 48 ve üstü` : ""} />
      </div>
      <div className="grid main">
        <div>
          <div className="panel">
            <PanelHead title={`Son ${d.days} günde riskli kişi sayısı`} />
            {d.trend.length ? <Chart option={trend as any} height={260} /> : <Empty title="Veri yok">Replay ilerledikçe dolar.</Empty>}
          </div>
          <div className="panel">
            <PanelHead title="En sık tetiklenen kurallar"><span className="muted small">vakalarda, son {d.days} gün</span></PanelHead>
            {d.rules.length ? <Chart option={bars(d.rules) as any} height={Math.max(120, d.rules.length * 34)} />
              : <Empty title="Kural tetiklenmesi yok" />}
          </div>
        </div>
        <div>
          <div className="panel">
            <PanelHead title="En riskli kişiler"><span className="muted small">son 7 gün</span></PanelHead>
            {d.top.length === 0 ? <p className="muted">Eşik üstünde kimse yok.</p> : (
              <div className="table-wrap"><table><tbody>{d.top.map((r: Row) => (
                <tr key={r.user} className="click" onClick={() => onUser(r.user)}>
                  <td><code>{r.user}</code></td><td><RiskCell value={Number(r.risk)} /></td></tr>))}</tbody></table></div>)}
            <button className="btn" style={{ marginTop: 10 }} onClick={onCases}>Tüm vakalar</button>
          </div>
          {can("operate") && <Live events={events.slice(0, 20)} onClear={onClear} onOpen={onOpen} />}
        </div>
      </div>
    </>
  );
}
