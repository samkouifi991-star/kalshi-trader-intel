import { ReactNode } from "react";
import { Link } from "react-router-dom";
import { dash } from "../lib/format";

export function Panel(p: { title?: ReactNode; right?: ReactNode; children: ReactNode; flush?: boolean }) {
  return (
    <section className="panel">
      {p.title !== undefined && <div className="ph"><span>{p.title}</span><span className="grow" />{p.right}</div>}
      <div className={`pb ${p.flush ? "flush" : ""}`}>{p.children}</div>
    </section>
  );
}

export function PageTitle(p: { title: string; sub?: ReactNode; right?: ReactNode }) {
  return (
    <div className="page-title">
      <div><h1>{p.title}</h1>{p.sub && <div className="sub">{p.sub}</div>}</div>
      <span className="grow" />
      {p.right}
    </div>
  );
}

export function Stat(p: { k: ReactNode; v: ReactNode; s?: ReactNode; cls?: string; title?: string }) {
  return (
    <div className="stat" title={p.title}>
      <div className="k">{p.k}</div>
      <div className={`v ${p.cls ?? ""}`}>{p.v}</div>
      {p.s !== undefined && <div className="s">{p.s}</div>}
    </div>
  );
}

/** Every username opens the detailed trader profile; ↗ opens it on Kalshi. */
export function Trader(p: { nickname?: string | null; url?: string | null; cls?: string | null }) {
  if (!p.nickname) return <span className="muted">anonymous</span>;
  return (
    <span className="trader">
      <Link to={`/t/${encodeURIComponent(p.nickname)}`}>{p.nickname}</Link>
      {p.url && <a className="ext" href={p.url} target="_blank" rel="noopener noreferrer" title="Open on Kalshi">↗</a>}
    </span>
  );
}

const CLASS_LABEL: Record<string, string> = {
  ELITE: "Elite", PROMISING: "Promising", WATCHLIST: "Watchlist", DECLINING: "Declining", UNVERIFIED: "Unverified",
};
export function ClassBadge({ c }: { c?: string | null }) {
  if (!c) return <span className="muted">{dash}</span>;
  return <span className={`badge c-${c.toLowerCase()}`}>{CLASS_LABEL[c] ?? c}</span>;
}

export function Tag({ children, tone }: { children: ReactNode; tone?: "ok" | "warn" | "bad" | "info" }) {
  return <span className={`tag ${tone ?? ""}`}>{children}</span>;
}

export function Access({ a }: { a?: string | null }) {
  const v = a ?? "UNKNOWN";
  const tone = v === "OK" ? "ok" : v === "VISIBLE" ? "ok" : v === "PARTIAL" ? "warn" : v.includes("HIDDEN") || v.includes("AUTH") ? "bad" : undefined;
  const label: Record<string, string> = {
    OK: "public", VISIBLE: "public", HIDDEN: "hidden by owner", AUTH_REQUIRED: "needs login", PARTIAL: "partial",
    UNKNOWN: "not checked", ENDPOINT_NOT_SUPPORTED: "no public endpoint", ENDPOINT_AUTH_REQUIRED: "needs login",
    ENDPOINT_UNKNOWN: "endpoint not checked yet", ENDPOINT_UNRECOGNISED: "unrecognised", ERROR: "error",
  };
  return <Tag tone={tone}>{label[v] ?? v.toLowerCase()}</Tag>;
}

export function Pager(p: { page: number; pages: number; total: number; onPage: (n: number) => void }) {
  if (p.pages <= 1) return <span className="muted">{p.total} total</span>;
  return (
    <span className="pager">
      <button className="btn small" disabled={p.page <= 1} onClick={() => p.onPage(p.page - 1)}>‹</button>
      <span className="muted">page {p.page} / {p.pages} · {p.total} total</span>
      <button className="btn small" disabled={p.page >= p.pages} onClick={() => p.onPage(p.page + 1)}>›</button>
    </span>
  );
}

export function Loading({ error }: { error?: string | null }) {
  return <div className="empty">{error ? <span className="neg">{error}</span> : "Loading…"}</div>;
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="empty">{children}</div>;
}
