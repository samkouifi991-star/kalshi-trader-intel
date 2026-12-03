"""Read-only client for Kalshi's PUBLIC data.

Two sources, both unauthenticated by default:

* Kalshi Social (``/v1/social``), the undocumented API behind kalshi.com's profiles and
  leaderboard. Shapes observed live (2026-10, see docs/DATA_SOURCES.md):
    - ``GET /leaderboard?metric_name=&limit=`` → ``{"rank_list": [{nickname, social_id, value,
      rank, is_anonymous}]}``
    - ``GET /profile?nickname=`` → ``{"social_profile": {social_id, nickname, follower_count,
      following_count, posts_count, joined_at, profile_view_count, top_categories, ...}}``
    - ``GET /trades?nickname=&page_size=&cursor=`` → ``{"trades": [...], "cursor",
      "visibility_state": "visible"|"hidden"}``; without nickname: the global public feed.
  Follower / following lists and per-profile stats have NOT been observed: their paths are
  probed (see ``kintel.crawler``) and every answer is classified, never guessed.
* The official Trade API's public market endpoints (``GET /markets?tickers=``) for results.

Rules this client enforces:

* One shared token bucket for every request (``KINTEL_RPS``), a daily request budget, and
  exponential back-off on HTTP 429 that respects ``Retry-After``.
* Privacy: hidden activity, hidden lists and 401/403 are reported as such. The client never
  retries a hidden resource another way, and never sends credentials unless the operator
  configured their OWN session (``KALSHI_SOCIAL_COOKIE`` / ``KALSHI_SOCIAL_BEARER``).
* It has no method that writes anything to Kalshi. There is no order code in this project.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any

import httpx

from kintel.config import Settings

log = logging.getLogger(__name__)

_LIST_KEYS = ("followers", "following", "follows", "users", "social_profiles", "profiles", "items", "results",
              "data")
_TRADE_KEYS = ("trades", "data", "results", "items")


# ===================================================================================== limiter


class RateLimiter:
    """Token bucket with multiplicative decrease on 429 and slow recovery (AIMD)."""

    def __init__(self, rate: float, min_rate: float, daily_budget: int, burst: float = 2.0) -> None:
        self.max_rate = rate
        self.rate = rate
        self.min_rate = min(min_rate, rate)
        self.burst = max(1.0, burst)
        self.tokens = self.burst
        self.last = time.monotonic()
        self.blocked_until = 0.0
        self.lock = asyncio.Lock()
        self.daily_budget = daily_budget
        self.day_window: deque[float] = deque()
        self.total = 0
        self.total_429 = 0
        self.streak_429 = 0
        self.ok_since_increase = 0

    def used_24h(self) -> int:
        cutoff = time.time() - 86400
        while self.day_window and self.day_window[0] < cutoff:
            self.day_window.popleft()
        return len(self.day_window)

    def budget_left(self) -> int:
        return max(0, self.daily_budget - self.used_24h())

    async def acquire(self) -> None:
        async with self.lock:
            while True:
                now = time.monotonic()
                if now < self.blocked_until:
                    await asyncio.sleep(self.blocked_until - now)
                    continue
                self.tokens = min(self.burst, self.tokens + (now - self.last) * self.rate)
                self.last = now
                if self.tokens >= 1.0:
                    self.tokens -= 1.0
                    self.total += 1
                    self.day_window.append(time.time())
                    return
                await asyncio.sleep((1.0 - self.tokens) / self.rate)

    def on_success(self) -> None:
        self.streak_429 = 0
        self.ok_since_increase += 1
        if self.rate < self.max_rate and self.ok_since_increase >= 50:
            self.rate = min(self.max_rate, self.rate * 1.1)
            self.ok_since_increase = 0

    def on_429(self, retry_after: float | None, backoff_max: float) -> float:
        self.total_429 += 1
        self.streak_429 += 1
        self.ok_since_increase = 0
        self.rate = max(self.min_rate, self.rate * 0.5)
        block = max(retry_after or 0.0, min(backoff_max, 2.0 * 2 ** (self.streak_429 - 1)))
        self.blocked_until = max(self.blocked_until, time.monotonic() + block)
        self.tokens = 0.0
        return block

    def stats(self) -> dict[str, Any]:
        return {"rate": round(self.rate, 3), "max_rate": self.max_rate, "requests": self.total,
                "http_429": self.total_429, "used_24h": self.used_24h(), "daily_budget": self.daily_budget}


# ===================================================================================== results


@dataclass(slots=True)
class Resp:
    status: int  # 0 = transport failure
    data: Any = None
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.status == 200 and self.data is not None


@dataclass(slots=True)
class LeaderboardRow:
    rank: int
    nickname: str
    social_id: str | None
    value: float | None
    anonymous: bool


@dataclass(slots=True)
class LeaderboardResult:
    status: int
    rows: list[LeaderboardRow] = field(default_factory=list)
    error: str | None = None


@dataclass(slots=True)
class ProfileResult:
    status: str  # OK / NOT_FOUND / PRIVATE / ERROR
    fields: dict[str, Any] = field(default_factory=dict)
    raw: Any = None
    error: str | None = None


@dataclass(slots=True)
class TradesPage:
    visibility: str  # VISIBLE / HIDDEN / NOT_FOUND / ERROR
    trades: list[dict[str, Any]] = field(default_factory=list)
    cursor: str | None = None
    error: str | None = None


@dataclass(slots=True)
class FollowEntry:
    nickname: str
    social_id: str | None = None
    hints: dict[str, Any] = field(default_factory=dict)  # any public numbers the list carried


@dataclass(slots=True)
class FollowList:
    # OK / HIDDEN / AUTH_REQUIRED / NOT_SUPPORTED / UNRECOGNISED / ERROR / BUDGET
    access: str
    entries: list[FollowEntry] = field(default_factory=list)
    complete: bool = False
    pages: int = 0
    http_status: int | None = None
    error: str | None = None


# ===================================================================================== helpers


def _num(v: Any) -> float | None:
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        try:
            return float(v.strip())
        except ValueError:
            return None
    return None


def _int(v: Any) -> int | None:
    n = _num(v)
    return int(n) if n is not None else None


def find_list(data: Any, keys: tuple[str, ...]) -> list[Any] | None:
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for k in keys:
            if isinstance(data.get(k), list):
                return data[k]
    return None


def cursor_of(data: Any) -> str | None:
    if not isinstance(data, dict):
        return None
    c = data.get("cursor") or data.get("next_cursor")
    return c.strip() or None if isinstance(c, str) else None


def visibility_of(data: Any) -> str | None:
    v = data.get("visibility_state") if isinstance(data, dict) else None
    return v.strip().lower() if isinstance(v, str) else None


def profile_fields(data: Any) -> dict[str, Any]:
    prof = data
    if isinstance(data, dict):
        for k in ("social_profile", "profile"):
            if isinstance(data.get(k), dict):
                prof = data[k]
                break
    if not isinstance(prof, dict):
        return {}
    cats = prof.get("top_categories")
    return {
        "nickname": prof.get("nickname") if isinstance(prof.get("nickname"), str) else None,
        "social_id": str(prof.get("social_id")) if prof.get("social_id") else None,
        "follower_count": _int(prof.get("follower_count")),
        "following_count": _int(prof.get("following_count")),
        "posts_count": _int(prof.get("posts_count")),
        "profile_view_count": _int(prof.get("profile_view_count")),
        "joined_at": str(prof.get("joined_at")) if prof.get("joined_at") else None,
        "top_categories": [str(c) for c in cats if isinstance(c, str)] if isinstance(cats, list) else None,
        "description": prof.get("description") if isinstance(prof.get("description"), str) else None,
    }


_HINT_KEYS = ("follower_count", "following_count", "pnl", "profit", "projected_pnl", "volume",
              "num_markets_traded", "open_interest", "posts_count")


def follow_entry(item: Any) -> FollowEntry | None:
    if not isinstance(item, dict):
        return None
    for d in (item, item.get("social_profile"), item.get("profile"), item.get("user")):
        if isinstance(d, dict) and isinstance(d.get("nickname"), str) and d["nickname"].strip():
            hints = {k: _num(v) for src in (item, d) for k, v in src.items() if k in _HINT_KEYS and _num(v) is not None}
            sid = d.get("social_id") or item.get("social_id")
            return FollowEntry(d["nickname"].strip(), str(sid) if sid else None, hints)
    return None


def stats_fields(data: Any) -> dict[str, float] | None:
    """Numbers from a per-profile stats payload (shape unverified: only known keys are kept)."""
    if not isinstance(data, dict):
        return None
    src = data
    for k in ("metrics", "stats", "social_profile_metrics", "profile_metrics"):
        if isinstance(data.get(k), dict):
            src = data[k]
            break
    keys = ("pnl", "projected_pnl", "realized_pnl", "volume", "open_interest", "num_markets_traded")
    out = {k: _num(src.get(k)) for k in keys if _num(src.get(k)) is not None}
    return out or None


# ===================================================================================== client


class KalshiPublic:
    def __init__(self, settings: Settings, limiter: RateLimiter | None = None,
                 transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.s = settings
        self.limiter = limiter or RateLimiter(settings.rps, settings.min_rps, settings.daily_request_budget)
        headers = {"Accept": "application/json", "User-Agent": settings.user_agent}
        if settings.social_cookie is not None:
            headers["Cookie"] = settings.social_cookie.get_secret_value()
        if settings.social_bearer is not None:
            headers["Authorization"] = "Bearer " + settings.social_bearer.get_secret_value()
        self.client = httpx.AsyncClient(timeout=httpx.Timeout(15.0, connect=6.0), headers=headers,
                                        transport=transport, follow_redirects=False)
        self.errors: dict[str, int] = {}

    async def close(self) -> None:
        await self.client.aclose()

    async def get(self, base: str, path: str, params: dict[str, Any] | list[tuple[str, Any]]) -> Resp:
        url = (self.s.social_url if base == "social" else self.s.trade_api_url).rstrip("/") + path
        for attempt in range(1, 4):
            if self.limiter.budget_left() <= 0:
                return Resp(0, error="daily request budget exhausted")
            await self.limiter.acquire()
            try:
                r = await self.client.get(url, params=params)
            except (httpx.TimeoutException, httpx.TransportError) as e:
                self._err(type(e).__name__)
                if attempt == 3:
                    return Resp(0, error=type(e).__name__)
                await asyncio.sleep(1.5 * attempt)
                continue
            if r.status_code == 429:
                try:
                    ra = float(r.headers.get("retry-after") or 0) or None
                except ValueError:
                    ra = None
                block = self.limiter.on_429(ra, self.s.backoff_max)
                self._err("429")
                log.warning("HTTP 429 on %s: pausing all requests %.0fs (rate now %.2f/s)", path, block,
                            self.limiter.rate)
                if attempt == 3:
                    return Resp(429, error="rate limited")
                continue
            if r.status_code >= 500:
                self._err(str(r.status_code))
                if attempt == 3:
                    return Resp(r.status_code, error=f"HTTP {r.status_code}")
                await asyncio.sleep(2.0 * attempt)
                continue
            self.limiter.on_success()
            body: Any = None
            if r.content:
                try:
                    body = r.json()
                except ValueError:
                    body = None
            if r.status_code != 200:
                self._err(str(r.status_code))
            return Resp(r.status_code, body, None if r.status_code == 200 else f"HTTP {r.status_code}")
        return Resp(0, error="unreachable")

    def _err(self, k: str) -> None:
        self.errors[k] = self.errors.get(k, 0) + 1

    # ------------------------------------------------------------------ leaderboard
    async def leaderboard(self, metric: str, period: str = "", category: str = "",
                          limit: int = 100) -> LeaderboardResult:
        params: dict[str, Any] = {"metric_name": metric, "limit": limit}
        if period:
            params[self.s.leaderboard_period_param] = period
        if category:
            params[self.s.leaderboard_category_param] = category
        r = await self.get("social", self.s.leaderboard_path, params)
        if not r.ok:
            return LeaderboardResult(r.status, error=r.error or "empty body")
        items = find_list(r.data, ("rank_list", "leaderboard", "entries", "results"))
        if items is None:
            return LeaderboardResult(r.status, error="unrecognised leaderboard payload")
        rows: list[LeaderboardRow] = []
        for i, it in enumerate(items):
            if not isinstance(it, dict):
                continue
            nick = it.get("nickname") if isinstance(it.get("nickname"), str) else ""
            anon = bool(it.get("is_anonymous")) or not nick.strip()
            rows.append(LeaderboardRow(rank=_int(it.get("rank")) or i + 1, nickname=nick.strip(),
                                       social_id=str(it["social_id"]) if it.get("social_id") else None,
                                       value=_num(it.get("value")), anonymous=anon))
        return LeaderboardResult(200, rows)

    # ------------------------------------------------------------------ profile
    async def profile(self, nickname: str) -> ProfileResult:
        r = await self.get("social", self.s.profile_path, {"nickname": nickname})
        if r.status == 404:
            return ProfileResult("NOT_FOUND")
        if r.status in (401, 403):
            return ProfileResult("PRIVATE", error=f"HTTP {r.status}")
        if not r.ok or not isinstance(r.data, dict):
            return ProfileResult("ERROR", error=r.error or "unrecognised profile payload")
        f = profile_fields(r.data)
        if not f.get("nickname") and f.get("follower_count") is None:
            return ProfileResult("ERROR", raw=r.data, error="unrecognised profile payload")
        return ProfileResult("OK", f, r.data)

    # ------------------------------------------------------------------ trades
    async def trades(self, nickname: str | None, page_size: int, cursor: str | None = None) -> TradesPage:
        params: dict[str, Any] = {"page_size": page_size}
        if nickname:
            params["nickname"] = nickname
        if cursor:
            params["cursor"] = cursor
        r = await self.get("social", self.s.trades_path, params)
        if r.status == 404:
            return TradesPage("NOT_FOUND")
        if r.status in (401, 403):
            return TradesPage("HIDDEN", error=f"HTTP {r.status}")
        if not r.ok:
            return TradesPage("ERROR", error=r.error or "empty body")
        items = find_list(r.data, _TRADE_KEYS)
        if visibility_of(r.data) == "hidden" and not items:
            return TradesPage("HIDDEN")  # Kalshi: hidden activity is a 200 with an empty list
        if items is None:
            return TradesPage("ERROR", error="unrecognised trades payload")
        return TradesPage("VISIBLE", [t for t in items if isinstance(t, dict)], cursor_of(r.data))

    # ------------------------------------------------------------------ follow lists (unverified)
    async def follow_list(self, nickname: str, path: str, social_id: str | None = None,
                          max_pages: int | None = None) -> FollowList:
        entries: list[FollowEntry] = []
        seen_cursors: set[str] = set()
        cursor: str | None = None
        pages = 0
        for _ in range(max_pages or self.s.follow_max_pages):
            params: dict[str, Any] = {"nickname": nickname, "limit": self.s.follow_page_size,
                                      "page_size": self.s.follow_page_size}
            if social_id:
                params["social_id"] = social_id
            if cursor:
                params["cursor"] = cursor
            r = await self.get("social", path, params)
            pages += 1
            if r.status in (401, 403):
                return FollowList("AUTH_REQUIRED", entries, False, pages, r.status, r.error)
            if r.status in (404, 405):
                return FollowList("NOT_SUPPORTED", entries, False, pages, r.status, r.error)
            if r.status == 0 and r.error and "budget" in r.error:
                return FollowList("BUDGET", entries, False, pages, None, r.error)
            if not r.ok:
                return FollowList("ERROR", entries, False, pages, r.status, r.error)
            items = find_list(r.data, _LIST_KEYS)
            if visibility_of(r.data) == "hidden" and not items:
                return FollowList("HIDDEN", entries, False, pages, 200)
            if items is None:
                return FollowList("UNRECOGNISED", entries, False, pages, 200,
                                  f"keys {sorted(r.data)[:12] if isinstance(r.data, dict) else type(r.data).__name__}")
            for it in items:
                e = follow_entry(it)
                if e is None:
                    return FollowList("UNRECOGNISED", entries, False, pages, 200, "unrecognised list entry")
                entries.append(e)
            cursor = cursor_of(r.data)
            if not cursor or not items:
                return FollowList("OK", entries, True, pages, 200)
            if cursor in seen_cursors:
                return FollowList("OK", entries, False, pages, 200, "cursor repeated")
            seen_cursors.add(cursor)
        return FollowList("OK", entries, False, pages, 200, "page cap reached")

    async def stats(self, nickname: str, path: str) -> tuple[int, dict[str, float] | None]:
        r = await self.get("social", path, {"nickname": nickname})
        return r.status, stats_fields(r.data) if r.ok else None

    # ------------------------------------------------------------------ markets (official, public)
    async def markets(self, tickers: list[str]) -> list[dict[str, Any]] | None:
        r = await self.get("trade", "/markets", {"tickers": ",".join(tickers), "limit": max(1, len(tickers))})
        if not r.ok:
            return None
        items = find_list(r.data, ("markets",))
        return [m for m in items if isinstance(m, dict)] if items is not None else None
