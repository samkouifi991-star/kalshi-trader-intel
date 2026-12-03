import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";

type Node = { id: number; nickname: string; classification: string; score: number | null; degree: number };
type Edge = { source: number; target: number; kind: string };
type Pos = { x: number; y: number; vx: number; vy: number };

const W = 900, H = 600;

/** Interactive relationship graph. Force layout computed in the browser (no dependencies).
 *  Click a node to open that trader's profile; drag to rearrange; hover to highlight links. */
export function NetworkGraph(p: { nodes: Node[]; edges: Edge[]; center?: string | null }) {
  const nav = useNavigate();
  const [pos, setPos] = useState<Map<number, Pos>>(new Map());
  const [hover, setHover] = useState<number | null>(null);
  const drag = useRef<number | null>(null);
  const svg = useRef<SVGSVGElement>(null);
  const key = useMemo(() => p.nodes.map((n) => n.id).join(",") + "|" + p.edges.length, [p.nodes, p.edges]);

  useEffect(() => {
    // Fruchterman–Reingold layout: repulsion k²/d between all nodes, attraction d²/k along edges,
    // a temperature that cools each iteration, and a light pull toward the centre.
    const m = new Map<number, Pos>();
    const n = Math.max(1, p.nodes.length);
    const k = Math.sqrt(((W - 80) * (H - 80)) / n) * 0.9;
    let seed = 7;
    const rnd = () => ((seed = (seed * 16807) % 2147483647) / 2147483647);
    p.nodes.forEach((nd) => {
      const c = nd.nickname === p.center;
      m.set(nd.id, { x: c ? W / 2 : 40 + rnd() * (W - 80), y: c ? H / 2 : 40 + rnd() * (H - 80), vx: 0, vy: 0 });
    });
    const ids = [...m.keys()];
    let temp = W / 8;
    for (let it = 0; it < 350; it++) {
      for (const q of m.values()) { q.vx = 0; q.vy = 0; }
      for (let i = 0; i < ids.length; i++) {
        const a = m.get(ids[i])!;
        for (let j = i + 1; j < ids.length; j++) {
          const b = m.get(ids[j])!;
          const dx = a.x - b.x, dy = a.y - b.y;
          const d = Math.max(0.01, Math.sqrt(dx * dx + dy * dy));
          const f = (k * k) / d;
          a.vx += (dx / d) * f; a.vy += (dy / d) * f; b.vx -= (dx / d) * f; b.vy -= (dy / d) * f;
        }
      }
      for (const e of p.edges) {
        const a = m.get(e.source), b = m.get(e.target);
        if (!a || !b) continue;
        const dx = a.x - b.x, dy = a.y - b.y;
        const d = Math.max(0.01, Math.sqrt(dx * dx + dy * dy));
        const f = (d * d) / k;
        a.vx -= (dx / d) * f; a.vy -= (dy / d) * f; b.vx += (dx / d) * f; b.vy += (dy / d) * f;
      }
      for (const [id, q] of m) {
        q.vx += (W / 2 - q.x) * 0.05; q.vy += (H / 2 - q.y) * 0.05;
        const d = Math.max(0.01, Math.sqrt(q.vx * q.vx + q.vy * q.vy));
        const step = Math.min(d, temp);
        if (p.nodes.find((nd) => nd.id === id)?.nickname === p.center) { q.x = W / 2; q.y = H / 2; continue; }
        q.x = Math.min(W - 30, Math.max(30, q.x + (q.vx / d) * step));
        q.y = Math.min(H - 24, Math.max(24, q.y + (q.vy / d) * step));
      }
      temp = Math.max(1, temp * 0.985);
    }
    setPos(m);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);

  const linked = useMemo(() => {
    const s = new Set<number>();
    if (hover == null) return s;
    for (const e of p.edges) {
      if (e.source === hover) s.add(e.target);
      if (e.target === hover) s.add(e.source);
    }
    return s;
  }, [hover, p.edges]);

  const toSvg = (ev: React.PointerEvent) => {
    const r = svg.current!.getBoundingClientRect();
    return { x: ((ev.clientX - r.left) / r.width) * W, y: ((ev.clientY - r.top) / r.height) * H };
  };
  const radius = (n: Node) => 5 + Math.min(12, Math.sqrt(n.degree) * 2) + ((n.score ?? 0) / 100) * 6;

  return (
    <div className="graph">
      <svg ref={svg} viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Trader relationship graph"
           onPointerMove={(ev) => {
             if (drag.current == null) return;
             const { x, y } = toSvg(ev);
             setPos((old) => { const m = new Map(old); const q = m.get(drag.current!); if (q) m.set(drag.current!, { ...q, x, y }); return m; });
           }}
           onPointerUp={() => { drag.current = null; }}>
        <defs>
          <marker id="arrow" viewBox="0 0 10 10" refX="10" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
            <path d="M0,0 L10,5 L0,10 z" className="arrowhead" />
          </marker>
        </defs>
        {p.edges.map((e, i) => {
          const a = pos.get(e.source), b = pos.get(e.target);
          if (!a || !b) return null;
          const on = hover != null && (e.source === hover || e.target === hover);
          const dx = b.x - a.x, dy = b.y - a.y, d = Math.sqrt(dx * dx + dy * dy) || 1;
          const tn = p.nodes.find((n) => n.id === e.target);
          const rr = tn ? radius(tn) + 2 : 8;
          return (
            <line key={i} x1={a.x} y1={a.y} x2={b.x - (dx / d) * rr} y2={b.y - (dy / d) * rr}
                  className={`edge ${e.kind === "COUNTERPARTY" ? "cp" : ""} ${on ? "on" : hover != null ? "dim" : ""}`}
                  markerEnd={e.kind === "FOLLOWS" ? "url(#arrow)" : undefined} />
          );
        })}
        {p.nodes.map((n) => {
          const q = pos.get(n.id);
          if (!q) return null;
          const dim = hover != null && hover !== n.id && !linked.has(n.id);
          return (
            <g key={n.id} transform={`translate(${q.x},${q.y})`} className={`node c-${n.classification.toLowerCase()} ${dim ? "dim" : ""}`}
               onPointerEnter={() => setHover(n.id)} onPointerLeave={() => setHover(null)}
               onPointerDown={(ev) => { drag.current = n.id; (ev.target as Element).setPointerCapture?.(ev.pointerId); }}
               onDoubleClick={() => nav(`/t/${encodeURIComponent(n.nickname)}`)}
               onClick={(ev) => { if (ev.detail === 1 && !ev.shiftKey) nav(`/t/${encodeURIComponent(n.nickname)}`); }}
               style={{ cursor: "pointer" }}>
              <circle r={radius(n)} className={n.nickname === p.center ? "center" : ""} />
              {(hover === n.id || linked.has(n.id) || n.nickname === p.center || p.nodes.length <= 60 || (n.score ?? 0) >= 60) && (
                <text y={-radius(n) - 4} textAnchor="middle">{n.nickname}</text>
              )}
              <title>{`${n.nickname} · ${n.classification} · score ${n.score ?? "—"} · ${n.degree} links`}</title>
            </g>
          );
        })}
      </svg>
    </div>
  );
}
