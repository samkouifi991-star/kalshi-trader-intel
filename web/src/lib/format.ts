export const dash = "—";
const nf = (d: number) => new Intl.NumberFormat("en-US", { maximumFractionDigits: d, minimumFractionDigits: d });

export function num(v: number | null | undefined, d = 0): string {
  return v == null || !isFinite(v) ? dash : nf(d).format(v);
}
export function usd(v: number | null | undefined, sign = false): string {
  if (v == null || !isFinite(v)) return dash;
  const a = Math.abs(v);
  const s = a >= 1e6 ? `$${(a / 1e6).toFixed(2)}M` : a >= 1e4 ? `$${(a / 1e3).toFixed(1)}k` : `$${nf(2).format(a)}`;
  return (v < 0 ? "−" : sign && v > 0 ? "+" : "") + s;
}
export function pct(v: number | null | undefined, d = 1): string {
  return v == null || !isFinite(v) ? dash : `${v > 0 ? "+" : ""}${(v * 100).toFixed(d)}%`;
}
export function share(v: number | null | undefined): string {
  return v == null || !isFinite(v) ? dash : `${Math.round(v * 100)}%`;
}
export function signClass(v: number | null | undefined): string {
  return v == null ? "" : v > 0 ? "pos" : v < 0 ? "neg" : "";
}
export function dateTime(ts: number | null | undefined): string {
  if (!ts) return dash;
  return new Date(ts * 1000).toLocaleString(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
}
export function day(ts: number | null | undefined): string {
  if (!ts) return dash;
  return new Date(ts * 1000).toLocaleDateString(undefined, { month: "short", day: "numeric" });
}
export function ago(ts: number | null | undefined): string {
  if (!ts) return dash;
  const s = Date.now() / 1000 - ts;
  if (s < 60) return `${Math.max(0, Math.round(s))}s ago`;
  if (s < 3600) return `${Math.round(s / 60)}m ago`;
  if (s < 86400) return `${Math.round(s / 3600)}h ago`;
  return `${Math.round(s / 86400)}d ago`;
}
export function hours(h: number | null | undefined): string {
  if (h == null) return dash;
  return h < 48 ? `${h.toFixed(1)}h` : `${(h / 24).toFixed(1)}d`;
}
