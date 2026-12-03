import { useState } from "react";
import { C } from "../components/cols";
import { Table } from "../components/Table";
import { Loading, PageTitle, Pager, Panel } from "../components/ui";
import { api, qs } from "../lib/api";
import { useApi } from "../lib/hooks";

export function DatabasePage() {
  const [q, setQ] = useState("");
  const [cls, setCls] = useState("");
  const [vis, setVis] = useState("");
  const [src, setSrc] = useState("");
  const [sort, setSort] = useState({ key: "score", order: "desc" as "asc" | "desc" });
  const [page, setPage] = useState(1);
  const [add, setAdd] = useState("");
  const [msg, setMsg] = useState<string | null>(null);
  const { data, error, reload } = useApi<any>(`/api/profiles${qs({ q, cls, visibility: vis, source: src, sort: sort.key, order: sort.order, page })}`);
  const onSort = (k: string) => { setSort((s) => ({ key: k, order: s.key === k && s.order === "desc" ? "asc" : "desc" })); setPage(1); };
  return (
    <>
      <PageTitle title="Trader Database" sub="Every public profile the agent has found, searchable" />
      <div className="filters">
        <input className="input" placeholder="Search username…" value={q} onChange={(e) => { setQ(e.target.value); setPage(1); }} />
        <select className="input" value={cls} onChange={(e) => { setCls(e.target.value); setPage(1); }}>
          <option value="">All classes</option>
          {["ELITE", "PROMISING", "WATCHLIST", "DECLINING", "UNVERIFIED"].map((c) => <option key={c} value={c}>{c.toLowerCase()}</option>)}
        </select>
        <select className="input" value={vis} onChange={(e) => { setVis(e.target.value); setPage(1); }}>
          <option value="">Any activity visibility</option><option value="VISIBLE">public activity</option>
          <option value="HIDDEN">hidden activity</option><option value="UNKNOWN">not checked</option>
        </select>
        <select className="input" value={src} onChange={(e) => { setSrc(e.target.value); setPage(1); }}>
          <option value="">Any discovery path</option>
          {["LEADERBOARD", "FOLLOWER", "FOLLOWING", "COUNTERPARTY", "FEED", "MANUAL"].map((s) => <option key={s} value={s}>{s.toLowerCase()}</option>)}
        </select>
        <span className="grow" />
        <input className="input" placeholder="Add a username to investigate" value={add} onChange={(e) => setAdd(e.target.value)} />
        <button className="btn" disabled={!add.trim()} onClick={async () => {
          try { const r = await api("/api/profiles", { method: "POST", json: { nickname: add.trim() } }); setMsg(`${r.nickname} queued for investigation`); setAdd(""); reload(); }
          catch (e: any) { setMsg(e.message); }
        }}>Add</button>
      </div>
      {msg && <div className="callout">{msg}</div>}
      {!data ? <Loading error={error} /> : (
        <Panel title={`${data.total} profiles`} right={<Pager page={data.page} pages={data.pages} total={data.total} onPage={setPage} />} flush>
          <Table rows={data.items} rowKey={(r: any) => r.id} sort={sort} onSort={onSort}
                 cols={[C.trader, C.score, C.cls, C.evidence, C.realized, C.roi, C.n, C.lbProfit, C.rank, C.network, C.followers, C.activity, C.source, C.seen, C.checked]} />
        </Panel>
      )}
    </>
  );
}
