export type Row = Record<string, any>;

export const session = { role: "analyst", actor: "analyst-1", name: "", auth: false };

// mirrors src/ueba/policy/rbac.py (the API enforces; the UI only hides what would be refused)
const PERMS: Record<string, string[]> = {
  act_on_case: ["analyst", "admin"],
  appeal_submit: ["analyst", "admin"],
  appeal_review: ["admin"],
  block_privileged: ["admin"],
  kill_switch: ["admin"],
  operate: ["analyst", "admin"],           // live feed, notifications, replay controls
  read_audit: ["auditor", "admin"],
};
export const can = (p: keyof typeof PERMS | string) => (PERMS[p] ?? []).includes(session.role);

export async function api<T = any>(path: string, opts: { method?: string; body?: unknown } = {}): Promise<T> {
  const res = await fetch("/api" + path, {
    method: opts.method ?? "GET",
    headers: { "Content-Type": "application/json", "X-Role": session.role, "X-Actor": session.actor },
    body: opts.body === undefined ? undefined : JSON.stringify(opts.body),
  });
  const text = await res.text();
  const data = text ? JSON.parse(text) : null;
  if (res.status === 401 && session.auth) window.location.reload();      // session ended: back to the login screen
  if (!res.ok) throw new Error((data && (data.detail as string)) || res.statusText);
  return data as T;
}

export const ROLE_LABEL: Record<string, string> = { analyst: "SOC analisti", admin: "SOC yöneticisi", auditor: "Denetçi" };

export const RULES: Record<number, string> = {
  1: "Mesai dışı oturum",
  2: "Eşzamanlı çoklu cihaz oturumu",
  3: "Daha önce kullanılmamış, başkasına ait PC'de oturum",
  4: "Mesai dışı USB takma",
  5: "USB'ye yoğun dosya kopyalama",
  6: "Sinyal kategorisinde yeni alan adı",
  7: "Yüksek hacimli dış e-posta",
  9: "Yeni dış alıcıya toplu e-posta",
};

export const ACTION_LABEL: Record<string, string> = {
  would_apply: "engellenecekti / uygulanacaktı (gölge)",
  would_request_approval: "analist onayı istenecekti (gölge)",
  applied: "uygulandı",
  pending_approval: "analist onayı bekliyor",
  expired: "zaman aşımı (yanıtsız)",
  rejected: "reddedildi",
  reverted: "geri alındı",
  skipped_kill_switch: "kill switch nedeniyle atlandı",
};

export const LEVEL: Record<string, { label: string; cls: string }> = {
  critical: { label: "Kritik", cls: "crit" }, medium: { label: "Orta", cls: "med" },
};
export const STATUS: Record<string, { label: string; cls: string }> = {
  open: { label: "Açık", cls: "accent" }, closed: { label: "Kapalı", cls: "" },
  upheld: { label: "Engel korundu", cls: "" }, overturned: { label: "Engel kaldırıldı", cls: "ok" },
};
export const ACCOUNT: Record<string, string> = { normal: "Normal", admin: "BT yöneticisi", manager: "Yönetici", on_call: "Nöbetçi (güvenlik)" };

// model inputs as shown to people (values are 24-hour totals)
export const FEATURE: Record<string, string> = {
  logon_off: "Mesai dışı oturum", pcs: "Farklı bilgisayar", foreign_pc: "Başkasının bilgisayarında oturum",
  concurrent: "Aynı anda birden fazla oturum", usb: "USB takma", usb_off: "Mesai dışı USB takma", file: "USB'ye kopyalanan dosya",
  file_usb: "USB takılıyken kopyalanan dosya", email_ext: "Dış e-posta", email_ext_mb: "Dış e-posta boyutu (MB)",
  new_ext_rcpt: "Yeni dış alıcı", new_domains: "Yeni web sitesi", http: "Web ziyareti", signal_visits: "Riskli site ziyareti",
  new_signal_domains: "Yeni riskli site", job_visits: "İş arama sitesi ziyareti",
};
export const fmt = (t: string | null | undefined) => (t ? String(t).replace("T", " ").slice(0, 16) : "—");

// who did an applied action: the system (temporary until a manager decides) or a person
export const actionLabel = (a: Row) => {
  const r = String(a.reason ?? "");
  if (a.status === "applied" && r.startsWith("automatic")) return "sistem uyguladı";
  if (a.status === "applied" && r.includes(" by ")) return `uygulandı · ${r.split(" by ").pop()}`;
  return ACTION_LABEL[a.status] ?? a.status;
};
