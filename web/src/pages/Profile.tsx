import { useState } from "react";
import { useParams } from "react-router-dom";
import { Bars, LineChart } from "../components/charts";
import { C } from "../components/cols";
import { NetworkGraph } from "../components/NetworkGraph";
import { Table } from "../components/Table";
import { Access, ClassBadge, Loading, PageTitle, Pager, Panel, Stat, Tag, Trader } from "../components/ui";
import { api, qs } from "../lib/api";
import { ago, dateTime, day, hours, num, pct, share, signClass, usd } from "../lib/format";
import { useApi } from "../lib/hooks";

const COMP_LABEL: Record<string, string> = {
  long_term: "Long-term profitability", recent: "Recent profitability", consistency: "Consistency",
  return_on_capital: "Return on capital", risk: "Risk / drawdowns", sample: "Sample size",
  specialization: "Market specialization", social: "Social signals (≤5%)",
};

function Connections({ nickname, direction, access }: { nickname: string; direction: string; access?: string }) {
  const [page, setPage] = useState(1);
  const { data } = useApi<any>(`/api/profiles/${encodeURIComponent(nickname)}/connections${qs({ direction, page })}`);
  if (!data) return <div className="muted">Loading…</div>;
  return (
    <>
      <div className="row-between">
        <span>{direction !== "counterparties" && <>List access: <Access a={access ?? data.access} /></>}</span>
        <Pager page={data.page} pages={data.pages} total={data.total} onPage={setPage} />
      </div>
      <Table rows={data.items} rowKey={(r: any) => r.id}
             empty={direction === "counterparties" ? "No named counterparties seen yet." : "No accounts collected from this list yet."}
             cols={[C.trader, C.score, C.cls, C.realized, C.lbProfit, C.followers, C.activity]} />
    </>
  );
}

