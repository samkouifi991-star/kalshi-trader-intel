import { Link } from "react-router-dom";
import { C } from "../components/cols";
import { LineChart } from "../components/charts";
import { Table } from "../components/Table";
import { Loading, PageTitle, Panel, Stat, Tag, Trader } from "../components/ui";
import { ago, dateTime, day, num } from "../lib/format";
import { useApi } from "../lib/hooks";

const EP_LABEL: Record<string, string> = {
  OK: "readable", AUTH_REQUIRED: "needs login", NOT_SUPPORTED: "not found", UNRECOGNISED: "unrecognised reply",
  ERROR: "error", HIDDEN: "hidden on samples",
};

export function OverviewPage() {
  const { data, error } = useApi<any>("/api/overview", 15000);
  if (!data) return <Loading error={error} />;
  const w = data.worker;
  const up = w && w.age_s < 60;
  const bc = data.by_class ?? {};
  const q = data.queue ?? {};
  let cum = 0;
  const growth = (data.growth ?? []).map((g: any) => ({ x: g.day, y: (cum += g.n), label: day(g.day) }));
  return (
    <>
      <PageTitle title="Overview" sub="Public Kalshi trader profiles discovered, investigated and scored by the research agent"
                 right={<Tag tone={up ? "ok" : "bad"}>{up ? `agent running · ${ago(w.ts)}` : w ? `agent stopped · last seen ${ago(w.ts)}` : "agent has not started"}</Tag>} />
      <div className="stats">
        <Stat k="Discovered profiles" v={num(data.total_profiles)} s={`${num(data.investigated)} investigated`} />
        <Stat k="Active profiles" v={num(data.active_profiles)} s="public trades, checked ≤30d" title="Profiles with visible trading activity investigated in the last 30 days" />
        <Stat k="Promising traders" v={num((bc.PROMISING ?? 0) + (bc.ELITE ?? 0))} s={`${num(bc.ELITE ?? 0)} elite`} cls="pos" />
        <Stat k="New discoveries" v={num(data.new_24h)} s={`${num(data.new_1h)} in the last hour`} />
        <Stat k="Discovery queue" v={num(q.PENDING ?? 0)} s={`${num(q.DONE ?? 0)} done · ${num(q.FAILED ?? 0)} failed`} />
        <Stat k="Relationships" v={num((data.relationships?.FOLLOWS ?? 0) + (data.relationships?.COUNTERPARTY ?? 0))}
              s={`${num(data.relationships?.FOLLOWS ?? 0)} follows · ${num(data.relationships?.COUNTERPARTY ?? 0)} counterparty`} />
      </div>
      <div className="grid g2">
        <Panel title="Top traders" right={<Link to="/watchlist">watchlist →</Link>} flush>
          <Table rows={data.top} rowKey={(r: any) => r.id} empty="No trader has enough evidence yet."
                 cols={[C.trader, C.score, C.cls, C.evidence, C.realized, C.lbProfit]} />
        </Panel>
        <Panel title="Best new discoveries (24h)" flush>
          <Table rows={data.new_discoveries} rowKey={(r: any) => r.id} empty="No new discoveries scored in the last 24 hours."
                 cols={[C.trader, C.score, C.cls, C.source, C.followers]} />
        </Panel>
      </div>
      <div className="grid g2">
        <Panel title="Profiles discovered (cumulative, 30 days)">
          <LineChart points={growth} fmt={(v) => num(v)} label="Cumulative discovered profiles" />
        </Panel>
        <Panel title="What Kalshi lets the agent read">
          <table className="kv">
            <tbody>
              {(["followers", "following", "stats"] as const).map((k) => {
                const e = data.endpoints?.[k];
                return (
                  <tr key={k}>
                    <td>{k === "stats" ? "Profile stats" : k === "followers" ? "Follower lists" : "Following lists"}</td>
                    <td>{e ? <Tag tone={e.status === "OK" ? "ok" : e.status === "AUTH_REQUIRED" ? "warn" : "bad"}>{EP_LABEL[e.status] ?? e.status}</Tag> : <Tag>not probed yet</Tag>}</td>
                    <td className="muted mono">{e?.path ?? ""}</td>
                    <td className="muted">{e ? dateTime(e.checked_ts) : ""}</td>
                  </tr>
                );
              })}
              <tr><td>Trade activity</td><td colSpan={3}>
                <Tag tone="ok">{num(data.by_visibility?.VISIBLE ?? 0)} public</Tag>{" "}
                <Tag tone="bad">{num(data.by_visibility?.HIDDEN ?? 0)} hidden by owner</Tag>{" "}
                <Tag>{num(data.by_visibility?.UNKNOWN ?? 0)} not checked</Tag></td></tr>
              <tr><td>Your Kalshi session</td><td colSpan={3}>{data.settings.session_configured ? <Tag tone="warn">configured</Tag> : <Tag>not used (public data only)</Tag>}</td></tr>
            </tbody>
          </table>
          {data.last_leaderboard && <div className="muted small">Leaderboards last read {ago(data.last_leaderboard.ts)}: {data.last_leaderboard.boards} boards, {data.last_leaderboard.entries} entries{data.last_leaderboard.errors?.length ? `, ${data.last_leaderboard.errors.length} errors` : ""}.</div>}
        </Panel>
      </div>
      <div className="grid g2">
        <Panel title="Recent notable findings" right={<Link to="/history">all →</Link>}>
          {(data.events ?? []).length === 0 && <div className="muted">Nothing notable yet.</div>}
          <ul className="events">
            {(data.events ?? []).map((e: any) => (
              <li key={e.id}><span className="muted">{ago(e.ts)}</span> {e.nickname ? <Trader nickname={e.nickname} /> : null} <span>{e.nickname ? e.message.replace(e.nickname, "").trim() : e.message}</span></li>
            ))}
          </ul>
        </Panel>
        <Panel title="Discovery paths (learned)">
          <table className="kv">
            <thead><tr><th>Found via</th><th className="r">Profiles</th><th className="r">Strong / investigated</th><th className="r">Yield</th></tr></thead>
            <tbody>
              {Object.entries(data.by_source ?? {}).sort((a: any, b: any) => b[1] - a[1]).map(([src, n]: any) => {
                const c = data.yields?.source_counts?.[src];
                const y = data.yields?.by_source?.[src];
                return <tr key={src}><td>{src.toLowerCase()}</td><td className="r">{num(n)}</td>
                  <td className="r">{c ? `${c.strong} / ${c.investigated}` : "—"}</td><td className="r">{y != null ? `${(y * 100).toFixed(1)}%` : "—"}</td></tr>;
              })}
            </tbody>
          </table>
          <div className="muted small">Yield = share of investigated profiles from that path rated Elite or Promising (shrunk toward the overall rate). The agent uses it to prioritise the queue.</div>
        </Panel>
      </div>
    </>
  );
}
