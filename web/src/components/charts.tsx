import { useMemo, useState } from "react";

export type Pt = { x: number; y: number | null; label: string };

function ticks(min: number, max: number, n = 4): number[] {
  if (min === max) { const d = Math.abs(min) || 1; min -= d; max += d; }
  const raw = (max - min) / n;
  const mag = Math.pow(10, Math.floor(Math.log10(raw)));
  const step = [1, 2, 5, 10].map((m) => m * mag).find((s) => s >= raw) ?? raw;
  const out: number[] = [];
  for (let v = Math.floor(min / step) * step; v <= max + step * 1e-6; v += step) out.push(+v.toFixed(10));
  if (out[out.length - 1] < max) out.push(out[out.length - 1] + step);
  return out;
}

/** Single-series line chart: one y axis, recessive grid, hover tooltip. `invert` puts small values on top (ranks). */
export function LineChart(p: { points: Pt[]; fmt: (v: number) => string; height?: number; invert?: boolean; zero?: boolean; label: string }) {
  const W = 600, H = p.height ?? 180, L = 52, R = 10, T = 10, B = 22;
  const [hover, setHover] = useState<number | null>(null);
  const pts = p.points.filter((q) => q.y != null) as { x: number; y: number; label: string }[];
  const geo = useMemo(() => {
    if (pts.length === 0) return null;
    const ys = pts.map((q) => q.y);
    let lo = Math.min(...ys), hi = Math.max(...ys);
    if (p.zero) { lo = Math.min(0, lo); hi = Math.max(0, hi); }
    const tk = ticks(lo, hi);
    lo = tk[0]; hi = tk[tk.length - 1];
    const x0 = pts[0].x, x1 = pts[pts.length - 1].x || x0 + 1;
    const sx = (x: number) => L + ((x - x0) / Math.max(1e-9, x1 - x0)) * (W - L - R);
    const sy = (y: number) => {
      const f = (y - lo) / Math.max(1e-9, hi - lo);
      return p.invert ? T + f * (H - T - B) : H - B - f * (H - T - B);
    };
    return { tk, sx, sy };
  }, [pts, p.zero, p.invert, H]);
  if (!geo) return <div className="empty">No history yet</div>;
  const d = pts.map((q, i) => `${i ? "L" : "M"}${geo.sx(q.x).toFixed(1)},${geo.sy(q.y).toFixed(1)}`).join("");
  const h = hover != null ? pts[hover] : null;
  return (
    <div className="chart">
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={p.label}
           onMouseLeave={() => setHover(null)}
           onMouseMove={(e) => {
             const r = (e.currentTarget as SVGSVGElement).getBoundingClientRect();
             const x = ((e.clientX - r.left) / r.width) * W;
             let best = 0;
             pts.forEach((q, i) => { if (Math.abs(geo.sx(q.x) - x) < Math.abs(geo.sx(pts[best].x) - x)) best = i; });
             setHover(best);
           }}>
        {geo.tk.map((t) => (
          <g key={t}>
            <line x1={L} x2={W - R} y1={geo.sy(t)} y2={geo.sy(t)} className="grid" />
            <text x={L - 6} y={geo.sy(t) + 4} className="axis" textAnchor="end">{p.fmt(t)}</text>
          </g>
        ))}
        <text x={L} y={H - 6} className="axis">{pts[0].label}</text>
        <text x={W - R} y={H - 6} className="axis" textAnchor="end">{pts[pts.length - 1].label}</text>
        <path d={d} className="line" />
        {pts.length < 40 && pts.map((q, i) => <circle key={i} cx={geo.sx(q.x)} cy={geo.sy(q.y)} r={3} className="dot" />)}
        {h && <circle cx={geo.sx(h.x)} cy={geo.sy(h.y)} r={5} className="dot hot" />}
      </svg>
      {h && <div className="tip">{h.label}: <b>{p.fmt(h.y)}</b></div>}
    </div>
  );
}

export function Bars(p: { bars: { label: string; value: number }[]; fmt: (v: number) => string }) {
  const max = Math.max(1e-9, ...p.bars.map((b) => Math.abs(b.value)));
  return (
    <div className="bars">
      {p.bars.map((b) => (
        <div key={b.label} className="bar-row" title={`${b.label}: ${p.fmt(b.value)}`}>
          <span className="bl">{b.label}</span>
          <span className="bt"><span className={`bf ${b.value < 0 ? "neg-bg" : "pos-bg"}`} style={{ width: `${(Math.abs(b.value) / max) * 100}%` }} /></span>
          <span className={`bv ${b.value < 0 ? "neg" : b.value > 0 ? "pos" : ""}`}>{p.fmt(b.value)}</span>
        </div>
      ))}
    </div>
  );
}
