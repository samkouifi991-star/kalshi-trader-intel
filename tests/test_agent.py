import json
from pathlib import Path

import httpx
import pytest
from sqlalchemy import func, select, update

from kintel.api import create_app
from kintel.config import Settings
from kintel.crawler import Crawler
from kintel.db import Database, Edge, LeaderboardEntry, Profile, QueueItem, Report
from kintel.kalshi import KalshiPublic, RateLimiter
from kintel.reports import build_report
from kintel.store import reset_running
from kintel.worker import Worker
from tests.fake_kalshi import T0, FakeKalshi, active

FIX = Path(__file__).parent / "fixtures"
DAY = 86400.0


def settings(tmp_path: Path, **kw) -> Settings:
    return Settings(DATABASE_URL=f"sqlite+aiosqlite:///{tmp_path}/t.db", KINTEL_DATA_DIR=str(tmp_path),
                    KINTEL_RPS=1000, KINTEL_LEADERBOARD_PERIODS=",weekly", KINTEL_LEADERBOARD_METRICS="projected_pnl,volume",
                    **kw)


def world() -> FakeKalshi:
    k = FakeKalshi()
    for nick, fo, fg in (("alice", 3, 1), ("bob", 50, 0), ("dave", 1, 1), ("erin", 0, 2), ("frank", 0, 0),
                         ("gina", 0, 0)):
        k.trader(nick, fo, fg)
    k.boards["projected_pnl|"] = [
        {"nickname": "alice", "social_id": "", "value": 500000, "rank": 1, "is_anonymous": False},
        {"nickname": "bob", "social_id": "", "value": 300000, "rank": 2, "is_anonymous": False},
        {"nickname": "", "social_id": "", "value": 100000, "rank": 3, "is_anonymous": True}]
    k.boards["projected_pnl|weekly"] = [
        {"nickname": "bob", "social_id": "", "value": 20000, "rank": 1, "is_anonymous": False}]
    k.boards["volume|"] = [
        {"nickname": "alice", "social_id": "", "value": 9000000, "rank": 1, "is_anonymous": False}]
    # alice: public, profitable, long history (60 closed positions over ~10 weeks)
    for i in range(60):
        t = T0 - (70 - i) * DAY
        tk = f"KXNBA-G{i}"
        k.trade("alice", tk, "yes", "buy", 0.40, 10, t, other="gina" if i == 0 else "")
        k.trade("alice", tk, "yes", "sell", 0.55 if i % 5 else 0.35, 10, t + 3600)
    k.trade("alice", "KXBTC-OPEN", "yes", "buy", 0.50, 4, T0 - DAY)
    k.markets["KXBTC-OPEN"] = active("KXBTC-OPEN", 0.60)
    k.hidden.add("bob")
    k.followers["alice"] = ["dave", "erin"]
    k.following["alice"] = ["bob"]
    k.followers["bob"] = ["alice"]
    k.following["erin"] = ["alice", "frank"]
    k.feed = [{"trade_id": "f1", "ticker": "KXNBA-X", "price_dollars": "0.5000", "count_fp": "1.00",
               "taker_side": "yes", "taker_action": "buy", "taker_nickname": "frank", "maker_nickname": "",
               "create_date": "2026-11-01T00:00:00Z"}]
    return k


async def make(tmp_path: Path, k: FakeKalshi, **kw):
    s = settings(tmp_path, **kw)
    db = Database(s.database_url)
    await db.create_all()
    client = KalshiPublic(s, RateLimiter(1000, 1, 10**6, burst=1000), transport=k.transport())
    return s, db, client, Crawler(s, db, client)


async def drain(w: Worker, max_items: int = 200) -> int:
    n = 0
    while n < max_items:
        q = await w.pick()
        if q is None:
            break
        await w.run_item(q)
        n += 1
    return n


