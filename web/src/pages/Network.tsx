import { useState } from "react";
import { useSearchParams } from "react-router-dom";
import { NetworkGraph } from "../components/NetworkGraph";
import { Loading, PageTitle, Panel } from "../components/ui";
import { qs } from "../lib/api";
import { useApi } from "../lib/hooks";

export function NetworkPage() {
  const [sp, setSp] = useSearchParams();
  const center = sp.get("center") ?? "";
  const [input, setInput] = useState(center);
  const [cp, setCp] = useState(false);
  const [depth, setDepth] = useState(1);
  const { data, error } = useApi<any>(`/api/network${qs({ center: center || undefined, depth, limit: 200, kinds: cp ? "FOLLOWS,COUNTERPARTY" : "FOLLOWS" })}`);
  return (
    <>
      <PageTitle title="Social Network" sub="Who follows whom among discovered traders. Click a trader to open their profile; drag to rearrange." />
      <div className="filters">
        <input className="input" placeholder="Center on a username (blank = strongest traders)" value={input}
               onChange={(e) => setInput(e.target.value)} onKeyDown={(e) => e.key === "Enter" && setSp(input ? { center: input } : {})} />
        <button className="btn" onClick={() => setSp(input ? { center: input } : {})}>Show</button>
        <select className="input" value={depth} onChange={(e) => setDepth(+e.target.value)} disabled={!center}>
          <option value={1}>1 hop</option><option value={2}>2 hops</option>
        </select>
        <label className="row"><input type="checkbox" checked={cp} onChange={(e) => setCp(e.target.checked)} /> include trade counterparties</label>
        <span className="grow" />
        <span className="legend">
          {["elite", "promising", "watchlist", "declining", "unverified"].map((c) => <span key={c} className={`node-key c-${c}`}><i />{c}</span>)}
        </span>
      </div>
      {!data ? <Loading error={error} /> : (
        <Panel title={`${data.nodes.length} traders · ${data.edges.length} relationships`}>
          {data.nodes.length === 0 ? <div className="empty">No relationships collected yet. They appear once follower/following lists are readable or trades name counterparties.</div>
            : <NetworkGraph nodes={data.nodes} edges={data.edges} center={center || null} />}
          <div className="muted small">Arrows point from follower to followed. Node size grows with score and number of links. Relationships are discovery signals, not proof of skill.</div>
        </Panel>
      )}
    </>
  );
}
