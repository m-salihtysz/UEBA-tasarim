import { useEffect, useMemo, useState } from "react";
import { api, Row, fmt, ACCOUNT } from "../api";
import { Chart } from "../Chart";
import { dayMonth, riskThresholds } from "../charts";
import { Empty, LevelChip, PanelHead, RiskCell, StatusChip } from "../ui";

export function UserRisk({ user, setUser, cases, onOpen }: { user: string; setUser: (u: string) => void; cases: Row[]; onOpen: (id: number, u: string) => void }) {
  const [text, setText] = useState(user);
  const [risk, setRisk] = useState<Row[]>([]);
  const [data, setData] = useState<Row | null>(null);
  const [msg, setMsg] = useState("");
  const [top, setTop] = useState<Row[]>([]);
  useEffect(() => { if (!user) api("/overview").then((o) => setTop(o.top)).catch(() => {}); }, [user]);
  useEffect(() => { setText(user); }, [user]);
  useEffect(() => {
    if (!user) return;
    setData(null); setRisk([]); setMsg("");
    api(`/users/${user}/profile`).then(setData).catch((e) => setMsg(String(e.message)));
    api<Row[]>(`/users/${user}/risk`).then(setRisk).catch(() => {});
  }, [user]);
  const known = useMemo(() => Array.from(new Set(cases.map((c) => c.user_pseudonym))), [cases]);
  const option = useMemo(() => ({
    color: ["#3f4a5a"], tooltip: { trigger: "axis" }, grid: { left: 40, right: 62, top: 16, bottom: 30 },
    xAxis: { type: "category", data: risk.map((r) => dayMonth(String(r.day))) },
    yAxis: { type: "value", max: 100 },
    series: [{ name: "Günün en yüksek riski", type: "line", data: risk.map((r) => Number(r.max_risk)), showSymbol: false,
      markLine: riskThresholds }],
  }), [risk]);

  const id = data?.identity, act = data?.activity, acc = data?.account;
  return (
    <>
      <div className="panel">
        <div className="toolbar">
          <input list="known-users" value={text} placeholder="Kullanıcı kodu" onChange={(e) => setText(e.target.value)} size={24}
            onKeyDown={(e) => e.key === "Enter" && setUser(text.trim())} />
          <datalist id="known-users">{known.map((u) => <option key={u} value={u} />)}</datalist>
          <button className="btn primary" onClick={() => setUser(text.trim())}>Göster</button>
          <span className="muted small">{msg}</span>
        </div>
        {!user ? (top.length === 0 ? <Empty title="Kullanıcı seçilmedi">Bir kod yazın ya da bir vakadan kullanıcı profilini açın.</Empty> : (
            <div className="table-wrap" style={{ marginTop: 14 }}><table>
              <thead><tr><th>Son 7 günün en riskli kişileri</th><th>Risk</th></tr></thead>
              <tbody>{top.map((r) => (<tr key={r.user} className="click" onClick={() => setUser(r.user)}><td><code>{r.user}</code></td><td><RiskCell value={Number(r.risk)} /></td></tr>))}</tbody>
            </table></div>))
          : data && !id ? <Empty title="Kullanıcı bulunamadı">Bu koda ait personel kaydı yok.</Empty>
          : id && (
            <div className="facts">
              <div><small>Rol</small><b>{id.role || "—"}</b></div>
              <div><small>Departman</small><b>{id.department || "—"}</b></div>
              <div><small>Ekip</small><b>{id.team || "—"}</b></div>
              <div><small>Yönetici</small><b>{id.supervisor_pseudonym ? <a href="#" onClick={(e) => { e.preventDefault(); setUser(id.supervisor_pseudonym); }}><code>{id.supervisor_pseudonym}</code></a> : "—"}</b></div>
              <div><small>Hesap türü</small><b>{ACCOUNT[id.account_class] ?? id.account_class}</b></div>
              <div><small>Portal hesabı</small><b>{!acc ? "—" : !acc.exists ? <span className="chip">Yok</span> : acc.enabled ? <span className="chip ok">Aktif</span> : <span className="chip crit">Donduruldu</span>}</b></div>
            </div>)}
      </div>

      {id && (
        <div className="grid main">
          <div>
            <div className="panel">
              <PanelHead title="Risk geçmişi"><span className="muted small">her günün en yüksek riski</span></PanelHead>
              {risk.length ? <Chart option={option as any} height={260} /> : <Empty title="Risk verisi yok" />}
            </div>
            <div className="panel">
              <PanelHead title="Ekibine göre">{act && <span className="muted small">{act.month} ayı · {act.group === "team" ? "ekip" : "departman"}: {act.group_size} kişi</span>}</PanelHead>
              {!act ? <Empty title="Karşılaştırma yok" /> : (
                <div className="table-wrap"><table>
                  <thead><tr><th>Davranış (aylık)</th><th className="num">Bu kişi</th><th className="num">Grup medyanı</th></tr></thead>
                  <tbody>{act.rows.map((r: Row) => (
                    <tr key={r.label}><td>{r.label}</td><td className="num"><b>{r.user}</b></td><td className="num">{r.group_median ?? "—"}</td></tr>))}</tbody>
                </table></div>)}
            </div>
          </div>
          <div>
            <div className="panel">
              <PanelHead title="Geçmiş vakalar" />
              {data!.cases.length === 0 ? <p className="muted">Vaka yok.</p> : (
                <div className="table-wrap" style={{ maxHeight: 260, overflow: "auto" }}><table>
                  <tbody>{data!.cases.map((c: Row) => (
                    <tr key={c.id} className="click" onClick={() => onOpen(c.id, user)}>
                      <td style={{ whiteSpace: "nowrap" }}>#{c.id}<br /><span className="muted small">{fmt(c.opened_at).slice(0, 10)}</span></td>
                      <td><RiskCell value={Number(c.max_risk)} /></td>
                      <td><LevelChip level={c.max_level} /> <StatusChip status={c.status} /></td>
                    </tr>))}</tbody>
                </table></div>)}
            </div>
            <div className="panel">
              <PanelHead title="Kullandığı bilgisayarlar" />
              {data!.pcs.length === 0 ? <p className="muted">Kayıt yok.</p> : (
                <div className="table-wrap"><table>
                  <thead><tr><th>Bilgisayar</th><th className="num">Gün</th><th className="num">Kullanan kişi</th></tr></thead>
                  <tbody>{data!.pcs.map((p: Row) => (
                    <tr key={p.pc}><td style={{ whiteSpace: "nowrap" }}><code>PC-{p.pc.slice(0, 6)}</code></td><td className="num">{p.days}</td><td className="num">{p.users}</td></tr>))}</tbody>
                </table></div>)}
            </div>
          </div>
        </div>)}
    </>
  );
}