async def test_client_parses_live_fixtures(tmp_path: Path) -> None:
    lb = json.loads((FIX / "social_leaderboard.json").read_text())
    prof = json.loads((FIX / "social_profile.json").read_text())
    hidden = json.loads((FIX / "social_trades_hidden.json").read_text())

    def h(req: httpx.Request) -> httpx.Response:
        p = req.url.path
        body = lb if p.endswith("leaderboard") else prof if p.endswith("profile") else hidden
        return httpx.Response(200, json=body)

    s = settings(tmp_path)
    c = KalshiPublic(s, RateLimiter(1000, 1, 10**6, burst=1000), transport=httpx.MockTransport(h))
    r = await c.leaderboard("projected_pnl")
    assert r.rows[0].rank == 1 and r.rows[0].nickname == "leader_1" and r.rows[0].value == 8237927
    p = await c.profile("public_trader_2")
    assert p.status == "OK" and p.fields["follower_count"] == 275 and p.fields["top_categories"] == ["Sports", "Crypto"]
    t = await c.trades("someone", 10)
    assert t.visibility == "HIDDEN"
    await c.close()


async def test_full_discovery_cycle(tmp_path: Path) -> None:
    k = world()
    s, db, client, c = await make(tmp_path, k)
    w = Worker(s, db, client)
    w.c = c
    out = await c.run_leaderboards(T0)
    assert out["boards"] == 3 and out["new_profiles"] == 2
    await c.probe_endpoints(T0, force=True)
    assert c.endpoint("followers") == "/profile/followers" and c.endpoint("following") == "/profile/following"
    assert c.endpoints["stats"]["status"] == "NOT_SUPPORTED"
    await c.sample_feed(T0)
    processed = await drain(w)
    assert processed > 0
    await c.rescore_all(T0)
    async with db.session() as ss:
        profs = {p.nickname: p for p in (await ss.execute(select(Profile))).scalars()}
        edges = (await ss.execute(select(Edge))).scalars().all()
        lb_rows = (await ss.execute(select(func.count()).select_from(LeaderboardEntry))).scalar_one()
    # recursive discovery: alice (leaderboard) → followers dave, erin → erin's following frank
    assert {"alice", "bob", "dave", "erin", "frank", "gina"} <= set(profs)
    assert profs["dave"].first_source == "FOLLOWER" and profs["dave"].discovered_via_id == profs["alice"].id
    assert profs["gina"].first_source == "COUNTERPARTY"
    follows = {(e.src_id, e.dst_id) for e in edges if e.kind == "FOLLOWS"}
    assert (profs["dave"].id, profs["alice"].id) in follows and (profs["alice"].id, profs["bob"].id) in follows
    assert (profs["erin"].id, profs["frank"].id) in follows
    # privacy respected, performance computed only from public data
    assert profs["bob"].trades_visibility == "HIDDEN" and profs["bob"].metrics is None
    a = profs["alice"]
    assert a.trades_visibility == "VISIBLE" and a.metrics["closed_positions"] == 60
    assert a.metrics["realized_pnl"] == pytest.approx(48 * 1.5 - 12 * 0.5)
    assert a.metrics["open_valuation"] == pytest.approx(0.4) and a.metrics["open_positions"] == 1
    assert a.leaderboard["profit_value"] == pytest.approx(5000.0)  # raw / 100 (unit unverified)
    assert a.evidence == "BOTH" and a.score and a.score > 50
    assert lb_rows == 5  # 3 (incl. anonymous) + 1 weekly + 1 volume
    # second pass: no duplicates, ranks tracked
    k.boards["projected_pnl|"][0], k.boards["projected_pnl|"][1] = (
        {**k.boards["projected_pnl|"][1], "rank": 1}, {**k.boards["projected_pnl|"][0], "rank": 2})
    await c.run_leaderboards(T0 + 3600)
    async with db.session() as ss:
        n_profiles = (await ss.execute(select(func.count()).select_from(Profile))).scalar_one()
        dup_queue = (await ss.execute(select(QueueItem.profile_id, QueueItem.task, func.count())
                                      .group_by(QueueItem.profile_id, QueueItem.task)
                                      .having(func.count() > 1))).all()
    assert n_profiles == len(profs) and not dup_queue
    rep = await build_report(db, "HOURLY", T0 - 1, T0 + 7200)
    assert rep.body["profiles_explored"] >= 0 and isinstance(rep.summary, str)
    await client.close()
    await db.dispose()


