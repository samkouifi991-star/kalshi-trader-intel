"""The research tasks: leaderboard discovery, feed sampling, endpoint probing, profile
investigation, follower/following expansion and rescoring.

Every task is idempotent and resumable: state lives in the database (profiles, queue, edges,
snapshots), so a crash or restart loses at most the task that was running, which goes back to
the queue (``store.reset_running``).
"""

from __future__ import annotations

import logging
import time
from collections import defaultdict
from typing import Any

from sqlalchemy import func, select

from kintel import scoring
from kintel.analysis import MarketResult, analyze, parse_ts
from kintel.config import Settings, csv
from kintel.db import Database, Edge, LeaderboardEntry, MarketInfo, Profile, ProfileSnapshot, QueueItem
from kintel.kalshi import KalshiPublic
from kintel.store import (
    DEFAULT_PERIOD,
    add_edge,
    count_profiles,
    enqueue,
    event,
    get_or_create,
    get_state,
    log_error,
    pending_count,
    set_state,
    strong_links,
)

log = logging.getLogger(__name__)

MONEY_METRICS = {"projected_pnl", "pnl", "profit", "volume"}
STRONG = ("ELITE", "PROMISING")
ENDPOINT_KINDS = ("followers", "following", "stats")


class Crawler:
    def __init__(self, settings: Settings, db: Database, client: KalshiPublic) -> None:
        self.s = settings
        self.db = db
        self.k = client
        self.endpoints: dict[str, dict[str, Any]] = {}
        self.stats: dict[str, int] = defaultdict(int)

    async def load(self) -> None:
        self.endpoints = await get_state(self.db, "endpoints", {}) or {}

    def endpoint(self, kind: str) -> str | None:
        e = self.endpoints.get(kind) or {}
        return e.get("path") if e.get("status") == "OK" else None

    # =============================================================================== leaderboards
    async def run_leaderboards(self, now: float | None = None) -> dict[str, Any]:
        now = now or time.time()
        metrics = csv(self.s.leaderboard_metrics)
        periods = csv(self.s.leaderboard_periods, keep_empty=True) or [""]
        cats = csv(self.s.leaderboard_categories, keep_empty=True) or [""]
        if "" not in cats:
            cats = [""] + cats
        out = {"boards": 0, "entries": 0, "new_profiles": 0, "ignored": [], "errors": []}
        ignored = set(await get_state(self.db, "ignored_boards", []) or [])
        for metric in metrics:
            default_sig: tuple | None = None
            for cat in cats:
                for period in periods:
                    board = f"{metric}|{period or DEFAULT_PERIOD}|{cat or 'all'}"
                    res = await self.k.leaderboard(metric, period, cat, self.s.leaderboard_limit)
                    if res.error:
                        out["errors"].append(f"{board}: {res.error}")
                        await log_error(self.db, "leaderboard", "FETCH", f"{board}: {res.error}")
                        continue
                    sig = tuple((r.nickname, r.value) for r in res.rows)
                    if period == "" and cat == "":
                        default_sig = sig
                    elif default_sig is not None and sig == default_sig and res.rows:
                        # the parameter was ignored by Kalshi: not separate evidence
                        if board not in ignored:
                            ignored.add(board)
                            async with self.db.tx() as s:
                                event(s, "BOARD_IGNORED", f"Leaderboard {board} returned the same list as the "
                                      f"default board: Kalshi ignores that parameter, so it is skipped.", now,
                                      importance=2)
                        out["ignored"].append(board)
                        continue
                    ignored.discard(board)
                    n_new = await self._store_board(board, metric, period or DEFAULT_PERIOD, cat or "all", res.rows,
                                                    now)
                    out["boards"] += 1
                    out["entries"] += len(res.rows)
                    out["new_profiles"] += n_new
        await set_state(self.db, "ignored_boards", sorted(ignored))
        await set_state(self.db, "last_leaderboard", {"ts": now, **{k: v for k, v in out.items()
                                                                     if k != "errors"}, "errors": out["errors"][:20]})
        return out

    async def _store_board(self, board: str, metric: str, period: str, cat: str, rows: list[Any],
                           now: float) -> int:
        money = metric in MONEY_METRICS
        div = self.s.leaderboard_money_divisor
        new = 0
        async with self.db.tx() as s:
            prev_ts = (await s.execute(select(func.max(LeaderboardEntry.ts))
                                       .where(LeaderboardEntry.board == board))).scalar_one()
            prev: dict[str, int] = {}
            if prev_ts is not None:
                prev = {n: r for n, r in (await s.execute(
                    select(LeaderboardEntry.nickname, LeaderboardEntry.rank)
                    .where(LeaderboardEntry.board == board, LeaderboardEntry.ts == prev_ts))).all()}
            total = await count_profiles(s)
            for r in rows:
                if r.anonymous:
                    s.add(LeaderboardEntry(ts=now, board=board, metric=metric, period=period, category=cat,
                                           rank=r.rank, profile_id=None, nickname="", value_raw=r.value,
                                           value=(r.value / div if money and r.value is not None else r.value)))
                    continue
                p, created = await get_or_create(s, self.s, r.nickname, "LEADERBOARD", now, social_id=r.social_id,
                                                 allow_create=total < self.s.max_profiles)
                if p is None:
                    continue
                total += int(created)
                new += int(created)
                if p.best_rank is None or r.rank < p.best_rank:
                    p.best_rank = r.rank
                s.add(LeaderboardEntry(ts=now, board=board, metric=metric, period=period, category=cat,
                                       rank=r.rank, profile_id=p.id, nickname=p.nickname, value_raw=r.value,
                                       value=(r.value / div if money and r.value is not None else r.value)))
                pr = scoring.investigate_priority("LEADERBOARD", rank=r.rank)
                if created:
                    await enqueue(self.db, s, p.id, "INVESTIGATE", pr, f"leaderboard {board} #{r.rank}", now)
                elif prev_ts is not None and p.nickname not in prev:
                    await enqueue(self.db, s, p.id, "INVESTIGATE", pr, f"entered {board} at #{r.rank}", now,
                                  reopen=True)
                if prev_ts is None:
                    continue
                old = prev.get(p.nickname)
                is_profit = metric == "projected_pnl"
                if old is None:
                    event(s, "NEW_ON_BOARD", f"{p.nickname} entered {board} at #{r.rank}", now, p,
                          importance=2 if is_profit or r.rank <= 25 else 1,
                          data={"board": board, "rank": r.rank})
                elif old - r.rank >= max(10, old // 4) or (r.rank <= 10 < old):
                    event(s, "RANK_UP", f"{p.nickname} rose on {board}: #{old} → #{r.rank}", now, p,
                          importance=2 if is_profit else 1, data={"board": board, "from": old, "to": r.rank})
                elif r.rank - old >= max(10, old // 2):
                    event(s, "RANK_DOWN", f"{p.nickname} fell on {board}: #{old} → #{r.rank}", now, p,
                          importance=2 if is_profit else 1, data={"board": board, "from": old, "to": r.rank})
            if prev_ts is not None:
                now_names = {r.nickname for r in rows}
                for nick, old in prev.items():
                    if nick and nick not in now_names and old <= 50 and metric == "projected_pnl":
                        event(s, "LEFT_BOARD", f"{nick} dropped off {board} (was #{old})", now, None, importance=2,
                              data={"board": board, "from": old, "nickname": nick})
        return new

    # =============================================================================== feed
    async def sample_feed(self, now: float | None = None) -> dict[str, int]:
        """One page of the public trade feed: Kalshi names a party only when their activity is
        public, so every nickname here is a trader with visible activity (a high-value find)."""
        now = now or time.time()
        page = await self.k.trades(None, self.s.feed_page_size)
        if page.visibility != "VISIBLE":
            return {"new": 0}
        new = 0
        async with self.db.tx() as s:
            total = await count_profiles(s)
            for t in page.trades:
                names = [str(t.get(k) or "").strip() for k in ("taker_nickname", "maker_nickname")]
                profs: list[Profile | None] = []
                for nick in names:
                    if not nick:
                        profs.append(None)
                        continue
                    p, created = await get_or_create(s, self.s, nick, "FEED", now,
                                                     allow_create=total < self.s.max_profiles)
                    profs.append(p)
                    if created and p is not None:
                        total += 1
                        new += 1
                        p.trades_visibility = "VISIBLE"
                        await enqueue(self.db, s, p.id, "INVESTIGATE", scoring.investigate_priority("FEED"),
                                      "public trade in the live feed", now)
                if profs[0] is not None and profs[1] is not None:
                    await add_edge(self.db, s, profs[0].id, profs[1].id, "COUNTERPARTY", "FEED", now)
        self.stats["feed_new"] += new
        return {"new": new, "trades": len(page.trades)}

    # =============================================================================== endpoint probe
    async def probe_endpoints(self, now: float | None = None, force: bool = False) -> dict[str, Any]:
        """Find out, a few requests at a time, whether follower/following lists and profile
        stats are publicly readable, and at which path. Results are stored and shown on the
        dashboard. A 401/403 means Kalshi requires a login: recorded, never worked around."""
        now = now or time.time()
        async with self.db.session() as s:
            samples = [p for p, in (await s.execute(
                select(Profile.nickname).where(Profile.status == "OK", Profile.follower_count > 0,
                                               Profile.following_count > 0)
                .order_by(Profile.follower_count.desc()).limit(3))).all()]
            if not samples:
                samples = [p for p, in (await s.execute(
                    select(Profile.nickname).order_by(Profile.best_rank.is_(None), Profile.best_rank).limit(3))).all()]
        if not samples:
            return {"skipped": "no profiles yet"}
        before = {k: (v or {}).get("status") for k, v in self.endpoints.items()}
        paths = {"followers": csv(self.s.followers_paths), "following": csv(self.s.following_paths),
                 "stats": csv(self.s.stats_paths)}
        for kind in ENDPOINT_KINDS:
            cur = self.endpoints.get(kind) or {}
            if not force and cur.get("status") == "OK" and now - (cur.get("checked_ts") or 0) < self.s.probe_interval:
                continue
            result: dict[str, Any] = {"status": "NOT_SUPPORTED", "path": None, "checked_ts": now, "tried": []}
            for path in paths[kind]:
                status = None
                for nick in samples:
                    if kind == "stats":
                        code, data = await self.k.stats(nick, path)
                        status = "OK" if data else ("AUTH_REQUIRED" if code in (401, 403) else
                                                    "NOT_SUPPORTED" if code in (404, 405) else
                                                    "UNRECOGNISED" if code == 200 else "ERROR")
                    else:
                        fl = await self.k.follow_list(nick, path, max_pages=1)
                        status = fl.access
                        if status == "HIDDEN":
                            continue  # that account hides it; try another sample
                    break
                result["tried"].append({"path": path, "status": status})
                if status == "OK":
                    result.update(status="OK", path=path)
                    break
                if status == "AUTH_REQUIRED":
                    result["status"] = "AUTH_REQUIRED"
                elif status in ("UNRECOGNISED", "ERROR", "HIDDEN") and result["status"] == "NOT_SUPPORTED":
                    result["status"] = status
            self.endpoints[kind] = result
        await set_state(self.db, "endpoints", self.endpoints)
        async with self.db.tx() as s:
            for kind in ENDPOINT_KINDS:
                st = (self.endpoints.get(kind) or {}).get("status")
                if st != before.get(kind):
                    msg = {"OK": f"{kind} endpoint is readable at {self.endpoints[kind]['path']}",
                           "AUTH_REQUIRED": f"{kind} lists require a logged-in Kalshi session (not used unless "
                                            f"you configure your own)",
                           "NOT_SUPPORTED": f"no public {kind} endpoint found at the configured paths"}.get(
                        st or "", f"{kind} endpoint status: {st}")
                    event(s, "ENDPOINT", msg, now, importance=3 if st == "OK" else 2,
                          data=self.endpoints.get(kind))
            if any(self.endpoint(k) for k in ("followers", "following")) and not any(
                    before.get(k) == "OK" for k in ("followers", "following")):
                # lists just became readable: expand the most valuable profiles first
                rows = (await s.execute(select(Profile).where(Profile.status == "OK")
                                        .order_by(Profile.score.desc().nulls_last()).limit(500))).scalars().all()
                for p in rows:
                    pr = scoring.expand_priority(p.score, p.classification, p.best_rank, p.follower_count,
                                                 p.following_count)
                    if (p.follower_count or p.following_count) and pr >= self.s.expand_min_priority:
                        await enqueue(self.db, s, p.id, "EXPAND", pr, "follower lists became readable", now,
                                      reopen=True)
        return self.endpoints

    # =============================================================================== investigate
    async def investigate(self, profile_id: int, now: float | None = None) -> dict[str, Any]:
        now = now or time.time()
        async with self.db.session() as s:
            p = await s.get(Profile, profile_id)
        if p is None:
            return {"skipped": "missing"}
        nick = p.nickname
        prof = await self.k.profile(nick)
        if prof.status == "NOT_FOUND":
            async with self.db.tx() as s:
                p = await s.get(Profile, profile_id)
                p.status, p.last_investigated_ts, p.updated_ts = "NOT_FOUND", now, now
                event(s, "INACCESSIBLE", f"{nick}: profile not found (renamed or deleted)", now, p)
            return {"status": "NOT_FOUND"}
        if prof.status != "OK":
            raise RuntimeError(f"profile {nick}: {prof.status} {prof.error or ''}".strip())

        # public activity (only what the owner shows publicly)
        trades: list[dict[str, Any]] = []
        visibility = "UNKNOWN"
        complete = False
        cursor: str | None = None
        for i in range(self.s.trades_max_pages):
            page = await self.k.trades(nick, self.s.trades_page_size, cursor)
            if page.visibility == "HIDDEN":
                visibility = "HIDDEN"
                break
            if page.visibility != "VISIBLE":
                if i == 0:
                    visibility = "UNKNOWN"
                break
            visibility = "VISIBLE"
            trades.extend(page.trades)
            cursor = page.cursor
            if not cursor or not page.trades:
                complete = True
                break

        stats = None
        spath = self.endpoint("stats")
        if spath:
            _, stats = await self.k.stats(nick, spath)

        metrics = None
        if visibility == "VISIBLE" and trades:
            first = analyze(trades, nick, {}, now, complete)
            results = await self._market_results(first.open_tickers, now)
            metrics = analyze(trades, nick, results, now, complete).metrics

        async with self.db.tx() as s:
            p = await s.get(Profile, profile_id)
            f = prof.fields
            old_followers = p.follower_count
            for k in ("follower_count", "following_count", "posts_count", "profile_view_count", "joined_at",
                      "top_categories", "description"):
                if f.get(k) is not None:
                    setattr(p, k, f[k])
            if f.get("social_id"):
                p.social_id = f["social_id"]
            p.status = "OK"
            p.trades_visibility = visibility
            if stats:
                p.stats = {**stats, "ts": now}
            if metrics is not None:
                p.metrics = metrics
            p.last_investigated_ts = now
            p.investigations += 1
            p.consecutive_errors = 0
            p.last_error = None
            p.updated_ts = now
            if p.investigations == 1 and visibility == "HIDDEN":
                event(s, "INACCESSIBLE", f"{nick} hides trading activity (privacy setting respected)", now, p)

            # counterparties named on this trader's public trades are public traders too
            if trades:
                await self._counterparties(s, p, trades, now)
            lb = await self.leaderboard_summary(s, [p.id], now)
            await self._apply_score(s, p, lb.get(p.id), now, snapshot=True)
            if old_followers and p.follower_count and p.follower_count >= old_followers * 1.5 and \
                    p.follower_count - old_followers >= 25:
                event(s, "FOLLOWERS_SURGE", f"{nick}: followers {old_followers} → {p.follower_count}", now, p, 2)
            # next steps
            ex = scoring.expand_priority(p.score, p.classification, p.best_rank, p.follower_count, p.following_count)
            recently = p.last_expanded_ts and now - p.last_expanded_ts < scoring.REEXPAND_SECONDS.get(
                p.classification, 30 * 86400)
            if (p.follower_count or p.following_count) and ex >= self.s.expand_min_priority and not recently \
                    and p.depth < self.s.max_depth + 1:
                await enqueue(self.db, s, p.id, "EXPAND", ex, f"{p.classification.lower()} · score {p.score}", now,
                              reopen=True)
        self.stats["investigated"] += 1
        return {"status": "OK", "visibility": visibility, "trades": len(trades)}

    async def _counterparties(self, s: Any, p: Profile, trades: list[dict[str, Any]], now: float) -> None:
        names: dict[str, int] = defaultdict(int)
        me = p.nickname.lower()
        for t in trades:
            for k in ("taker_nickname", "maker_nickname"):
                n = str(t.get(k) or "").strip()
                if n and n.lower() != me:
                    names[n] += 1
        total = await count_profiles(s)
        for nick, cnt in sorted(names.items(), key=lambda kv: -kv[1])[:50]:
            q, created = await get_or_create(s, self.s, nick, "COUNTERPARTY", now, via=p,
                                             allow_create=total < self.s.max_profiles and p.depth < self.s.max_depth)
            if q is None:
                continue
            await add_edge(self.db, s, p.id, q.id, "COUNTERPARTY", "TRADES", now)
            if created:
                total += 1
                q.trades_visibility = "VISIBLE"
                await enqueue(self.db, s, q.id, "INVESTIGATE",
                              scoring.investigate_priority("COUNTERPARTY", parent_score=p.score,
                                                           parent_class=p.classification, depth=q.depth),
                              f"counterparty of {p.nickname} ({cnt} trades)", now)

    async def _market_results(self, tickers: list[str], now: float) -> dict[str, MarketResult]:
        out: dict[str, MarketResult] = {}
        if not tickers:
            return out
        async with self.db.session() as s:
            rows = (await s.execute(select(MarketInfo).where(MarketInfo.ticker.in_(tickers)))).scalars().all()
        fresh: set[str] = set()
        for m in rows:
            out[m.ticker] = MarketResult(m.status, m.settlement_value, m.last_price, m.close_ts)
            final = (m.status or "") in ("finalized", "settled") and m.settlement_value is not None
            if final or now - m.updated_ts < 3600:
                fresh.add(m.ticker)
        need = [t for t in tickers if t not in fresh]
        for i in range(0, len(need), 100):
            batch = need[i:i + 100]
            got = await self.k.markets(batch)
            if got is None:
                continue
            async with self.db.tx() as s:
                for m in got:
                    tk = m.get("ticker")
                    if not tk:
                        continue

                    def num(k: str, m: dict[str, Any] = m) -> float | None:
                        try:
                            return float(m[k]) if m.get(k) not in (None, "") else None
                        except (TypeError, ValueError):
                            return None
                    row = {"ticker": tk, "status": m.get("status"), "result": m.get("result") or None,
                           "settlement_value": num("settlement_value_dollars"),
                           "last_price": num("last_price_dollars"),
                           "close_ts": parse_ts(m.get("settlement_ts") or m.get("close_time")),
                           "title": m.get("title"), "updated_ts": now}
                    if row["settlement_value"] is None and m.get("status") in ("finalized", "settled") and \
                            m.get("result") in ("yes", "no"):
                        row["settlement_value"] = 1.0 if m["result"] == "yes" else 0.0
                    await s.execute(self.db.upsert(MarketInfo, row, ["ticker"]))
                    out[tk] = MarketResult(row["status"], row["settlement_value"], row["last_price"], row["close_ts"])
        return out

    # =============================================================================== expand
    async def expand(self, profile_id: int, now: float | None = None) -> dict[str, Any]:
        """Read the follower and following lists and queue every newly found account with a
        priority: followers with visible activity hints, links to several strong traders, or
        found through historically productive paths go first."""
        now = now or time.time()
        async with self.db.session() as s:
            p = await s.get(Profile, profile_id)
        if p is None:
            return {"skipped": "missing"}
        result: dict[str, Any] = {}
        yields = await get_state(self.db, "yields", {}) or {}
        for direction in ("followers", "following"):
            path = self.endpoint(direction)
            if not path:
                st = (self.endpoints.get(direction) or {}).get("status") or "UNKNOWN"
                async with self.db.tx() as s:
                    q = await s.get(Profile, profile_id)
                    setattr(q, f"{direction}_access", f"ENDPOINT_{st}")
                result[direction] = f"endpoint {st}"
                continue
            fl = await self.k.follow_list(p.nickname, path, p.social_id)
            result[direction] = {"access": fl.access, "entries": len(fl.entries), "complete": fl.complete}
            async with self.db.tx() as s:
                q = await s.get(Profile, profile_id)
                setattr(q, f"{direction}_access", fl.access if fl.complete or fl.access != "OK" else "PARTIAL")
                if fl.access in ("HIDDEN", "AUTH_REQUIRED"):
                    event(s, "INACCESSIBLE", f"{q.nickname}: {direction} list {fl.access.lower()}", now, q)
                if not fl.entries:
                    continue
                await self._store_list(s, q, direction, fl.entries, yields, now)
        async with self.db.tx() as s:
            q = await s.get(Profile, profile_id)
            q.last_expanded_ts = now
        self.stats["expanded"] += 1
        return result

    async def _store_list(self, s: Any, p: Profile, direction: str, entries: list[Any], yields: dict[str, Any],
                          now: float) -> None:
        source = "FOLLOWER" if direction == "followers" else "FOLLOWING"
        total = await count_profiles(s)
        pending = await pending_count(s)
        can_create = p.depth < self.s.max_depth
        created_ids: list[tuple[Profile, Any]] = []
        known_strong_new = 0
        for e in entries:
            q, created = await get_or_create(s, self.s, e.nickname, source, now, via=p, social_id=e.social_id,
                                             allow_create=can_create and total < self.s.max_profiles)
            if q is None:
                continue
            src, dst = (q.id, p.id) if direction == "followers" else (p.id, q.id)
            is_new_edge = await add_edge(self.db, s, src, dst, "FOLLOWS", f"{direction.upper()}_OF", now)
            if created:
                total += 1
                created_ids.append((q, e))
            elif is_new_edge and q.classification in STRONG and p.classification in STRONG:
                known_strong_new += 1
                event(s, "STRONG_CONNECTION", f"{src_name(direction, p, q)} follows {dst_name(direction, p, q)} "
                      f"(both {q.classification.lower()}/{p.classification.lower()})", now, q, 2,
                      data={"a": p.nickname, "b": q.nickname, "direction": direction})
        await s.flush()
        links = await strong_links(s, [q.id for q, _ in created_ids])
        src_yield = (yields.get("by_source") or {}).get(source)
        parent_yield = (yields.get("by_parent") or {}).get(str(p.id))
        for q, e in created_ids:
            if pending >= self.s.queue_max_pending:
                break
            pr = scoring.investigate_priority(source, parent_score=p.score, parent_class=p.classification,
                                              hints=e.hints, strong_links=links.get(q.id, 0), source_yield=src_yield,
                                              parent_yield=parent_yield, depth=q.depth)
            reason = f"follows {p.nickname}" if direction == "followers" else f"followed by {p.nickname}"
            if await enqueue(self.db, s, q.id, "INVESTIGATE", pr, reason, now):
                pending += 1
        if created_ids and p.classification in STRONG:
            event(s, "NETWORK_EXPANDED", f"{p.nickname}: {len(created_ids)} new accounts from the {direction} list",
                  now, p, 1, data={"direction": direction, "new": len(created_ids)})

    # =============================================================================== scoring
    async def leaderboard_summary(self, s: Any, ids: list[int] | None, now: float) -> dict[int, dict[str, Any]]:
        """Leaderboard evidence per profile (``ids=None`` = everyone on any board)."""
        day = func.floor(LeaderboardEntry.ts / 86400)
        q = (select(LeaderboardEntry.profile_id, LeaderboardEntry.metric, LeaderboardEntry.period,
                    func.min(LeaderboardEntry.rank), func.count(func.distinct(day)), func.max(LeaderboardEntry.ts))
             .where(LeaderboardEntry.profile_id.is_not(None), LeaderboardEntry.category == "all")
             .group_by(LeaderboardEntry.profile_id, LeaderboardEntry.metric, LeaderboardEntry.period))
        if ids is not None:
            q = q.where(LeaderboardEntry.profile_id.in_(ids))
        out: dict[int, dict[str, Any]] = defaultdict(lambda: {"boards": {}, "profit_periods": [], "profit_days": 0})
        profit_days_q = (select(LeaderboardEntry.profile_id, func.count(func.distinct(day)))
                         .where(LeaderboardEntry.profile_id.is_not(None), LeaderboardEntry.metric == "projected_pnl")
                         .group_by(LeaderboardEntry.profile_id))
        if ids is not None:
            profit_days_q = profit_days_q.where(LeaderboardEntry.profile_id.in_(ids))
        for pid, metric, period, best, days, last in (await s.execute(q)).all():
            d = out[pid]
            d["boards"][f"{metric}|{period}"] = {"best_rank": best, "days": days, "last_ts": last}
            if metric == "projected_pnl":
                d["profit_best_rank"] = min(best, d.get("profit_best_rank") or best)
                if now - last < 7 * 86400 and period not in d["profit_periods"]:
                    d["profit_periods"].append(period)
                if period != DEFAULT_PERIOD and now - last < 7 * 86400:
                    d["profit_recent_rank"] = min(best, d.get("profit_recent_rank") or best)
        for pid, days in (await s.execute(profit_days_q)).all():
            out[pid]["profit_days"] = days
        # latest values on the default boards (money metrics converted to dollars; unit UNVERIFIED)
        latest = (select(LeaderboardEntry.profile_id, LeaderboardEntry.metric, LeaderboardEntry.value,
                         LeaderboardEntry.rank, LeaderboardEntry.ts)
                  .where(LeaderboardEntry.period == DEFAULT_PERIOD, LeaderboardEntry.category == "all",
                         LeaderboardEntry.metric.in_(("projected_pnl", "volume")),
                         LeaderboardEntry.profile_id.is_not(None)))
        if ids is not None:
            latest = latest.where(LeaderboardEntry.profile_id.in_(ids))
        else:
            latest = latest.where(LeaderboardEntry.ts >= now - 30 * 86400)
        for pid, metric, value, rank, ts in (await s.execute(latest.order_by(LeaderboardEntry.ts))).all():
            key = "profit" if metric == "projected_pnl" else "volume"
            out[pid][f"{key}_value"] = value
            out[pid][f"{key}_rank"] = rank
            out[pid][f"{key}_ts"] = ts
        return dict(out)

    async def _apply_score(self, s: Any, p: Profile, lb: dict[str, Any] | None, now: float, snapshot: bool,
                           network: tuple[float, dict[str, Any]] | None = None) -> bool:
        if network is not None:
            p.network_score, p.network = network
        res = scoring.score_profile(p.metrics, lb, p.stats, p.network_score, p.classification
                                    if p.classification != "UNVERIFIED" else p.prev_classification, p.peak_score,
                                    self.s.leaderboard_limit)
        changed_class = res.classification != p.classification
        moved = p.score is None or abs((p.score or 0) - res.score) >= 3
        if lb is not None:
            p.leaderboard = lb
        p.score, p.score_components, p.evidence = res.score, {**res.components, "reasons": res.reasons}, res.evidence
        if res.evidence != "NONE":
            p.peak_score = max(p.peak_score or 0.0, res.score)
        if changed_class:
            old = p.classification
            p.prev_classification, p.classification, p.classification_ts = old, res.classification, now
            if res.classification in ("ELITE", "PROMISING", "DECLINING") or old in ("ELITE", "PROMISING"):
                label = {"ELITE": "is now ELITE", "PROMISING": "is now PROMISING",
                         "DECLINING": "is DECLINING"}.get(res.classification, f"moved {old} → {res.classification}")
                event(s, "CLASS_CHANGE", f"{p.nickname} {label} (score {res.score})", now, p,
                      3 if res.classification in ("ELITE", "PROMISING", "DECLINING") else 2,
                      data={"from": old, "to": res.classification, "score": res.score, "reasons": res.reasons})
        if snapshot or changed_class or moved:
            m = p.metrics or {}
            s.add(ProfileSnapshot(profile_id=p.id, ts=now, follower_count=p.follower_count,
                                  following_count=p.following_count, score=p.score, network_score=p.network_score,
                                  classification=p.classification, realized_pnl=m.get("realized_pnl"),
                                  closed_positions=m.get("closed_positions"), best_rank=p.best_rank,
                                  data={"components": res.components, "evidence": res.evidence,
                                        "profit_value": (lb or {}).get("profit_value"),
                                        "profit_rank": (lb or {}).get("profit_rank")}))
        return changed_class

    async def rescore_all(self, now: float | None = None) -> dict[str, Any]:
        """Recompute leaderboard evidence, network scores and classifications for everyone,
        then learn which discovery paths produce strong traders."""
        now = now or time.time()
        async with self.db.session() as s:
            lb = await self.leaderboard_summary(s, None, now)
            rows = (await s.execute(select(Profile.id, Profile.classification, Profile.score))).all()
            cls = {i: (c, sc) for i, c, sc in rows}
            edges = (await s.execute(select(Edge.src_id, Edge.dst_id, Edge.kind))).all()
        followers: dict[int, list[int]] = defaultdict(list)
        following: dict[int, list[int]] = defaultdict(list)
        cps: dict[int, list[int]] = defaultdict(list)
        for a, b, kind in edges:
            if kind == "FOLLOWS":
                following[a].append(b)
                followers[b].append(a)
            else:
                cps[a].append(b)
                cps[b].append(a)
        changed = 0
        ids = [i for i, _, _ in rows]
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            async with self.db.tx() as s:
                profs = (await s.execute(select(Profile).where(Profile.id.in_(chunk)))).scalars().all()
                for p in profs:
                    net = scoring.network_score([cls[x] for x in followers.get(p.id, []) if x in cls],
                                                [cls[x] for x in following.get(p.id, []) if x in cls],
                                                [cls[x] for x in cps.get(p.id, []) if x in cls])
                    old_fq = (p.network or {}).get("follower_quality")
                    if old_fq is not None and net[1].get("follower_quality") is not None and \
                            net[1]["follower_quality"] - old_fq >= 10 and net[1]["followers_known"] >= 5:
                        event(s, "NETWORK_RISING", f"{p.nickname}: followers are getting stronger "
                              f"(avg follower score {old_fq} → {net[1]['follower_quality']})", now, p, 2)
                    if await self._apply_score(s, p, lb.get(p.id), now, snapshot=False, network=net):
                        changed += 1
                        if p.classification in STRONG:
                            ex = scoring.expand_priority(p.score, p.classification, p.best_rank, p.follower_count,
                                                         p.following_count)
                            await enqueue(self.db, s, p.id, "EXPAND", ex, f"became {p.classification.lower()}", now,
                                          reopen=True)
        await self.learn_yields()
        return {"profiles": len(ids), "class_changes": changed}

    async def learn_yields(self) -> dict[str, Any]:
        """Which discovery paths and which parent accounts lead to strong traders."""
        async with self.db.session() as s:
            rows = (await s.execute(select(Profile.first_source, Profile.discovered_via_id, Profile.classification)
                                    .where(Profile.last_investigated_ts.is_not(None)))).all()
        by_src: dict[str, list[int]] = defaultdict(lambda: [0, 0])
        by_parent: dict[int, list[int]] = defaultdict(lambda: [0, 0])
        for src, via, c in rows:
            good = int(c in STRONG)
            by_src[src][0] += good
            by_src[src][1] += 1
            if via is not None:
                by_parent[via][0] += good
                by_parent[via][1] += 1
        # shrink toward the global rate so 1-of-1 does not look like a 100% path
        g_good = sum(v[0] for v in by_src.values())
        g_n = sum(v[1] for v in by_src.values()) or 1
        base = g_good / g_n
        y = {"global": round(base, 4),
             "by_source": {k: round((v[0] + base * 10) / (v[1] + 10), 4) for k, v in by_src.items()},
             "by_parent": {str(k): round((v[0] + base * 5) / (v[1] + 5), 4) for k, v in by_parent.items()
                           if v[1] >= 3},
             "source_counts": {k: {"strong": v[0], "investigated": v[1]} for k, v in by_src.items()}}
        await set_state(self.db, "yields", y)
        return y

    # =============================================================================== revisits
    async def schedule_revisits(self, now: float | None = None) -> int:
        """Re-investigate tracked profiles on a cadence that depends on how interesting they are."""
        now = now or time.time()
        n = 0
        async with self.db.tx() as s:
            done = (await s.execute(select(QueueItem.profile_id).where(
                QueueItem.task == "INVESTIGATE", QueueItem.state.in_(("DONE", "FAILED"))))).scalars().all()
            if not done:
                return 0
            for i in range(0, len(done), 1000):
                profs = (await s.execute(select(Profile).where(Profile.id.in_(done[i:i + 1000]),
                                                               Profile.status != "NOT_FOUND"))).scalars().all()
                for p in profs:
                    every = scoring.REINVESTIGATE_SECONDS.get(p.classification, 7 * 86400)
                    if p.last_investigated_ts is None or now - p.last_investigated_ts >= every:
                        pr = 20.0 + (p.score or 0) * 0.5 + (15.0 if p.classification in STRONG else 0.0)
                        if await enqueue(self.db, s, p.id, "INVESTIGATE", pr, f"scheduled revisit "
                                         f"({p.classification.lower()})", now, reopen=True):
                            n += 1
        return n


def src_name(direction: str, p: Profile, q: Profile) -> str:
    return q.nickname if direction == "followers" else p.nickname


def dst_name(direction: str, p: Profile, q: Profile) -> str:
    return p.nickname if direction == "followers" else q.nickname
