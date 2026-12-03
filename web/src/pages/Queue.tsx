import { useState } from "react";
import { Table } from "../components/Table";
import { ClassBadge, Loading, PageTitle, Pager, Panel, Trader } from "../components/ui";
import { qs } from "../lib/api";
import { ago, dateTime, num } from "../lib/format";
import { useApi } from "../lib/hooks";

export function QueuePage() {
  const [state, setState] = useState("PENDING");
  const [task, setTask] = useState("");
  const [page, setPage] = useState(1);
  const { data, error } = useApi<any>(`/api/queue${qs({ state, task, page })}`, 10000);
  const st = useApi<any>("/api/overview", 10000).data;
  const w = st?.worker?.data;
  return (
    <>
      <PageTitle title="Discovery Queue" sub="Profiles waiting for investigation, highest priority first" />
      {w && (
        <div className="callout">
          Agent: {Object.values(w.workers ?? {}).join(" · ") || "starting"} · {num(w.limiter?.rate, 2)} req/s (max {w.limiter?.max_rate}) ·
          {" "}{num(w.limiter?.used_24h)} / {num(w.limiter?.daily_budget)} requests in 24h · {num(w.limiter?.http_429)} rate-limit replies · {w.rss_mb} MB
        </div>
      )}
      <div className="filters">
        {["PENDING", "RUNNING", "DONE", "FAILED"].map((s) => (
          <button key={s} className={`btn small ${state === s ? "primary" : ""}`} onClick={() => { setState(s); setPage(1); }}>
            {s.toLowerCase()} {data?.counts ? `(${data.counts.filter((c: any) => c.state === s && (!task || c.task === task)).reduce((a: number, c: any) => a + c.n, 0)})` : ""}
          </button>
        ))}
        <select className="input" value={task} onChange={(e) => { setTask(e.target.value); setPage(1); }}>
          <option value="">All tasks</option><option value="INVESTIGATE">investigate profile</option><option value="EXPAND">read follower/following lists</option>
        </select>
      </div>
      {!data ? <Loading error={error} /> : (
        <Panel title={`${data.total} ${state.toLowerCase()}`} right={<Pager page={data.page} pages={data.pages} total={data.total} onPage={setPage} />} flush>
          <Table rows={data.items} rowKey={(r: any) => r.id}
                 cols={[
                   { key: "p", label: "Priority", right: true, render: (r: any) => <b>{num(r.priority, 1)}</b> },
                   { key: "t", label: "Task", render: (r: any) => r.task === "EXPAND" ? "read lists" : "investigate" },
                   { key: "who", label: "Trader", render: (r: any) => <Trader nickname={r.profile.nickname} url={r.profile.profile_url} /> },
                   { key: "c", label: "Class", render: (r: any) => <ClassBadge c={r.profile.classification} /> },
                   { key: "why", label: "Why", render: (r: any) => <span className="muted">{r.reason}</span> },
                   { key: "d", label: "Depth", right: true, render: (r: any) => r.profile.depth },
                   { key: "when", label: state === "PENDING" ? "Queued" : "Finished", render: (r: any) => <span className="muted">{ago(state === "PENDING" ? r.enqueued_ts : r.finished_ts)}</span> },
                   { key: "nb", label: "Not before", render: (r: any) => r.not_before_ts > Date.now() / 1000 ? dateTime(r.not_before_ts) : "" },
                   { key: "a", label: "Attempts", right: true, render: (r: any) => r.attempts },
                   { key: "e", label: "Last error", render: (r: any) => <span className="neg small">{r.last_error ?? ""}</span> },
                 ]} />
        </Panel>
      )}
    </>
  );
}