async def test_login_required_lists_are_recorded_not_bypassed(tmp_path: Path) -> None:
    k = world()
    k.follow_status = 401
    s, db, client, c = await make(tmp_path, k)
    await c.run_leaderboards(T0)
    await c.probe_endpoints(T0, force=True)
    assert c.endpoints["followers"]["status"] == "AUTH_REQUIRED" and c.endpoint("followers") is None
    w = Worker(s, db, client)
    w.c = c
    await drain(w)
    async with db.session() as ss:
        a = (await ss.execute(select(Profile).where(Profile.nickname == "alice"))).scalar_one()
        n_follow_edges = (await ss.execute(select(func.count()).select_from(Edge)
                                           .where(Edge.kind == "FOLLOWS"))).scalar_one()
    assert n_follow_edges == 0
    assert a.followers_access in ("UNKNOWN", "ENDPOINT_AUTH_REQUIRED")
    await client.close()
    await db.dispose()


async def test_ignored_period_parameter_is_not_counted_twice(tmp_path: Path) -> None:
    k = world()
    k.period_supported = False
    s, db, client, c = await make(tmp_path, k)
    out = await c.run_leaderboards(T0)
    assert out["ignored"] == ["projected_pnl|weekly|all", "volume|weekly|all"] and out["boards"] == 2
    await client.close()
    await db.dispose()


async def test_resume_after_crash_and_retry(tmp_path: Path) -> None:
    k = world()
    s, db, client, c = await make(tmp_path, k)
    await c.run_leaderboards(T0)
    async with db.tx() as ss:
        await ss.execute(update(QueueItem).values(state="RUNNING"))
    assert await reset_running(db) >= 2
    async with db.session() as ss:
        states = {st for st, in (await ss.execute(select(QueueItem.state))).all()}
    assert states == {"PENDING"}
    # a profile that errors is retried later, not lost
    w = Worker(s, db, client)
    w.c = c
    k.profiles.pop("alice")
    k.profiles["alice"] = None  # type: ignore[assignment]

    def broken(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/profile") and req.url.params.get("nickname") == "alice":
            return httpx.Response(500)
        return k.handler(req)
    client.client._transport = httpx.MockTransport(broken)  # noqa: SLF001
    await drain(w)
    async with db.session() as ss:
        q = (await ss.execute(select(QueueItem).join(Profile, Profile.id == QueueItem.profile_id)
                              .where(Profile.nickname == "alice", QueueItem.task == "INVESTIGATE"))).scalar_one()
    assert q.state == "PENDING" and q.not_before_ts > 0 and q.last_error
    await client.close()
    await db.dispose()


async def test_api_pages(tmp_path: Path) -> None:
    k = world()
    s, db, client, c = await make(tmp_path, k)
    w = Worker(s, db, client)
    w.c = c
    await c.run_leaderboards(T0)
    await c.probe_endpoints(T0, force=True)
    await drain(w)
    await c.rescore_all(T0)
    await build_report(db, "DAILY", T0 - DAY, T0 + 10)
    app = create_app(s, db)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as h:
        ov = (await h.get("/api/overview")).json()
        assert ov["total_profiles"] >= 6 and ov["endpoints"]["followers"]["status"] == "OK"
        lb = (await h.get("/api/leaderboard")).json()
        assert lb["board"] == "projected_pnl|default|all" and lb["rows"][0]["nickname"] == "alice"
        db_ = (await h.get("/api/profiles?q=al&sort=score")).json()
        assert db_["items"][0]["nickname"] == "alice"
        prof = (await h.get("/api/profiles/ALICE")).json()  # case-insensitive
        assert prof["profile"]["nickname"] == "alice" and prof["known_connections"]["followers"] == 2
        fol = (await h.get("/api/profiles/alice/connections?direction=followers")).json()
        assert {x["nickname"] for x in fol["items"]} == {"dave", "erin"}
        net = (await h.get("/api/network?center=alice")).json()
        assert len(net["nodes"]) >= 4 and net["edges"]
        for path in ("/api/queue", "/api/queue?state=DONE", "/api/watchlist", "/api/declining", "/api/history",
                     "/api/reports", "/api/network/insights", "/api/network"):
            assert (await h.get(path)).status_code == 200, path
        assert (await h.post("/api/profiles", json={"nickname": "newbie"})).json()["created"] is True
    async with db.session() as ss:
        assert (await ss.execute(select(func.count()).select_from(Report))).scalar_one() == 1
    await client.close()
    await db.dispose()
