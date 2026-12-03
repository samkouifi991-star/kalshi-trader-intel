"""Performance analysis from a trader's PUBLIC trade history (pure functions, no I/O).

Facts about Kalshi Social trade records (verified live, 2026-10):

* ``price_dollars`` is the YES price for YES and NO takers alike.
* ``taker_side`` is the outcome side the TAKER gained, whatever ``taker_action`` says. The maker
  gained the opposite side.
* A party's nickname is printed only when their activity is public.

Positions are reconstructed per market as one signed quantity (+YES / −NO) with average cost.
Realized P&L comes only from (a) contracts sold back and (b) positions held to a FINAL market
result. Open positions are valued separately (``open_valuation``) and never mixed into realized
P&L. Fees are not public, so all P&L is gross of fees. Anything that cannot be computed is
``None`` ("unavailable"), never a made-up number.
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

EPS = 1e-9


# ===================================================================================== helpers


def parse_ts(v: Any) -> float | None:
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v) / (1000.0 if v > 1e12 else 1.0)
    if isinstance(v, str) and v:
        s = v.strip().replace("Z", "+00:00")
        try:
            dt = datetime.fromisoformat(s)
        except ValueError:
            return None
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return dt.timestamp()
    return None


def _f(v: Any) -> float | None:
    if isinstance(v, bool) or v is None:
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def wilson_lower(k: int, n: int, z: float = 1.645) -> float | None:
    if n <= 0:
        return None
    p = k / n
    d = 1 + z * z / n
    c = p + z * z / (2 * n)
    a = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return max(0.0, (c - a) / d)


_CATEGORY_PREFIXES: list[tuple[str, str]] = [
    # crypto
    ("KXBTC", "Crypto"), ("KXETH", "Crypto"), ("KXSOL", "Crypto"), ("KXXRP", "Crypto"), ("KXDOGE", "Crypto"),
    ("BTC", "Crypto"), ("ETH", "Crypto"),
    # sports
    ("KXNBA", "Sports"), ("KXWNBA", "Sports"), ("KXNFL", "Sports"), ("KXMLB", "Sports"), ("KXNHL", "Sports"),
    ("KXNCAA", "Sports"), ("KXMLS", "Sports"), ("KXEPL", "Sports"), ("KXUCL", "Sports"), ("KXUFC", "Sports"),
    ("KXATP", "Sports"), ("KXWTA", "Sports"), ("KXPGA", "Sports"), ("KXF1", "Sports"), ("KXNASCAR", "Sports"),
    ("KXLALIGA", "Sports"), ("KXSERIEA", "Sports"), ("KXBUNDES", "Sports"), ("KXLIGUE", "Sports"),
    ("KXSOCCER", "Sports"), ("KXBOX", "Sports"), ("KXCFB", "Sports"), ("KXCBB", "Sports"), ("KXTENNIS", "Sports"),
    ("KXGOLF", "Sports"), ("KXCRICKET", "Sports"), ("KXESPORT", "Sports"), ("KXLOL", "Sports"),
    ("KXCS2", "Sports"), ("KXVALORANT", "Sports"), ("KXMVE", "Sports"),
    # economics / financials
    ("KXFED", "Economics"), ("KXCPI", "Economics"), ("KXGDP", "Economics"), ("KXPAYROLL", "Economics"),
    ("KXJOBLESS", "Economics"), ("KXU3", "Economics"), ("KXRECESS", "Economics"), ("FED", "Economics"),
    ("KXINX", "Financials"), ("KXNASDAQ", "Financials"), ("INX", "Financials"), ("NASDAQ", "Financials"),
    ("KXWTI", "Financials"), ("KXGOLDD", "Financials"), ("KXEURUSD", "Financials"), ("KXUSDJPY", "Financials"),
    ("KXTNOTE", "Financials"),
    # politics
    ("KXPRES", "Politics"), ("KXSENATE", "Politics"), ("KXHOUSE", "Politics"), ("KXGOV", "Politics"),
    ("KXTRUMP", "Politics"), ("KXMAYOR", "Politics"), ("KXELECT", "Politics"), ("PRES", "Politics"),
    ("KXAPPROVAL", "Politics"), ("KXSCOTUS", "Politics"), ("KXCABINET", "Politics"),
    # weather / climate
    ("KXHIGH", "Climate"), ("KXLOW", "Climate"), ("KXRAIN", "Climate"), ("KXSNOW", "Climate"),
    ("KXHURR", "Climate"), ("KXTEMP", "Climate"),
    # culture / tech
    ("KXOSCAR", "Entertainment"), ("KXGRAMMY", "Entertainment"), ("KXEMMY", "Entertainment"),
    ("KXRT", "Entertainment"), ("KXSPOTIFY", "Entertainment"), ("KXBILLBOARD", "Entertainment"),
    ("KXNETFLIX", "Entertainment"), ("KXAI", "Science & Tech"), ("KXOPENAI", "Science & Tech"),
    ("KXSPACEX", "Science & Tech"), ("KXTSLA", "Companies"), ("KXAAPL", "Companies"),
]


def series_of(ticker: str) -> str:
    return ticker.split("-", 1)[0].upper()


def category_of(ticker: str) -> str:
    """Category from the series prefix (INFERRED: Kalshi's API puts categories on series)."""
    s = series_of(ticker)
    for prefix, cat in sorted(_CATEGORY_PREFIXES, key=lambda x: -len(x[0])):
        if s.startswith(prefix):
            return cat
    return "Other"


# ===================================================================================== fills


@dataclass(slots=True)
class Fill:
    trade_id: str
    ticker: str
    ts: float
    side: str  # outcome side this trader GAINED: "yes" / "no"
    count: float
    yes_price: float
    role: str  # taker / maker
    action: str | None  # taker_action when this trader is the taker (informational)
    counterparty: str | None

    @property
    def side_price(self) -> float:
        return self.yes_price if self.side == "yes" else 1.0 - self.yes_price

    @property
    def signed(self) -> float:
        return self.count if self.side == "yes" else -self.count


def to_fill(raw: dict[str, Any], nickname: str) -> Fill | None:
    ticker = raw.get("ticker") or raw.get("market_ticker")
    count = _f(raw.get("count_fp")) or _f(raw.get("count"))
    ts = parse_ts(raw.get("create_date") or raw.get("created_time"))
    yes = _f(raw.get("yes_price_dollars")) or _f(raw.get("price_dollars"))
    if yes is None and _f(raw.get("price")) is not None:
        yes = _f(raw.get("price")) / 100.0  # type: ignore[operator]  # integer cents (truncated) fallback
    taker_side = str(raw.get("taker_outcome_side") or raw.get("taker_side") or "").lower()
    if not ticker or not count or count <= 0 or ts is None or yes is None or not 0 < yes < 1:
        return None
    if taker_side not in ("yes", "no"):
        return None
    me = nickname.strip().lower()
    taker = str(raw.get("taker_nickname") or "").strip()
    maker = str(raw.get("maker_nickname") or "").strip()
    if taker.lower() == me and maker.lower() != me:
        role, side, cp = "taker", taker_side, maker or None
        action = str(raw.get("taker_action") or "").lower() or None
    elif maker.lower() == me and taker.lower() != me:
        role, side, cp, action = "maker", ("no" if taker_side == "yes" else "yes"), taker or None, None
    else:
        return None
    tid = str(raw.get("trade_id") or f"{ticker}|{ts}|{count}|{yes}")
    return Fill(tid, str(ticker), ts, side, count, yes, role, action, cp)


# ===================================================================================== positions


@dataclass(slots=True)
class Lifecycle:
    ticker: str
    side: str
    opened_ts: float
    cost: float = 0.0  # dollars paid for contracts bought (entry)
    bought: float = 0.0
    proceeds: float = 0.0
    sold: float = 0.0
    realized: float = 0.0
    max_qty: float = 0.0
    closed_ts: float | None = None
    close_kind: str | None = None  # SOLD / SETTLED
    fills: int = 0

    @property
    def avg_entry(self) -> float | None:
        return self.cost / self.bought if self.bought > EPS else None


@dataclass(slots=True)
class MarketBook:
    net: float = 0.0
    avg: float = 0.0  # average entry price of the held side
    life: Lifecycle | None = None
    baseline_unknown: bool = False


def _close(book: MarketBook, qty: float, exit_price: float, ts: float, kind: str, closed: list[Lifecycle]) -> None:
    lc = book.life
    pnl = qty * (exit_price - book.avg)
    if lc is not None:
        lc.realized += pnl
        lc.proceeds += qty * exit_price
        lc.sold += qty
    book.net = book.net - qty if book.net > 0 else book.net + qty
    if abs(book.net) < EPS:
        book.net = 0.0
        if lc is not None:
            lc.closed_ts, lc.close_kind = ts, kind
            closed.append(lc)
        book.life = None
        book.avg = 0.0


def reconstruct(fills: list[Fill], history_complete: bool) -> tuple[list[Lifecycle], dict[str, MarketBook], int]:
    """Replay fills oldest-first. Returns closed lifecycles, open books, skipped fills.

    When the fetched history does not reach the trader's first trade, a market whose first
    observed fill is a taker SELL is reducing a position opened before our window: its fills
    are excluded (counted in ``skipped``) instead of being misread as new positions.
    """
    books: dict[str, MarketBook] = defaultdict(MarketBook)
    closed: list[Lifecycle] = []
    skipped = 0
    seen_markets: set[str] = set()
    for f in sorted(fills, key=lambda x: (x.ts, x.trade_id)):
        b = books[f.ticker]
        if f.ticker not in seen_markets:
            seen_markets.add(f.ticker)
            if not history_complete and f.role == "taker" and f.action == "sell":
                b.baseline_unknown = True
        if b.baseline_unknown:
            skipped += 1
            continue
        d = f.signed
        held_yes = b.net > 0
        if abs(b.net) < EPS or (b.net > 0) == (d > 0):
            if b.life is None:
                b.life = Lifecycle(f.ticker, f.side, f.ts)
            q0 = abs(b.net)
            b.avg = (q0 * b.avg + f.count * f.side_price) / (q0 + f.count)
            b.net += d
            b.life.cost += f.count * f.side_price
            b.life.bought += f.count
            b.life.max_qty = max(b.life.max_qty, abs(b.net))
            b.life.fills += 1
            continue
        # reducing / closing / flipping: the trader sold the held side at its side price
        exit_price = f.yes_price if held_yes else 1.0 - f.yes_price
        qty = min(abs(b.net), f.count)
        if b.life is not None:
            b.life.fills += 1
        _close(b, qty, exit_price, f.ts, "SOLD", closed)
        rest = f.count - qty
        if rest > EPS:
            b.life = Lifecycle(f.ticker, f.side, f.ts, cost=rest * f.side_price, bought=rest, max_qty=rest, fills=1)
            b.avg = f.side_price
            b.net = rest if f.side == "yes" else -rest
    return closed, dict(books), skipped


# ===================================================================================== metrics


@dataclass(slots=True)
class MarketResult:
    status: str | None
    settlement_value: float | None  # YES payout in dollars, when final
    last_price: float | None
    close_ts: float | None

    @property
    def final(self) -> bool:
        return (self.status or "").lower() in ("finalized", "settled") and self.settlement_value is not None


@dataclass(slots=True)
class Analysis:
    metrics: dict[str, Any]
    open_tickers: list[str] = field(default_factory=list)


def _week(ts: float) -> str:
    d = datetime.fromtimestamp(ts, tz=UTC).isocalendar()
    return f"{d.year}-W{d.week:02d}"


def analyze(raw_trades: list[dict[str, Any]], nickname: str, markets: dict[str, MarketResult], now: float,
            history_complete: bool) -> Analysis:
    fills, seen = [], set()
    for t in raw_trades:
        f = to_fill(t, nickname)
        if f is not None and f.trade_id not in seen:
            seen.add(f.trade_id)
            fills.append(f)
    closed, books, skipped = reconstruct(fills, history_complete)

    # settle positions held to a FINAL result; value the rest separately
    open_cost = priced_cost = priced_value = 0.0
    open_n = unresolved = 0
    open_tickers: list[str] = []
    for ticker, b in books.items():
        if abs(b.net) < EPS or b.baseline_unknown:
            continue
        m = markets.get(ticker)
        if m is not None and m.final:
            payout = m.settlement_value if b.net > 0 else 1.0 - m.settlement_value  # type: ignore[operator]
            _close(b, abs(b.net), payout, m.close_ts or now, "SETTLED", closed)
            continue
        open_n += 1
        open_tickers.append(ticker)
        cost = abs(b.net) * b.avg
        open_cost += cost
        if m is not None and m.last_price is not None:
            px = m.last_price if b.net > 0 else 1.0 - m.last_price
            priced_value += abs(b.net) * px
            priced_cost += cost
        else:
            unresolved += 1

    volume = sum(f.count * f.side_price for f in fills)
    n = len(closed)
    realized = sum(c.realized for c in closed)
    closed_cost = sum(c.cost for c in closed)
    wins = sum(1 for c in closed if c.realized > EPS)
    losses = sum(1 for c in closed if c.realized < -EPS)
    holds = [(c.closed_ts - c.opened_ts) / 3600 for c in closed if c.closed_ts is not None]
    entries = [c.avg_entry for c in closed if c.avg_entry is not None]

    by_cat: dict[str, dict[str, float]] = defaultdict(lambda: {"pnl": 0.0, "n": 0, "wins": 0, "cost": 0.0})
    by_series: dict[str, dict[str, float]] = defaultdict(lambda: {"pnl": 0.0, "n": 0, "wins": 0, "cost": 0.0})
    for c in closed:
        for key, agg in ((category_of(c.ticker), by_cat), (series_of(c.ticker), by_series)):
            a = agg[key]
            a["pnl"] += c.realized
            a["n"] += 1
            a["wins"] += 1 if c.realized > EPS else 0
            a["cost"] += c.cost

    ordered = sorted(closed, key=lambda c: c.closed_ts or 0.0)
    peak = cum = dd = 0.0
    for c in ordered:
        cum += c.realized
        peak = max(peak, cum)
        dd = max(dd, peak - cum)
    weekly: dict[str, float] = defaultdict(float)
    for c in ordered:
        weekly[_week(c.closed_ts or now)] += c.realized
    weeks = sorted(weekly.items())
    active_weeks = len(weeks)
    pos_weeks = sum(1 for _, v in weeks if v > EPS)
    recent_cut = now - 30 * 86400
    recent = [c for c in closed if (c.closed_ts or 0) >= recent_cut]
    prior = [c for c in closed if (c.closed_ts or 0) < recent_cut]
    recent_cost = sum(c.cost for c in recent)
    prior_cost = sum(c.cost for c in prior)
    ts_all = [f.ts for f in fills]
    first_ts, last_ts = (min(ts_all), max(ts_all)) if ts_all else (None, None)
    maker = sum(1 for f in fills if f.role == "maker")
    counterparties: dict[str, int] = defaultdict(int)
    for f in fills:
        if f.counterparty:
            counterparties[f.counterparty] += 1

    def rnd(x: float | None, nd: int = 2) -> float | None:
        return None if x is None else round(x, nd)

    metrics: dict[str, Any] = {
        "computed_ts": now,
        "basis": "public trade history, gross of fees",
        "history_complete": history_complete,
        "trades_sampled": len(fills),
        "fills_excluded_unknown_baseline": skipped,
        "first_trade_ts": first_ts,
        "last_trade_ts": last_ts,
        "span_days": rnd((last_ts - first_ts) / 86400, 1) if first_ts and last_ts else None,
        "volume_dollars": rnd(volume),
        "markets_traded": len({f.ticker for f in fills}),
        "maker_share": rnd(maker / len(fills), 3) if fills else None,
        "closed_positions": n,
        "realized_pnl": rnd(realized) if n else None,
        "closed_cost": rnd(closed_cost) if n else None,
        "roi": rnd(realized / closed_cost, 4) if closed_cost > EPS else None,
        "wins": wins,
        "losses": losses,
        "win_rate": rnd(wins / n, 4) if n else None,
        "win_rate_lcb90": rnd(wilson_lower(wins, n), 4) if n else None,
        "avg_position_cost": rnd(closed_cost / n) if n else None,
        "avg_entry_price": rnd(sum(entries) / len(entries), 4) if entries else None,
        "avg_holding_hours": rnd(sorted(holds)[len(holds) // 2] if holds else None, 2),
        "mean_holding_hours": rnd(sum(holds) / len(holds), 2) if holds else None,
        "largest_win": rnd(max(c.realized for c in closed)) if wins else None,
        "largest_loss": rnd(min(c.realized for c in closed)) if losses else None,
        "max_drawdown": rnd(dd) if n else None,
        "active_weeks": active_weeks,
        "positive_weeks": pos_weeks,
        "weekly_consistency": rnd(pos_weeks / active_weeks, 3) if active_weeks else None,
        "weekly_pnl": [{"week": w, "pnl": round(v, 2)} for w, v in weeks[-52:]],
        "recent_30d": {"pnl": rnd(sum(c.realized for c in recent)) if recent else None, "n": len(recent),
                       "roi": rnd(sum(c.realized for c in recent) / recent_cost, 4) if recent_cost > EPS else None},
        "prior": {"pnl": rnd(sum(c.realized for c in prior)) if prior else None, "n": len(prior),
                  "roi": rnd(sum(c.realized for c in prior) / prior_cost, 4) if prior_cost > EPS else None},
        "open_positions": open_n,
        "open_cost": rnd(open_cost) if open_n else None,
        # unrealized P&L of OPEN positions marked at the last traded price: NOT realized profit
        "open_valuation": rnd(priced_value - priced_cost) if open_n and unresolved < open_n else None,
        "open_unpriced": unresolved,
        "by_category": {k: {"pnl": round(v["pnl"], 2), "n": int(v["n"]),
                            "win_rate": round(v["wins"] / v["n"], 3) if v["n"] else None,
                            "roi": round(v["pnl"] / v["cost"], 4) if v["cost"] > EPS else None}
                        for k, v in sorted(by_cat.items(), key=lambda kv: -kv[1]["pnl"])},
        "top_series": [{"series": k, "pnl": round(v["pnl"], 2), "n": int(v["n"])}
                       for k, v in sorted(by_series.items(), key=lambda kv: -kv[1]["n"])[:8]],
        "top_counterparties": sorted(counterparties.items(), key=lambda kv: -kv[1])[:10],
    }
    return Analysis(metrics, open_tickers)
