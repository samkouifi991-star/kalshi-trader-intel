"""A scripted Kalshi served through httpx.MockTransport, so tests exercise the real client."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import httpx

T0 = 1_790_000_000.0  # fixed "now" for deterministic tests


def iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


class FakeKalshi:
    def __init__(self) -> None:
        self.boards: dict[str, list[dict[str, Any]]] = {}
        self.period_supported = True
        self.profiles: dict[str, dict[str, Any]] = {}
        self.trades: dict[str, list[dict[str, Any]]] = {}
        self.hidden: set[str] = set()
        self.followers: dict[str, list[str]] = {}
        self.following: dict[str, list[str]] = {}
        self.hidden_lists: set[str] = set()
        self.follow_status: int = 200  # e.g. 401 to simulate "login required"
        self.markets: dict[str, dict[str, Any]] = {}
        self.feed: list[dict[str, Any]] = []
        self.calls: list[str] = []
        self._n = 0

    # ------------------------------------------------------------------ builders
    def trader(self, nick: str, followers: int = 0, following: int = 0) -> None:
        self.profiles[nick] = {"social_profile": {"social_id": f"sid-{nick}", "nickname": nick,
                                                  "follower_count": followers, "following_count": following,
                                                  "posts_count": 0, "joined_at": "2025-01-01",
                                                  "top_categories": ["Sports"]},
                               "inner_circle": {"enabled": False}}

    def trade(self, nick: str, ticker: str, side: str, action: str, side_price: float, count: float, ts: float,
              role: str = "taker", other: str = "") -> None:
        """``nick`` buys/sells ``side`` at ``side_price`` (Kalshi records the taker's gained side)."""
        self._n += 1
        gained = side if action == "buy" else ("no" if side == "yes" else "yes")
        yes_price = side_price if side == "yes" else 1 - side_price
        if role == "taker":
            rec = {"taker_nickname": nick, "maker_nickname": other, "taker_side": gained, "taker_action": action}
        else:
            rec = {"taker_nickname": other, "maker_nickname": nick,
                   "taker_side": "no" if gained == "yes" else "yes", "taker_action": "buy"}
        rec.update({"trade_id": f"t{self._n}", "ticker": ticker, "price_dollars": f"{yes_price:.4f}",
                    "count_fp": f"{count:.2f}", "create_date": iso(ts)})
        self.trades.setdefault(nick, []).insert(0, rec)

    # ------------------------------------------------------------------ server
    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        q = dict(request.url.params)
        self.calls.append(path)

        def ok(body: Any) -> httpx.Response:
            return httpx.Response(200, content=json.dumps(body).encode(), headers={"content-type": "application/json"})

        if path.endswith("/v1/social/leaderboard"):
            period = q.get("time_period", "")
            key = f"{q['metric_name']}|{period if self.period_supported else ''}"
            rows = self.boards.get(key, self.boards.get(f"{q['metric_name']}|", []))
            return ok({"rank_list": rows})
        if path.endswith("/v1/social/profile"):
            p = self.profiles.get(q.get("nickname", ""))
            return ok(p) if p else httpx.Response(404, json={"error": {"code": "not_found"}})
        if path.endswith("/v1/social/trades"):
            nick = q.get("nickname")
            if nick is None:
                return ok({"trades": self.feed, "cursor": ""})
            if nick in self.hidden:
                return ok({"trades": [], "visibility_state": "hidden"})
            items = self.trades.get(nick, [])
            size = int(q.get("page_size", 100))
            start = int(q.get("cursor") or 0)
            page = items[start:start + size]
            nxt = str(start + size) if start + size < len(items) else ""
            return ok({"trades": page, "cursor": nxt, "visibility_state": "visible"})
        if path.endswith("/v1/social/profile/followers") or path.endswith("/v1/social/profile/following"):
            if self.follow_status != 200:
                return httpx.Response(self.follow_status, json={"error": "unauthorized"})
            nick = q.get("nickname", "")
            if nick in self.hidden_lists:
                return ok({"followers": [], "visibility_state": "hidden"})
            src = self.followers if path.endswith("followers") else self.following
            key = "followers" if path.endswith("followers") else "following"
            names = src.get(nick, [])
            size = int(q.get("limit", 100))
            start = int(q.get("cursor") or 0)
            page = [{"nickname": n, "social_id": f"sid-{n}",
                     "follower_count": (self.profiles.get(n) or {}).get("social_profile", {}).get("follower_count", 0)}
                    for n in names[start:start + size]]
            nxt = str(start + size) if start + size < len(names) else ""
            return ok({key: page, "cursor": nxt})
        if path.endswith("/trade-api/v2/markets"):
            tickers = (q.get("tickers") or "").split(",")
            return ok({"markets": [self.markets[t] for t in tickers if t in self.markets], "cursor": ""})
        return httpx.Response(404, json={"error": {"code": "not_found"}})

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handler)


def settled(ticker: str, result: str) -> dict[str, Any]:
    return {"ticker": ticker, "status": "finalized", "result": result,
            "settlement_value_dollars": "1.0000" if result == "yes" else "0.0000", "last_price_dollars": "0.9900",
            "settlement_ts": iso(T0 - 3600), "title": ticker}


def active(ticker: str, last: float) -> dict[str, Any]:
    return {"ticker": ticker, "status": "active", "result": "", "last_price_dollars": f"{last:.4f}", "title": ticker}
