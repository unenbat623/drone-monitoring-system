"use client";

import { ChevronLeft, ChevronRight, CircleAlert, Database, LoaderCircle, Search } from "lucide-react";
import type { ReactNode } from "react";

const formatter = new Intl.DateTimeFormat("en-GB", {
  day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit", second: "2-digit", timeZone: "UTC",
});
export const timestamp = (value: number | null) => value === null || !Number.isFinite(new Date(value).valueOf()) ? "—" : formatter.format(value);
export const shortId = (value: string) => value.length > 14 ? value.slice(0, 8) + "…" + value.slice(-4) : value;
export const human = (value: string) => {
  const text = value.toLowerCase().replaceAll("_", " ");
  return text.charAt(0).toUpperCase() + text.slice(1);
};
export function bytes(value: number | null) {
  if (value === null) return "—";
  if (value < 1024) return value + " B";
  if (value < 1024 ** 2) return (value / 1024).toFixed(1) + " KiB";
  if (value < 1024 ** 3) return (value / 1024 ** 2).toFixed(1) + " MiB";
  return (value / 1024 ** 3).toFixed(1) + " GiB";
}
export function duration(ms: number) {
  const minutes = Math.floor(ms / 60000);
  if (!minutes) return Math.floor(ms / 1000) + "s";
  return minutes >= 60 ? Math.floor(minutes / 60) + "h " + (minutes % 60) + "m" : minutes + "m";
}

const tones: Record<string, string> = {
  online: "good", idle: "good", saved: "good", delivered: "good", verified: "good",
  offline: "bad", error: "bad", failed: "bad", dead: "bad", corrupt: "bad",
  pending: "warn", sending: "warn", degraded: "warn", recovering: "warn",
  recording: "accent", simulated: "accent", registered: "accent",
};

export function Badge({ value, text }: { value: string; text?: string }) {
  return <span className={"badge " + (tones[value.toLowerCase()] ?? "muted")}><span className="status-dot" />{text ?? human(value)}</span>;
}

export function Panel({ title, subtitle, children, action, className = "" }: {
  title: string; subtitle?: string; children: ReactNode; action?: ReactNode; className?: string;
}) {
  return <section className={"panel " + className}>
    <div className="panel-head"><div><h2>{title}</h2>{subtitle && <p>{subtitle}</p>}</div>{action}</div>
    {children}
  </section>;
}

export function ResultState({ error, reload, loading, empty }: {
  error?: string; reload?: () => void; loading?: boolean; empty?: string;
}) {
  if (loading) return <div className="result" role="status"><LoaderCircle className="animate-spin" size={20} /> Loading observations…</div>;
  if (error) return <div className="result error" role="alert"><CircleAlert size={20} /><span>{error}</span>
    {reload && <button className="button" onClick={reload}>Try again</button>}</div>;
  return <div className="result"><Database size={20} />{empty ?? "No results match these filters."}</div>;
}

export function FilterBar({ q, setQ, children, name }: {
  q: string; setQ: (value: string) => void; children?: ReactNode; name: string;
}) {
  return <div className="filters">
    <label className="search"><Search size={16} aria-hidden /><input aria-label={"Search " + name} placeholder={"Search " + name + "…"}
      maxLength={64} value={q} onChange={e => setQ(e.target.value)} /></label>
    {children}
  </div>;
}

export function Pagination({ offset, total, limit, onChange }: {
  offset: number; total: number; limit: number; onChange: (offset: number) => void;
}) {
  return <div className="pagination">
    <span>{total ? `${offset + 1}–${Math.min(total, offset + limit)} of ${total}` : "0 results"}</span>
    <div className="flex gap-2">
      <button className="button icon" aria-label="Previous page" disabled={!offset} onClick={() => onChange(offset - limit)}><ChevronLeft size={16} /></button>
      <button className="button icon" aria-label="Next page" disabled={offset + limit >= total} onClick={() => onChange(offset + limit)}><ChevronRight size={16} /></button>
    </div>
  </div>;
}
