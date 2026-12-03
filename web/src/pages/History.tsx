import { useState } from "react";
import { Table } from "../components/Table";
import { Loading, PageTitle, Pager, Panel, Tag, Trader } from "../components/ui";
import { qs } from "../lib/api";
import { dateTime } from "../lib/format";
import { useApi } from "../lib/hooks";

const KIND: Record<string, string> = {
  CLASS_CHANGE: "classification", NEW_ON_BOARD: "entered leaderboard", RANK_UP: "rank up", RANK_DOWN: "rank down",
  LEFT_BOARD: "left leaderboard", STRONG_CONNECTION: "strong connection", NETWORK_RISING: "network rising",
  NETWORK_EXPANDED: "network expanded", INACCESSIBLE: "inaccessible", ENDPOINT: "data access", BOARD_IGNORED: "data access",
  FOLLOWERS_SURGE: "followers surge",
};

function Report({ r }: { r: any }) {
  const [open, setOpen] = useState(false);
  const b = r.body ?? {};
  return (
    <div className={`report ${r.significant ? "" : "quiet"}`}>
      <div className="row-between" onClick={() => setOpen(!open)} style={{ cursor: "pointer" }}>
        <span><Tag tone={r.kind === "DAILY" ? "info" : undefined}>{r.kind.toLowerCase()}</Tag> {dateTime(r.period_start)} → {dateTime(r.period_end)}</span>
        <span className="muted">{open ? "hide" : "details"}</span>
      </div>
      <pre className="summary">{r.summary}</pre>
      {open && (
        <div className="grid g2">
          {([["most_promising_discoveries", "Most promising discoveries"], ["newly_profitable", "Newly identified profitable"], ["moving_up", "Moving up"],
            ["moving_down", "Moving down"], ["declining", "Declining"], ["important_changes", "Important changes"]] as const).map(([k, label]) => (
            (b[k] ?? []).length > 0 && (
              <div key={k}><h4>{label}</h4><ul className="events">
                {b[k].map((x: any, i: number) => <li key={i}>{x.nickname && <Trader nickname={x.nickname} />} {x.message ?? (x.score != null ? `score ${x.score} · ${String(x.classification).toLowerCase()}` : "")}</li>)}
              </ul></div>
            )))}
          {(b.interesting_connections ?? []).length > 0 && <div><h4>Connections</h4><ul className="events">
            {b.interesting_connections.map((c: any, i: number) => <li key={i}><Trader nickname={c.follower} /> follows <Trader nickname={c.followed} /></li>)}</ul></div>}
          {b.assessment_check && <div><h4>Self-check of earlier ratings</h4><div className="muted">{b.assessment_check.evaluated ? `${b.assessment_check.still_strong} of ${b.assessment_check.evaluated} still rated strong; average score change ${b.assessment_check.avg_score_change}` : b.assessment_check.note}</div></div>}
        </div>
      )}
    </div>
  );
}

export function HistoryPage() {
  const [kind, setKind] = useState("");
  const [imp, setImp] = useState(2);
  const [page, setPage] = useState(1);
  const [rkind, setRkind] = useState("");
  const ev = useApi<any>(`/api/history${qs({ kind, min_importance: imp, page })}`, 30000);
  const reps = useApi<any>(`/api/reports${qs({ kind: rkind })}`, 60000);
  return (
    <>
      <PageTitle title="Research History" sub="What the agent discovered and learned, and its hourly and daily reports" />
      <Panel title="Reports" right={<span className="tabs">{["", "HOURLY", "DAILY"].map((k) => <button key={k} className={`btn small ${rkind === k ? "primary" : ""}`} onClick={() => setRkind(k)}>{k ? k.toLowerCase() : "all"}</button>)}</span>}>
        {!reps.data ? <Loading error={reps.error} /> : reps.data.items.length === 0 ? <div className="muted">The first report is written an hour after the agent starts.</div> :
          reps.data.items.map((r: any) => <Report key={r.id} r={r} />)}
      </Panel>
      <Panel title="Findings" right={<span className="row">
        <select className="input" value={kind} onChange={(e) => { setKind(e.target.value); setPage(1); }}>
          <option value="">All kinds</option>{Object.keys(ev.data?.kinds ?? {}).map((k) => <option key={k} value={k}>{KIND[k] ?? k.toLowerCase()} ({ev.data.kinds[k]})</option>)}
        </select>
        <select className="input" value={imp} onChange={(e) => { setImp(+e.target.value); setPage(1); }}>
          <option value={1}>everything</option><option value={2}>notable</option><option value={3}>important only</option>
        </select>
        {ev.data && <Pager page={ev.data.page} pages={ev.data.pages} total={ev.data.total} onPage={setPage} />}
      </span>} flush>
        {!ev.data ? <Loading error={ev.error} /> : (
          <Table rows={ev.data.items} rowKey={(r: any) => r.id} empty="Nothing recorded yet."
                 cols={[
                   { key: "ts", label: "When", render: (r: any) => <span className="muted">{dateTime(r.ts)}</span> },
                   { key: "k", label: "Kind", render: (r: any) => <Tag tone={r.importance >= 3 ? "info" : undefined}>{KIND[r.kind] ?? r.kind.toLowerCase()}</Tag> },
                   { key: "who", label: "Trader", render: (r: any) => <Trader nickname={r.nickname} /> },
                   { key: "m", label: "Finding", render: (r: any) => r.message },
                 ]} />
        )}
      </Panel>
      {ev.data?.errors?.length > 0 && (
        <Panel title="Recent errors" flush>
          <Table rows={ev.data.errors} rowKey={(r: any) => r.id}
                 cols={[{ key: "ts", label: "When", render: (r: any) => dateTime(r.ts) }, { key: "c", label: "Where", render: (r: any) => `${r.component} · ${r.kind}` },
                        { key: "m", label: "Error", render: (r: any) => <span className="neg small">{r.message}</span> }]} />
        </Panel>
      )}
    </>
  );
}
