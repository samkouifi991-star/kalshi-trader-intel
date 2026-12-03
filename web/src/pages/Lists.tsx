import { C } from "../components/cols";
import { Table } from "../components/Table";
import { ClassBadge, Loading, PageTitle, Panel } from "../components/ui";
import { ago, num, usd } from "../lib/format";
import { useApi } from "../lib/hooks";

export function WatchlistPage() {
  const { data, error } = useApi<any>("/api/watchlist", 30000);
  const ins = useApi<any>("/api/network/insights", 60000).data;
  if (!data) return <Loading error={error} />;
  const groups = ["ELITE", "PROMISING", "WATCHLIST"].map((c) => [c, data.items.filter((r: any) => r.classification === c)] as const);
  return (
    <>
      <PageTitle title="Watchlist" sub="The most promising traders, by class and score. Rankings are research, not trade signals." />
      {groups.map(([c, rows]) => (
        <Panel key={c} title={<><ClassBadge c={c} /> <span className="muted">{rows.length}</span></>} flush>
          <Table rows={rows} rowKey={(r: any) => r.id} empty="None yet."
                 cols={[C.trader, C.score, C.evidence, C.realized, C.roi, C.win, C.n, C.lbProfit, C.rank, C.network, C.followers, C.checked]} />
        </Panel>
      ))}
      {ins && (
        <div className="grid g2">
          <Panel title="Followed by several strong traders" flush>
            <Table rows={ins.followed_by_several_strong} rowKey={(r: any) => r.id} empty="No such accounts yet."
                   cols={[C.trader, { key: "k", label: "Strong followers", right: true, render: (r: any) => r.strong_count }, C.score, C.cls]} />
          </Panel>
          <Panel title="Following several strong traders" flush>
            <Table rows={ins.follows_several_strong} rowKey={(r: any) => r.id} empty="No such accounts yet."
                   cols={[C.trader, { key: "k", label: "Strong followed", right: true, render: (r: any) => r.strong_count }, C.score, C.cls]} />
          </Panel>
        </div>
      )}
    </>
  );
}

export function DecliningPage() {
  const { data, error } = useApi<any>("/api/declining", 30000);
  if (!data) return <Loading error={error} />;
  return (
    <>
      <PageTitle title="Declining Traders" sub="Previously strong accounts whose recent performance or score has weakened" />
      <Panel flush>
        <Table rows={data.items} rowKey={(r: any) => r.id} empty="No declining traders detected."
               cols={[C.trader, C.score,
                 { key: "peak", label: "Peak score", right: true, render: (r: any) => num(r.peak_score, 1) },
                 { key: "prev", label: "Was", render: (r: any) => <ClassBadge c={r.prev_classification} /> },
                 { key: "since", label: "Declining since", render: (r: any) => <span className="muted">{ago(r.classification_ts)}</span> },
                 { key: "recent", label: "Last 30d P&L", right: true, render: (r: any) => usd(r.recent_pnl, true) },
                 C.realized, C.lbProfit, C.rank]} />
      </Panel>
    </>
  );
}
