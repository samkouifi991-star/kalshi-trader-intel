import { Col } from "./Table";
import { Access, ClassBadge, Trader } from "./ui";
import { ago, num, pct, share, signClass, usd } from "../lib/format";

export const C: Record<string, Col<any>> = {
  trader: { key: "trader", label: "Trader", sort: "nickname", render: (r) => <Trader nickname={r.nickname} url={r.profile_url} /> },
  score: { key: "score", label: "Score", right: true, sort: "score", title: "Trader Intelligence Score 0–100",
    render: (r) => <b>{num(r.score, 1)}</b> },
  cls: { key: "cls", label: "Class", render: (r) => <ClassBadge c={r.classification} /> },
  evidence: { key: "ev", label: "Evidence", title: "Where the performance evidence comes from",
    render: (r) => <span className="muted">{(r.evidence ?? "NONE").toLowerCase()}</span> },
  realized: { key: "rp", label: "Realized P&L", right: true, title: "From public trades; gross of fees",
    render: (r) => <span className={signClass(r.realized_pnl)}>{usd(r.realized_pnl, true)}</span> },
  roi: { key: "roi", label: "ROI", right: true, render: (r) => <span className={signClass(r.roi)}>{pct(r.roi)}</span> },
  win: { key: "win", label: "Win", right: true, render: (r) => share(r.win_rate) },
  n: { key: "n", label: "Closed", right: true, title: "Closed positions observed", render: (r) => num(r.closed_positions) },
  lbProfit: { key: "lbp", label: "Board profit", right: true, title: "Kalshi leaderboard profit (includes open positions)",
    render: (r) => <span className={signClass(r.profit_value)}>{usd(r.profit_value, true)}</span> },
  rank: { key: "rank", label: "Best rank", right: true, sort: "best_rank", render: (r) => (r.best_rank ? `#${r.best_rank}` : "—") },
  network: { key: "net", label: "Network", right: true, sort: "network", title: "Network discovery score (signal only)",
    render: (r) => num(r.network_score, 0) },
  followers: { key: "fol", label: "Followers", right: true, sort: "followers", render: (r) => num(r.follower_count) },
  activity: { key: "vis", label: "Activity", render: (r) => <Access a={r.trades_visibility} /> },
  source: { key: "src", label: "Found via", render: (r) => <span className="muted">{(r.first_source ?? "").toLowerCase()}</span> },
  seen: { key: "seen", label: "First seen", sort: "first_seen", render: (r) => <span className="muted">{ago(r.first_seen_ts)}</span> },
  checked: { key: "chk", label: "Investigated", sort: "investigated", render: (r) => <span className="muted">{ago(r.last_investigated_ts)}</span> },
};
