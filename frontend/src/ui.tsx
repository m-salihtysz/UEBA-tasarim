import { createContext, ReactNode, useContext } from "react";
import { LEVEL, STATUS, Row } from "./api";

type Notify = (text: string, kind?: "ok" | "error", open?: { id: number; user: string }) => void;
export const NotifyCtx = createContext<Notify>(() => {});
export const useNotify = () => useContext(NotifyCtx);

const PATHS: Record<string, string> = {
  cases: "M4 6h16M4 12h16M4 18h10",
  user: "M12 12a4 4 0 100-8 4 4 0 000 8zM4 20c0-3.5 3.6-6 8-6s8 2.5 8 6",
  list: "M9 6h11M9 12h11M9 18h11M4 6h.01M4 12h.01M4 18h.01",
  appeal: "M12 3v4m0 0l-3 3m3-3l3 3M5 21h14M7 21V13h10v8",
  audit: "M9 5h10v14H9zM5 8h2m-2 4h2m-2 4h2M12 9h4m-4 4h4",
  bell: "M6 16V11a6 6 0 1112 0v5l2 2H4zM10 21h4",
  play: "M7 4l13 8-13 8z",
  pause: "M7 4h3v16H7zM14 4h3v16h-3z",
  restart: "M4 12a8 8 0 108-8M4 4v5h5",
  back: "M15 5l-7 7 7 7",
  shield: "M12 3l8 3v6c0 4.5-3.2 7.8-8 9-4.8-1.2-8-4.5-8-9V6z",
};
export const Icon = ({ name, size = 18 }: { name: string; size?: number }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <path d={PATHS[name]} />
  </svg>
);

export const LevelChip = ({ level }: { level: string }) => {
  const l = LEVEL[level];
  return <span className={"chip " + (l?.cls ?? "")}>{l?.label ?? level}</span>;
};
export const StatusChip = ({ status }: { status: string }) => {
  const s = STATUS[status];
  return <span className={"chip " + (s?.cls ?? "")}><i className="dot" />{s?.label ?? status}</span>;
};
export const riskColor = (r: number) => (r >= 60 ? "var(--crit)" : r >= 48 ? "var(--med)" : "var(--faint)");
export const RiskCell = ({ value }: { value: number }) => (
  <div className="risk" style={{ color: riskColor(value) }}>
    <span style={{ minWidth: 38 }}>{value.toFixed(1)}</span>
    <span className="bar"><i style={{ width: Math.min(100, value) + "%", background: riskColor(value) }} /></span>
  </div>
);
export const Stat = ({ label, value, note, cls = "" }: { label: string; value: ReactNode; note?: string; cls?: string }) => (
  <div className={"stat " + cls}><div className="label">{label}</div><div className="value">{value}</div>{note && <div className="note">{note}</div>}</div>
);
export const Empty = ({ title, children }: { title: string; children?: ReactNode }) => (
  <div className="empty"><b>{title}</b>{children}</div>
);
export const PanelHead = ({ title, children }: { title: string; children?: ReactNode }) => (
  <div className="panel-head"><h3>{title}</h3>{children}</div>
);
export type { Row };
