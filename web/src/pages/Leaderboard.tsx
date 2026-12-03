import { useSearchParams } from "react-router-dom";
import { Table } from "../components/Table";
import { ClassBadge, Loading, PageTitle, Panel, Tag, Trader } from "../components/ui";
import { dateTime, num, usd } from "../lib/format";
import { useApi } from "../lib/hooks";
import { qs } from "../lib/api";

const METRIC: Record<string, string> = { projected_pnl: "Profit", volume: "Volume", num_markets_traded: "Markets traded" };

function boardLabel(b: string): string {
  const [m, p, c] = b.split("|");
  return `${METRIC[m] ?? m} · ${p === "default" ? "all time" : p}${c && c !== "all" ? ` · ${c}` : ""}`;
}

function Move({ now, before }: { now: number; before?: number | null }) {
  if (before == null) return <span className="muted">—</span>;
  const d = before - now;
  if (d === 0) return <span className="muted">=</span>;
  return <span className={d > 0 ? "pos" : "neg"}>{d > 0 ? `▲${d}` : `▼${-d}`}</span>;
}

export function LeaderboardPage() {
  const [sp, setSp] = useSearchParams();
  const board = sp.get("board") ?? "";
  const { data, error } = useApi<any>(`/api/leaderboard${qs({ board })}`, 60000);
  if (!data) return <Loading error={error} />;
  const money = (data.board ?? "").startsWith("projected_pnl") || (data.board ?? "").startsWith("volume");
  return (
    <>
      <PageTitle title="Leaderboard" sub={data.ts ? `snapshot ${dateTime(data.ts)} · ${data.snapshots} snapshots recorded` : "no snapshots yet"}
                 right={<select className="input" value={data.board ?? ""} onChange={(e) => setSp({ board: e.target.value })}>
                   {data.boards.map((b: string) => <option key={b} value={b}>{boardLabel(b)}</option>)}
                 </select>} />
      {money && <div className="callout">{data.money_note}</div>}
      <Panel title={data.board ? boardLabel(data.board) : "Leaderboard"} flush>
        <Table rows={data.rows} rowKey={(r: any) => `${r.rank}-${r.nickname}`} empty="The agent has not read this leaderboard yet."
               cols={[
                 { key: "rank", label: "#", right: true, render: (r: any) => r.rank },
                 { key: "trader", label: "Trader", render: (r: any) => <>{<Trader nickname={r.nickname} url={r.profile?.profile_url} />} {r.new && <Tag tone="info">new</Tag>}</> },
                 { key: "value", label: METRIC[(data.board ?? "").split("|")[0]] ?? "Value", right: true,
                   render: (r: any) => (money ? usd(r.value) : num(r.value)) },
                 { key: "d1", label: "vs last", right: true, title: "Rank change since the previous snapshot", render: (r: any) => <Move now={r.rank} before={r.prev_rank} /> },
                 { key: "d7", label: "vs 7d", right: true, title: "Rank change over 7 days", render: (r: any) => <Move now={r.rank} before={r.week_rank} /> },
                 { key: "days", label: "Days on board", right: true, render: (r: any) => num(r.days_on_board) },
                 { key: "score", label: "Score", right: true, render: (r: any) => num(r.profile?.score, 1) },
                 { key: "cls", label: "Class", render: (r: any) => <ClassBadge c={r.profile?.classification} /> },
                 { key: "act", label: "Activity", render: (r: any) => <span className="muted">{(r.profile?.trades_visibility ?? "").toLowerCase()}</span> },
               ]} />
      </Panel>
    </>
  );
}
