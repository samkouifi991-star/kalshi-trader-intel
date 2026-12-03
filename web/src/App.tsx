import { useEffect, useState } from "react";
import { NavLink, Route, Routes } from "react-router-dom";
import { api, onAuthRequired, setToken } from "./lib/api";
import { useLocal } from "./lib/hooks";
import { DatabasePage } from "./pages/Database";
import { HistoryPage } from "./pages/History";
import { LeaderboardPage } from "./pages/Leaderboard";
import { DecliningPage, WatchlistPage } from "./pages/Lists";
import { NetworkPage } from "./pages/Network";
import { OverviewPage } from "./pages/Overview";
import { ProfilePage } from "./pages/Profile";
import { QueuePage } from "./pages/Queue";

const NAV = [
  ["/", "Overview"], ["/leaderboard", "Leaderboard"], ["/traders", "Trader Database"], ["/network", "Social Network"],
  ["/queue", "Discovery Queue"], ["/watchlist", "Watchlist"], ["/declining", "Declining"], ["/history", "Research History"],
] as const;

function Login() {
  const [t, setT] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const submit = async () => {
    setToken(t.trim());
    try { await api("/api/overview"); location.reload(); } catch { setErr("Invalid token"); setToken(null); }
  };
  return (
    <div className="login panel"><div className="ph">Dashboard token</div><div className="pb">
      <p className="muted">Enter the token set in KINTEL_DASHBOARD_TOKEN. It is stored only in this browser.</p>
      <input className="input wide" type="password" value={t} autoFocus onChange={(e) => setT(e.target.value)} onKeyDown={(e) => e.key === "Enter" && submit()} />
      {err && <div className="neg">{err}</div>}
      <div className="r"><button className="btn primary" onClick={submit}>Unlock</button></div>
    </div></div>
  );
}

export default function App() {
  const [needAuth, setNeedAuth] = useState(false);
  const [theme, setTheme] = useLocal<"dark" | "light">("kintel_theme", "dark");
  useEffect(() => { document.documentElement.dataset.theme = theme; }, [theme]);
  useEffect(() => onAuthRequired(() => setNeedAuth(true)), []);
  if (needAuth) return <Login />;
  return (
    <div className="app">
      <header className="top">
        <span className="brand">Trader Intelligence</span>
        <span className="muted small">Kalshi public-profile research · read-only, never trades</span>
        <span className="grow" />
        <button className="btn small" onClick={() => setTheme(theme === "dark" ? "light" : "dark")}>{theme === "dark" ? "☾ dark" : "☀ light"}</button>
      </header>
      <nav className="nav">
        {NAV.map(([to, label]) => <NavLink key={to} to={to} end={to === "/"}>{label}</NavLink>)}
      </nav>
      <main>
        <Routes>
          <Route path="/" element={<OverviewPage />} />
          <Route path="/leaderboard" element={<LeaderboardPage />} />
          <Route path="/traders" element={<DatabasePage />} />
          <Route path="/t/:nickname" element={<ProfilePage />} />
          <Route path="/network" element={<NetworkPage />} />
          <Route path="/queue" element={<QueuePage />} />
          <Route path="/watchlist" element={<WatchlistPage />} />
          <Route path="/declining" element={<DecliningPage />} />
          <Route path="/history" element={<HistoryPage />} />
          <Route path="*" element={<div className="empty">Not found</div>} />
        </Routes>
      </main>
    </div>
  );
}