export function ProfilePage() {
  const { nickname = "" } = useParams();
  const { data, error, reload } = useApi<any>(`/api/profiles/${encodeURIComponent(nickname)}`, 60000);
  const net = useApi<any>(`/api/network${qs({ center: nickname, limit: 80, kinds: "FOLLOWS,COUNTERPARTY" })}`).data;
  const [tab, setTab] = useState("followers");
  const [msg, setMsg] = useState<string | null>(null);
  if (!data) return <Loading error={error} />;
  const p = data.profile;
  const m = p.metrics ?? {};
  const lb = p.leaderboard ?? {};
  const comps = p.score_components ?? {};
  const scorePts = data.snapshots.filter((s: any) => s.score != null).map((s: any) => ({ x: s.ts, y: s.score, label: dateTime(s.ts) }));
  const weekly = (m.weekly_pnl ?? []).map((w: any) => ({ label: w.week, value: w.pnl }));
  let cum = 0;
  const cumPts = (m.weekly_pnl ?? []).map((w: any, i: number) => ({ x: i, y: (cum += w.pnl), label: w.week }));
  const profitBoard = Object.entries(data.leaderboard_history ?? {}).find(([b]) => b.startsWith("projected_pnl|default"));
  const rankPts = profitBoard ? (profitBoard[1] as any[]).map((r) => ({ x: r.ts, y: r.rank, label: day(r.ts) })) : [];
  const cats = Object.entries(m.by_category ?? {}).map(([k, v]: any) => ({ label: `${k} (${v.n})`, value: v.pnl }));
  return (
    <>
      <PageTitle title={p.nickname}
                 sub={<>{p.profile_url && <a href={p.profile_url} target="_blank" rel="noopener noreferrer">Kalshi profile ↗</a>} · found via {p.first_source.toLowerCase()} {data.discovered_via && <>from <Trader nickname={data.discovered_via.nickname} /></>} · {ago(p.first_seen_ts)} · depth {p.depth}</>}
                 right={<span className="row"><ClassBadge c={p.classification} />
                   <button className="btn small" onClick={async () => { await api(`/api/profiles/${encodeURIComponent(p.nickname)}/investigate`, { method: "POST" }); setMsg("Queued at top priority"); reload(); }}>Re-investigate now</button></span>} />
      {msg && <div className="callout">{msg}</div>}
      {p.status === "NOT_FOUND" && <div className="callout neg">Kalshi no longer has a profile with this name (renamed or deleted).</div>}
      <div className="stats">
        <Stat k="Intelligence score" v={num(p.score, 1)} s={`peak ${num(p.peak_score, 1)} · evidence ${(p.evidence ?? "none").toLowerCase()}`} />
        <Stat k="Realized P&L" v={usd(m.realized_pnl, true)} cls={signClass(m.realized_pnl)} s={m.realized_pnl == null ? "unavailable" : `${num(m.closed_positions)} closed · gross of fees`} />
        <Stat k="Open positions (unrealized)" v={usd(m.open_valuation, true)} cls={signClass(m.open_valuation)} s={m.open_positions ? `${m.open_positions} open · marked at last price` : "none observed"} title="Never counted as realized profit" />
        <Stat k="Leaderboard profit" v={usd(lb.profit_value, true)} s={lb.profit_rank ? `#${lb.profit_rank} all-time · incl. open positions` : "not on the profit board"} />
        <Stat k="Network score" v={num(p.network_score, 0)} s={`${p.network?.followed_by_strong ?? 0} strong followers · follows ${p.network?.follows_strong ?? 0} strong`} />
        <Stat k="Followers / following" v={`${num(p.follower_count)} / ${num(p.following_count)}`} s={`${data.known_connections.followers} / ${data.known_connections.following} collected`} />
      </div>
      <div className="grid g2">
        <Panel title="Performance (from public trades)">
          {p.trades_visibility === "HIDDEN" ? <div className="muted">This trader hides their trading activity. That privacy setting is respected: performance comes only from public leaderboards.</div> :
           !p.metrics ? <div className="muted">Not available yet.</div> : (
            <table className="kv"><tbody>
              <tr><td>Trades sampled</td><td>{num(m.trades_sampled)} {m.history_complete ? <Tag tone="ok">full history</Tag> : <Tag tone="warn">most recent only</Tag>}</td></tr>
              <tr><td>Volume</td><td>{usd(m.volume_dollars)} across {num(m.markets_traded)} markets</td></tr>
              <tr><td>Win rate</td><td>{share(m.win_rate)} ({m.wins}W / {m.losses}L) · 90% lower bound {share(m.win_rate_lcb90)}</td></tr>
              <tr><td>Return on capital</td><td className={signClass(m.roi)}>{pct(m.roi)}</td></tr>
              <tr><td>Avg position size</td><td>{usd(m.avg_position_cost)}</td></tr>
              <tr><td>Avg entry price</td><td>{m.avg_entry_price != null ? `${(m.avg_entry_price * 100).toFixed(1)}¢` : "—"}</td></tr>
              <tr><td>Holding period</td><td>median {hours(m.avg_holding_hours)} · mean {hours(m.mean_holding_hours)}</td></tr>
              <tr><td>Largest win / loss</td><td><span className="pos">{usd(m.largest_win, true)}</span> / <span className="neg">{usd(m.largest_loss, true)}</span></td></tr>
              <tr><td>Max drawdown</td><td>{usd(m.max_drawdown)}</td></tr>
              <tr><td>Consistency</td><td>{m.positive_weeks}/{m.active_weeks} profitable weeks</td></tr>
              <tr><td>Last 30 days</td><td className={signClass(m.recent_30d?.pnl)}>{usd(m.recent_30d?.pnl, true)} over {m.recent_30d?.n} closed · ROI {pct(m.recent_30d?.roi)}</td></tr>
              <tr><td>Before that</td><td className={signClass(m.prior?.pnl)}>{usd(m.prior?.pnl, true)} over {m.prior?.n} closed</td></tr>
              <tr><td>Maker share</td><td>{share(m.maker_share)}</td></tr>
              <tr><td>Activity span</td><td>{day(m.first_trade_ts)} → {day(m.last_trade_ts)} ({num(m.span_days, 1)} days)</td></tr>
            </tbody></table>
          )}
        </Panel>
        <Panel title="Score breakdown">
          <table className="kv"><tbody>
            {Object.keys(COMP_LABEL).map((k) => (
              <tr key={k}><td>{COMP_LABEL[k]}</td>
                <td style={{ width: "45%" }}>{comps[k] == null ? <span className="muted">no data</span> :
                  <span className="meter"><span style={{ width: `${comps[k] * 100}%` }} /></span>}</td>
                <td className="r mono">{comps[k] == null ? "" : (comps[k] * 100).toFixed(0)}</td></tr>
            ))}
            <tr><td>Evidence</td><td colSpan={2}>trades: {(comps.evidence_trades ?? "none").toLowerCase()} · leaderboard: {(comps.evidence_leaderboard ?? "none").toLowerCase()} · confidence {share(comps.confidence)}</td></tr>
            <tr><td>Why this class</td><td colSpan={2}>{(comps.reasons ?? []).join("; ") || "—"}</td></tr>
          </tbody></table>
          <div className="muted small">Top categories on Kalshi: {(p.top_categories ?? []).join(", ") || "—"} · Activity <Access a={p.trades_visibility} /></div>
        </Panel>
      </div>
      <div className="grid g2">
        <Panel title="Score history"><LineChart points={scorePts} fmt={(v) => num(v, 0)} label="Score over time" /></Panel>
        <Panel title="Cumulative realized P&L by week"><LineChart points={cumPts} fmt={(v) => usd(v)} zero label="Cumulative realized P&L" /></Panel>
      </div>
      <div className="grid g2">
        <Panel title="All-time profit leaderboard rank"><LineChart points={rankPts} fmt={(v) => (v < 1 ? "" : `#${Math.round(v)}`)} invert label="Leaderboard rank over time" /></Panel>
        <Panel title="Profit by market category">{cats.length ? <Bars bars={cats} fmt={(v) => usd(v, true)} /> : <div className="muted">Not available.</div>}
          {weekly.length > 0 && <div className="muted small">{weekly.length} active weeks</div>}</Panel>
      </div>
      <Panel title="Connections" right={<span className="tabs">
        {[["followers", `Followers (${data.known_connections.followers})`], ["following", `Following (${data.known_connections.following})`],
          ["counterparties", `Counterparties (${data.known_connections.counterparties})`], ["graph", "Graph"]].map(([k, l]) => (
          <button key={k} className={`btn small ${tab === k ? "primary" : ""}`} onClick={() => setTab(k)}>{l}</button>))}
      </span>}>
        {tab === "graph" ? (net ? <NetworkGraph nodes={net.nodes} edges={net.edges} center={p.nickname} /> : <div className="muted">Loading…</div>) :
          <Connections key={tab} nickname={p.nickname} direction={tab} access={tab === "followers" ? p.followers_access : tab === "following" ? p.following_access : undefined} />}
        <div className="muted small">A follow or a shared trade is a discovery signal, not evidence that two traders share a strategy.</div>
      </Panel>
      <div className="grid g2">
        <Panel title="Research log for this trader">
          <ul className="events">{data.events.map((e: any) => <li key={e.id}><span className="muted">{dateTime(e.ts)}</span> {e.message}</li>)}
            {data.events.length === 0 && <li className="muted">No events yet.</li>}</ul>
        </Panel>
        <Panel title="Agent status for this trader">
          <table className="kv"><tbody>
            <tr><td>Last investigated</td><td>{dateTime(p.last_investigated_ts)} ({p.investigations}×)</td></tr>
            <tr><td>Lists last read</td><td>{dateTime(p.last_expanded_ts)}</td></tr>
            {data.queue.map((q: any) => <tr key={q.id}><td>{q.task.toLowerCase()}</td><td>{q.state.toLowerCase()} · priority {num(q.priority, 1)} · {q.reason}{q.not_before_ts > Date.now() / 1000 ? ` · next ${dateTime(q.not_before_ts)}` : ""}</td></tr>)}
            {p.last_error && <tr><td>Last error</td><td className="neg">{p.last_error}</td></tr>}
          </tbody></table>
        </Panel>
      </div>
    </>
  );
}
