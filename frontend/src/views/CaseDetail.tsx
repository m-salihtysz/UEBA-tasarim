import { useCallback, useEffect, useMemo, useState } from "react";
import { api, can, Row, fmt, RULES, ACCOUNT, FEATURE, actionLabel } from "../api";
import { riskThresholds } from "../charts";
import { Chart } from "../Chart";
import { Activity } from "./Activity";
import { Empty, Icon, LevelChip, PanelHead, StatusChip, useNotify } from "../ui";

const ACTION_NAME: Record<string, string> = { disable_account: "Hesabı askıya al", require_mfa: "MFA iste", revoke_sessions: "Oturumları sonlandır" };

export function CaseDetail({ id, onUser, onBack, onChange }: { id: number | null; onUser: (u: string) => void; onBack: () => void; onChange: () => void }) {
  const [detail, setDetail] = useState<Row | null>(null);
  const [tl, setTl] = useState<Row | null>(null);
  const [card, setCard] = useState<Row | null>(null);
  const [err, setErr] = useState("");
  const [note, setNote] = useState("");
  const [reason, setReason] = useState("");
  const [acc, setAcc] = useState<Row | null>(null);
  const notify = useNotify();

  const loadAccount = useCallback(async () => {
    if (id == null) return;
    setAcc(await api(`/cases/${id}/account`).catch((e) => ({ connected: true, error: e.message })));
  }, [id]);
  useEffect(() => { loadAccount(); const t = setInterval(loadAccount, 5000); return () => clearInterval(t); }, [loadAccount]);

  const load = useCallback(async () => {
    if (id == null) return;
    setDetail(await api(`/cases/${id}`));
    setTl(await api(`/cases/${id}/timeline`));
    setCard(await api(`/cases/${id}/card`).catch(() => null));
  }, [id]);
  useEffect(() => { load().catch((e) => setErr(String(e.message))); }, [load]);

  const act = async (path: string, body: unknown, ok: string) => {
    try { await api(path, { method: "POST", body }); notify(ok); setNote(""); await load(); await loadAccount(); onChange(); }
    catch (e: any) { notify(e.message, "error"); }
  };

  const option = useMemo(() => {
    if (!tl) return {};
    const risk = tl.risk.map((r: Row) => [r.ts, Number(r.risk)]);
    // rule markers sit on the risk curve, one per hour, so their height means the risk at that moment
    const hours = new Map<string, Set<number>>();
    for (const e of tl.evidence as Row[]) hours.set(e.ts, (hours.get(e.ts) ?? new Set<number>()).add(e.rule_id));
    let shown = "";
    const ev = [...hours].map(([ts, ids]) => {
      const name = [...ids].sort().map((k) => `K${k}`).join(" ");
      const at = risk.filter((r: any[]) => r[0] <= ts).pop() ?? risk[0];
      const label = name !== shown;           // the same rule hour after hour is named once
      shown = name;
      return { value: [ts, at?.[1] ?? 0], rules: [...ids], name, label: { show: label } };
    });
    // one small marker per action type and day; the text is in the tooltip so nothing piles up
    const pins = new Map<string, Row>();
    for (const a of tl.actions as Row[]) {
      const value = a.action === "disable_account" ? "engel" : a.action === "require_mfa" ? "MFA" : null;
      if (value) pins.set(`${value}:${String(a.ts).slice(0, 10)}`, { coord: [a.ts, value === "MFA" ? 100 : 93], value, label: actionLabel(a),
        itemStyle: { color: value === "MFA" ? "#52525b" : "#c4321f" } });
    }
    const acts = [...pins.values()];
    return {
      color: ["#3f4a5a", "#c2570c", "#1c1c1f"],
      tooltip: { trigger: "axis" },
      grid: { left: 40, right: 62, top: 34, bottom: 30 },
      xAxis: { type: "time", axisLabel: { formatter: "{dd}.{MM}", hideOverlap: true }, minInterval: 24 * 3600 * 1000 },
      yAxis: { type: "value", max: 100 },
      series: [
        { name: "Risk", type: "line", showSymbol: false, data: risk, areaStyle: { opacity: 0.08 },
          markLine: riskThresholds },
        { name: "Kural tetiklendi", type: "scatter", symbolSize: 9, data: ev,
          tooltip: { formatter: (p: any) => p.data.rules.map((k: number) => `K${k}: ${RULES[k]}`).join("<br>") },
          label: { formatter: (p: any) => p.data.name, position: "top", fontSize: 10 }, labelLayout: { hideOverlap: true } },
        { name: "Eylem", type: "scatter", symbolSize: 1, data: [], markPoint: { symbol: "triangle", symbolRotate: 180, symbolSize: 11, data: acts,
          label: { show: false }, tooltip: { formatter: (p: any) => p.data.label } } },
      ],
    };
  }, [tl]);

  const shapOption = useMemo(() => {
    if (!card) return {};
    const t: Row[] = card.top_features;
    return {
      grid: { left: 8, right: 24, top: 6, bottom: 6, containLabel: true },
      xAxis: { type: "value", axisLabel: { show: false }, splitLine: { show: false } },
      yAxis: { type: "category", data: t.map((x) => FEATURE[x.feature] ?? x.feature).reverse() },
      series: [{ type: "bar", data: t.map((x) => Number(x.shap)).reverse(), itemStyle: { color: "#3f4a5a" }, barMaxWidth: 20 }],
    };
  }, [card]);

  const back = <div className="crumb"><button className="btn ghost" onClick={onBack}><Icon name="back" size={16} />Vakalar</button></div>;
  if (id == null) return <>{back}<div className="panel"><Empty title="Vaka seçilmedi">Vakalar listesinden bir satıra tıklayın.</Empty></div></>;
  if (!detail) return <>{back}<div className="panel">{err ? <span className="err">{err}</span> : "Yükleniyor…"}</div></>;

  const c = detail.case;
  const applied = detail.actions.find((a: Row) => a.action === "disable_account" && a.status === "applied");
  const decide = can("act_on_case");
  const locked = c.account_class !== "normal" && !can("block_privileged");
  return (
    <>
      {back}
      <div className="panel">
        <div className="case-title">
          <h2>Vaka #{c.id}</h2><code>{c.user_pseudonym}</code>
          <LevelChip level={c.max_level} /><StatusChip status={c.status} />
          <button className="btn" style={{ marginLeft: "auto" }} onClick={() => onUser(c.user_pseudonym)}>Kullanıcı profili</button>
        </div>
        <div className="facts">
          <div><small>Risk: ilk → şimdi</small><b>{tl?.risk.length ? `${Number(tl.risk[0].risk).toFixed(1)} → ${Number(tl.risk[tl.risk.length - 1].risk).toFixed(1)}` : "—"}</b></div>
          <div><small>En yüksek risk</small><b>{Number(c.max_risk).toFixed(1)}</b></div>
          <div><small>Hesap türü</small><b>{ACCOUNT[c.account_class] ?? c.account_class}</b></div>
          <div><small>Açılış</small><b>{fmt(c.opened_at)}</b></div>
          <div><small>Son sinyal</small><b>{fmt(c.last_signal_at)}</b></div>
          <div><small>Alarm sayısı</small><b>{detail.alerts.length}</b></div>
        </div>
      </div>

      <div className="grid main">
        <div>
          <div className="panel">
            <PanelHead title="Risk zaman çizelgesi"><span className="muted small">Koyu çizgi risk, K tetiklenen kurallar, üçgenler MFA isteği (gri) ve dondurma (kırmızı)</span></PanelHead>
            <Chart option={option as any} height={290} />
          </div>
          <Activity caseId={c.id} />
          <div className="panel">
            <PanelHead title="Tetiklenen kurallar" />
            {tl?.evidence.length === 0 ? <Empty title="Kural kanıtı yok">Bu pencerede risk model skorundan geliyor.</Empty> : (
              <div className="table-wrap"><table>
                <thead><tr><th>Zaman</th><th>Kural</th><th className="num">Puan</th><th className="num">Adet</th></tr></thead>
                <tbody>{tl?.evidence.slice(-30).map((e: Row, i: number) => (
                  <tr key={i}><td>{fmt(e.ts)}</td><td>K{e.rule_id} · {RULES[e.rule_id]}</td><td className="num">{Number(e.points).toFixed(1)}</td><td className="num">{e.n}</td></tr>))}</tbody>
              </table></div>)}
          </div>
          <div className="panel">
            <PanelHead title="Neden bu skor?">{card && <span className="muted small">En riskli saat: {fmt(card.peak_hour)}</span>}</PanelHead>
            {card ? (<>
              <p className="muted small">Modelin bu saati anormal saymasında en etkili üç davranış (uzun çubuk = daha etkili). Sayılar son 24 saatin toplamıdır.</p>
              <Chart option={shapOption as any} height={130} />
              <div className="table-wrap"><table>
                <thead><tr><th>Davranış (24 saat)</th><th className="num">Şimdi</th><th className="num">Kişinin normali</th><th className="num">Grup medyanı</th><th className="num">Kaç kat</th></tr></thead>
                <tbody>{card.top_features.map((t: Row) => (<tr key={t.feature}><td>{FEATURE[t.feature] ?? t.feature}</td><td className="num">{t.actual}</td>
                  <td className="num">{t.personal_median ?? "—"}</td><td className="num">{t.peer_median}</td>
                  <td className="num">{t.times_personal ? t.times_personal.toFixed(1) + "×" : "—"}</td></tr>))}</tbody>
              </table></div></>) : <Empty title="Açıklama kartı yok" />}
          </div>
        </div>

        <div>
          {decide && <div className="panel decision">
            <PanelHead title="Karar" />
            <div className="stack">
              {detail.feedback?.[0] && <div className="notice">Son karar: <b>{detail.feedback[0].label === "true_positive" ? "Gerçek tehdit" : "Yanlış alarm"}</b> ({detail.feedback[0].analyst})</div>}
                <input placeholder="Not (isteğe bağlı)" value={note} onChange={(e) => setNote(e.target.value)} />
                <button className="btn" onClick={() => act(`/cases/${id}/feedback`, { label: "false_positive", note }, "Yanlış alarm olarak işaretlendi.")}>Yanlış alarm</button>
                <button className="btn" onClick={() => act(`/cases/${id}/feedback`, { label: "true_positive", note }, "Gerçek tehdit olarak işaretlendi.")}>Gerçek tehdit</button>
            </div>
          </div>}
          {acc?.connected && (
            <div className="panel">
              <PanelHead title="Kimlik sistemi (Keycloak)" />
              {acc.error ? <p className="err">{acc.error}</p> : (
                <div className="stack" style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                  <div>{!acc.exists ? <span className="chip">Portal hesabı yok</span>
                    : acc.enabled ? <span className="chip ok">Hesap aktif</span> : <span className="chip crit">Hesap donduruldu</span>}
                    {acc.mfa_pending ? <span className="chip med">MFA kurulumu bekleniyor</span> : acc.mfa_enrolled && <span className="chip ok">MFA kurulu</span>}
                    {acc.exists && <span className="muted small"> Açık oturum: {acc.sessions}</span>}</div>
                  {decide && <p className="muted small">Giriş: <a href={acc.login_url} target="_blank" rel="noreferrer">Şirket Portalı</a><br />
                    Kullanıcı adı: <code>{acc.username}</code>{acc.password && <><br />Parola (demo): <code>{acc.password}</code></>}</p>}
                  {acc.auto_pending && <div className="notice warn">Sistem bu hesabı <b>geçici</b> olarak dondurdu. SOC yöneticisi onaylar veya geri açar.</div>}
                  {acc.auto_pending && can("block_privileged") && <button className="btn primary" onClick={() => act(`/cases/${id}/account`, { action: "confirm" }, "Dondurma onaylandı.")}>Dondurmayı onayla</button>}
                  {decide && acc.exists && (acc.enabled ? <>
                      <button className="btn" onClick={() => act(`/cases/${id}/account`, { action: "require_mfa" }, "Oturum kapatıldı, yeniden doğrulama istendi.")}>Yeniden doğrulama iste (MFA)</button>
                      <button className="btn danger" disabled={locked} onClick={() => act(`/cases/${id}/account`, { action: "freeze" }, "Hesap donduruldu, oturumlar kapatıldı.")}>Hesabı dondur</button>
                      {locked && <p className="muted small">Yetkili hesap: dondurmak için SOC yöneticisi gerekir.</p>}</>
                    : <button className="btn" disabled={locked || (acc.auto_pending && !can("block_privileged"))} onClick={() => act(`/cases/${id}/account`, { action: "restore" }, "Hesap yeniden açıldı.")}>Hesabı yeniden aç</button>)}
                </div>)}
            </div>)}
          <div className="panel">
            <PanelHead title="Eylem geçmişi" />
            {detail.actions.length === 0 ? <p className="muted">Henüz eylem yok.</p> : (
              <ul className="timeline">{detail.actions.map((a: Row) => (
                <li key={a.id}><time>{fmt(a.ts)}</time><span><b>{ACTION_NAME[a.action] ?? a.action}</b><br /><span className="muted small">{actionLabel(a)}</span></span></li>))}</ul>)}
          </div>
          <div className="panel">
            <PanelHead title="İtiraz" />
            {detail.appeals.map((a: Row) => <p key={a.id}>İtiraz #{a.id}: <StatusChip status={a.status} /></p>)}
            {applied && can("appeal_submit") ? (
              <div className="stack" style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                <input placeholder="Kullanıcının gerekçesi" value={reason} onChange={(e) => setReason(e.target.value)} />
                <button className="btn" disabled={!reason.trim()} onClick={() => act(`/cases/${id}/appeal`, { reason }, "İtiraz kaydedildi.")}>İtiraz kaydı aç</button></div>)
              : <p className="muted small">{applied ? "" : detail.appeals.length ? "" : "İtiraz, yalnızca uygulanmış bir engelleme olduğunda açılabilir."}</p>}
          </div>
        </div>
      </div>
    </>
  );
}
