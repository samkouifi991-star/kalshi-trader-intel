"""Dashboard API (read-mostly) + the built web UI.

The only write endpoints add a nickname to investigate or bump a profile's priority.
Nothing here can trade: this project has no order code.
"""

from __future__ import annotations

import hmac
import math
import time
from pathlib import Path
from typing import Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import and_, func, or_, select

from kintel import __version__
from kintel.config import Settings
from kintel.db import (
    Database,
    Edge,
    ErrorLog,
    Heartbeat,
    LeaderboardEntry,
    Profile,
    ProfileSnapshot,
    QueueItem,
    Report,
    ResearchEvent,
    StateKV,
)
from kintel.store import enqueue, find_profile, get_or_create

STRONG = ("ELITE", "PROMISING")
SORTS = {"score": Profile.score, "network": Profile.network_score, "followers": Profile.follower_count,
         "first_seen": Profile.first_seen_ts, "investigated": Profile.last_investigated_ts,
         "best_rank": Profile.best_rank, "nickname": Profile.nickname_lc}


def clean(v: Any) -> Any:
    if isinstance(v, float):
        return None if math.isnan(v) or math.isinf(v) else v
    if isinstance(v, dict):
        return {str(k): clean(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [clean(x) for x in v]
    return v


def row(o: Any, exclude: set[str] | None = None) -> dict[str, Any] | None:
    if o is None:
        return None
    ex = exclude or set()
    return {c.key: clean(getattr(o, c.key)) for c in o.__table__.columns if c.key not in ex}


def brief(p: Profile) -> dict[str, Any]:
    m = p.metrics or {}
    lb = p.leaderboard or {}
    return clean({"id": p.id, "nickname": p.nickname, "profile_url": p.profile_url, "score": p.score,
                  "classification": p.classification, "evidence": p.evidence, "network_score": p.network_score,
                  "follower_count": p.follower_count, "following_count": p.following_count,
                  "trades_visibility": p.trades_visibility, "best_rank": p.best_rank, "status": p.status,
                  "first_source": p.first_source, "first_seen_ts": p.first_seen_ts, "depth": p.depth,
                  "last_investigated_ts": p.last_investigated_ts, "top_categories": p.top_categories,
                  "realized_pnl": m.get("realized_pnl"), "roi": m.get("roi"), "win_rate": m.get("win_rate"),
                  "closed_positions": m.get("closed_positions"), "volume_dollars": m.get("volume_dollars"),
                  "recent_pnl": (m.get("recent_30d") or {}).get("pnl"),
                  "profit_value": lb.get("profit_value"), "profit_rank": lb.get("profit_rank"),
                  "volume_value": lb.get("volume_value"), "peak_score": p.peak_score,
                  "prev_classification": p.prev_classification, "classification_ts": p.classification_ts})


class AddIn(BaseModel):
    nickname: str = Field(min_length=1, max_length=128)


def create_app(settings: Settings, db: Database) -> FastAPI:
    app = FastAPI(title="Kalshi Trader Intelligence", version=__version__, docs_url="/api/docs")
    app.add_middleware(GZipMiddleware, minimum_size=2048)

    def auth(request: Request) -> None:
        if settings.dashboard_token is None:
            return
        h = request.headers.get("authorization", "")
        tok = h[7:] if h.lower().startswith("bearer ") else ""
        if not hmac.compare_digest(tok.encode(), settings.dashboard_token.get_secret_value().encode()):
            raise HTTPException(401, "unauthorized")

    A = [Depends(auth)]

    @app.get("/api/ping")
    async def ping() -> dict[str, Any]:
        return {"ok": True, "version": __version__, "auth_required": settings.dashboard_token is not None}

    # ------------------------------------------------------------------ overview
    @app.get("/api/overview", dependencies=A)
    async def overview() -> dict[str, Any]:
        now = time.time()
        async with db.session() as s:
            total = (await s.execute(select(func.count()).select_from(Profile))).scalar_one()
            by_class = dict((await s.execute(select(Profile.classification, func.count())
                                             .group_by(Profile.classification))).all())
            by_vis = dict((await s.execute(select(Profile.trades_visibility, func.count())
                                           .group_by(Profile.trades_visibility))).all())
            by_src = dict((await s.execute(select(Profile.first_source, func.count())
                                           .group_by(Profile.first_source))).all())
            investigated = (await s.execute(select(func.count()).select_from(Profile)
                                            .where(Profile.last_investigated_ts.is_not(None)))).scalar_one()
            active = (await s.execute(select(func.count()).select_from(Profile).where(
                Profile.metrics.is_not(None), Profile.last_investigated_ts >= now - 30 * 86400))).scalar_one()
            new24 = (await s.execute(select(func.count()).select_from(Profile)
                                     .where(Profile.first_seen_ts >= now - 86400))).scalar_one()
            new1h = (await s.execute(select(func.count()).select_from(Profile)
                                     .where(Profile.first_seen_ts >= now - 3600))).scalar_one()
            edges = dict((await s.execute(select(Edge.kind, func.count()).group_by(Edge.kind))).all())
            queue = dict((await s.execute(select(QueueItem.state, func.count()).group_by(QueueItem.state))).all())
            top = (await s.execute(select(Profile).where(Profile.classification.in_(STRONG))
                                   .order_by(Profile.score.desc()).limit(10))).scalars().all()
            newest = (await s.execute(select(Profile).where(Profile.first_seen_ts >= now - 86400,
                                                            Profile.score.is_not(None))
                                      .order_by(Profile.score.desc()).limit(10))).scalars().all()
            hb = await s.get(Heartbeat, "worker")
            endpoints = await s.get(StateKV, "endpoints")
            yields = await s.get(StateKV, "yields")
            last_lb = await s.get(StateKV, "last_leaderboard")
            ev = (await s.execute(select(ResearchEvent).where(ResearchEvent.importance >= 2)
                                  .order_by(ResearchEvent.ts.desc()).limit(15))).scalars().all()
            growth = (await s.execute(select(func.floor(Profile.first_seen_ts / 86400), func.count())
                                      .where(Profile.first_seen_ts >= now - 30 * 86400)
                                      .group_by(func.floor(Profile.first_seen_ts / 86400)))).all()
        return clean({
            "now": now, "total_profiles": total, "investigated": investigated, "active_profiles": active,
            "new_24h": new24, "new_1h": new1h, "by_class": by_class, "by_visibility": by_vis, "by_source": by_src,
            "relationships": edges, "queue": queue, "top": [brief(p) for p in top],
            "new_discoveries": [brief(p) for p in newest], "events": [row(e) for e in ev],
            "growth": [{"day": int(d) * 86400, "n": n} for d, n in sorted(growth)],
            "worker": None if hb is None else {**row(hb), "age_s": round(now - hb.ts, 1)},
            "endpoints": endpoints.value if endpoints else {}, "yields": yields.value if yields else {},
            "last_leaderboard": last_lb.value if last_lb else None,
            "settings": {"rps": settings.rps, "concurrency": settings.concurrency,
                         "daily_budget": settings.daily_request_budget, "max_depth": settings.max_depth,
                         "session_configured": settings.has_session,
                         "money_divisor": settings.leaderboard_money_divisor},
        })

    # ------------------------------------------------------------------ leaderboard
    @app.get("/api/leaderboard", dependencies=A)
    async def leaderboard(board: str | None = None) -> dict[str, Any]:
        now = time.time()
        async with db.session() as s:
            boards = [b for b, in (await s.execute(select(LeaderboardEntry.board).distinct()
                                                   .order_by(LeaderboardEntry.board))).all()]
            if not boards:
                return {"boards": [], "board": None, "rows": []}
            board = board if board in boards else ("projected_pnl|default|all" if "projected_pnl|default|all"
                                                    in boards else boards[0])
            times = [t for t, in (await s.execute(select(LeaderboardEntry.ts).where(LeaderboardEntry.board == board)
                                                  .distinct().order_by(LeaderboardEntry.ts.desc())))]
            latest = times[0]
            prev = times[1] if len(times) > 1 else None
            wk = next((t for t in times if t <= now - 7 * 86400), None)
            cur = (await s.execute(select(LeaderboardEntry).where(LeaderboardEntry.board == board,
                                                                  LeaderboardEntry.ts == latest)
                                   .order_by(LeaderboardEntry.rank))).scalars().all()

            async def ranks(ts: float | None) -> dict[str, int]:
                if ts is None:
                    return {}
                return {n: r for n, r in (await s.execute(select(LeaderboardEntry.nickname, LeaderboardEntry.rank)
                                                         .where(LeaderboardEntry.board == board,
                                                                LeaderboardEntry.ts == ts))).all() if n}
            pr, wr = await ranks(prev), await ranks(wk)
            appear = dict((await s.execute(select(LeaderboardEntry.profile_id,
                                                  func.count(func.distinct(func.floor(LeaderboardEntry.ts / 86400))))
                                           .where(LeaderboardEntry.board == board)
                                           .group_by(LeaderboardEntry.profile_id))).all())
            ids = [e.profile_id for e in cur if e.profile_id]
            profs = {p.id: p for p in (await s.execute(select(Profile).where(Profile.id.in_(ids)))).scalars()}
        rows_out = []
        for e in cur:
            p = profs.get(e.profile_id) if e.profile_id else None
            rows_out.append({"rank": e.rank, "nickname": e.nickname or None, "value": e.value, "value_raw": e.value_raw,
                             "prev_rank": pr.get(e.nickname), "week_rank": wr.get(e.nickname),
                             "new": prev is not None and e.nickname not in pr, "days_on_board": appear.get(e.profile_id),
                             "profile": brief(p) if p else None})
        return clean({"boards": boards, "board": board, "ts": latest, "prev_ts": prev, "week_ts": wk,
                      "snapshots": len(times), "rows": rows_out,
                      "money_note": f"Money values are raw/{settings.leaderboard_money_divisor:g} (unit unverified). "
                                    f"Kalshi's leaderboard profit includes open positions at recent prices."})

    # ------------------------------------------------------------------ database
    @app.get("/api/profiles", dependencies=A)
    async def profiles(q: str = "", cls: str = "", visibility: str = "", source: str = "",
                       evidence: str = "", sort: str = "score", order: Literal["asc", "desc"] = "desc",
                       page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=200)) -> dict[str, Any]:
        cond = []
        if q:
            cond.append(Profile.nickname_lc.contains(q.strip().lower()))
        if cls:
            cond.append(Profile.classification.in_(cls.upper().split(",")))
        if visibility:
            cond.append(Profile.trades_visibility == visibility.upper())
        if source:
            cond.append(Profile.first_source == source.upper())
        if evidence:
            cond.append(Profile.evidence.in_(evidence.upper().split(",")))
        col = SORTS.get(sort, Profile.score)
        ordering = col.asc().nulls_last() if order == "asc" else col.desc().nulls_last()
        async with db.session() as s:
            base = select(Profile).where(and_(*cond)) if cond else select(Profile)
            total = (await s.execute(select(func.count()).select_from(base.subquery()))).scalar_one()
            items = (await s.execute(base.order_by(ordering, Profile.id).offset((page - 1) * page_size)
                                     .limit(page_size))).scalars().all()
        return {"total": total, "page": page, "pages": max(1, -(-total // page_size)),
                "items": [brief(p) for p in items]}

    @app.post("/api/profiles", dependencies=A)
    async def add_profile(body: AddIn) -> dict[str, Any]:
        now = time.time()
        async with db.tx() as s:
            p, created = await get_or_create(s, settings, body.nickname, "MANUAL", now)
            assert p is not None
            await enqueue(db, s, p.id, "INVESTIGATE", 90.0, "added by you", now, reopen=True)
        return {"nickname": p.nickname, "created": created}

    @app.post("/api/profiles/{nickname}/investigate", dependencies=A)
    async def bump(nickname: str) -> dict[str, Any]:
        now = time.time()
        async with db.tx() as s:
            p = await find_profile(s, nickname)
            if p is None:
                raise HTTPException(404, "profile not found")
            await enqueue(db, s, p.id, "INVESTIGATE", 95.0, "requested from the dashboard", now, reopen=True)
            if p.follower_count or p.following_count:
                await enqueue(db, s, p.id, "EXPAND", 90.0, "requested from the dashboard", now, reopen=True)
        return {"ok": True}

    @app.get("/api/profiles/{nickname}", dependencies=A)
    async def profile(nickname: str) -> dict[str, Any]:
        async with db.session() as s:
            p = await find_profile(s, nickname)
            if p is None:
                raise HTTPException(404, "profile not found")
            snaps = (await s.execute(select(ProfileSnapshot).where(ProfileSnapshot.profile_id == p.id)
                                     .order_by(ProfileSnapshot.ts.desc()).limit(400))).scalars().all()
            lb = (await s.execute(select(LeaderboardEntry.board, LeaderboardEntry.ts, LeaderboardEntry.rank,
                                         LeaderboardEntry.value)
                                  .where(LeaderboardEntry.profile_id == p.id)
                                  .order_by(LeaderboardEntry.ts.desc()).limit(2000))).all()
            ev = (await s.execute(select(ResearchEvent).where(ResearchEvent.profile_id == p.id)
                                  .order_by(ResearchEvent.ts.desc()).limit(50))).scalars().all()
            via = await s.get(Profile, p.discovered_via_id) if p.discovered_via_id else None
            counts = {}
            for k, c in (("followers", Edge.dst_id), ("following", Edge.src_id)):
                counts[k] = (await s.execute(select(func.count()).select_from(Edge).where(
                    Edge.kind == "FOLLOWS", c == p.id))).scalar_one()
            counts["counterparties"] = (await s.execute(select(func.count()).select_from(Edge).where(
                Edge.kind == "COUNTERPARTY", or_(Edge.src_id == p.id, Edge.dst_id == p.id)))).scalar_one()
            queue = (await s.execute(select(QueueItem).where(QueueItem.profile_id == p.id))).scalars().all()
        lb_hist: dict[str, list[dict[str, Any]]] = {}
        for b, ts, rk, val in reversed(lb):
            lb_hist.setdefault(b, []).append({"ts": ts, "rank": rk, "value": val})
        return clean({"profile": {**row(p), **brief(p)}, "snapshots": [row(x) for x in reversed(snaps)],
                      "leaderboard_history": lb_hist, "events": [row(e) for e in ev],
                      "discovered_via": brief(via) if via else None, "known_connections": counts,
                      "queue": [row(q) for q in queue]})

    @app.get("/api/profiles/{nickname}/connections", dependencies=A)
    async def connections(nickname: str, direction: Literal["followers", "following", "counterparties"] = "followers",
                          sort: str = "score", page: int = Query(1, ge=1),
                          page_size: int = Query(50, ge=1, le=200)) -> dict[str, Any]:
        async with db.session() as s:
            p = await find_profile(s, nickname)
            if p is None:
                raise HTTPException(404, "profile not found")
            if direction == "followers":
                ids = select(Edge.src_id).where(Edge.kind == "FOLLOWS", Edge.dst_id == p.id)
            elif direction == "following":
                ids = select(Edge.dst_id).where(Edge.kind == "FOLLOWS", Edge.src_id == p.id)
            else:
                ids = select(Edge.dst_id).where(Edge.kind == "COUNTERPARTY", Edge.src_id == p.id).union(
                    select(Edge.src_id).where(Edge.kind == "COUNTERPARTY", Edge.dst_id == p.id))
            base = select(Profile).where(Profile.id.in_(ids))
            total = (await s.execute(select(func.count()).select_from(base.subquery()))).scalar_one()
            col = SORTS.get(sort, Profile.score)
            items = (await s.execute(base.order_by(col.desc().nulls_last(), Profile.id)
                                     .offset((page - 1) * page_size).limit(page_size))).scalars().all()
        access = p.followers_access if direction == "followers" else p.following_access if \
            direction == "following" else "OK"
        return {"total": total, "page": page, "pages": max(1, -(-total // page_size)), "access": access,
                "items": [brief(x) for x in items]}

    # ------------------------------------------------------------------ network graph
    @app.get("/api/network", dependencies=A)
    async def network(center: str | None = None, depth: int = Query(1, ge=1, le=2),
                      limit: int = Query(150, ge=10, le=600), kinds: str = "FOLLOWS",
                      min_class: str = "") -> dict[str, Any]:
        kind_list = [k for k in kinds.upper().split(",") if k in ("FOLLOWS", "COUNTERPARTY")] or ["FOLLOWS"]
        async with db.session() as s:
            if center:
                c = await find_profile(s, center)
                if c is None:
                    raise HTTPException(404, "profile not found")
                frontier, ids = {c.id}, {c.id}
                for _ in range(depth):
                    rows = (await s.execute(select(Edge.src_id, Edge.dst_id).where(
                        Edge.kind.in_(kind_list), or_(Edge.src_id.in_(frontier), Edge.dst_id.in_(frontier)))
                        .limit(limit * 6))).all()
                    nxt = {a for a, _ in rows} | {b for _, b in rows}
                    frontier = nxt - ids
                    ids |= nxt
                # keep the strongest nodes when the neighbourhood is large
                if len(ids) > limit:
                    keep = (await s.execute(select(Profile.id).where(Profile.id.in_(ids))
                                            .order_by(Profile.score.desc().nulls_last()).limit(limit - 1))).scalars()
                    ids = set(keep) | {c.id}
            else:
                q = select(Profile.id).where(Profile.classification.in_(
                    min_class.upper().split(",") if min_class else ("ELITE", "PROMISING", "WATCHLIST", "DECLINING")))
                ids = set((await s.execute(q.order_by(Profile.score.desc().nulls_last()).limit(limit))).scalars())
            profs = (await s.execute(select(Profile).where(Profile.id.in_(ids)))).scalars().all()
            edges = (await s.execute(select(Edge.src_id, Edge.dst_id, Edge.kind).where(
                Edge.kind.in_(kind_list), Edge.src_id.in_(ids), Edge.dst_id.in_(ids)))).all()
        deg: dict[int, int] = {}
        for a, b, _ in edges:
            deg[a] = deg.get(a, 0) + 1
            deg[b] = deg.get(b, 0) + 1
        return clean({"center": center, "nodes": [{**brief(p), "degree": deg.get(p.id, 0)} for p in profs],
                      "edges": [{"source": a, "target": b, "kind": k} for a, b, k in edges]})

    @app.get("/api/network/insights", dependencies=A)
    async def insights() -> dict[str, Any]:
        """Traders following several strong accounts, and accounts followed by several strong
        traders (discovery signals only)."""
        async with db.session() as s:
            strong = select(Profile.id).where(Profile.classification.in_(STRONG))
            follows_strong = (await s.execute(select(Edge.src_id, func.count()).where(
                Edge.kind == "FOLLOWS", Edge.dst_id.in_(strong)).group_by(Edge.src_id)
                .having(func.count() >= 2).order_by(func.count().desc()).limit(25))).all()
            followed_by_strong = (await s.execute(select(Edge.dst_id, func.count()).where(
                Edge.kind == "FOLLOWS", Edge.src_id.in_(strong)).group_by(Edge.dst_id)
                .having(func.count() >= 2).order_by(func.count().desc()).limit(25))).all()
            ids = {i for i, _ in follows_strong} | {i for i, _ in followed_by_strong}
            profs = {p.id: p for p in (await s.execute(select(Profile).where(Profile.id.in_(ids)))).scalars()}
        return {"follows_several_strong": [{**brief(profs[i]), "strong_count": n} for i, n in follows_strong if i in profs],
                "followed_by_several_strong": [{**brief(profs[i]), "strong_count": n} for i, n in followed_by_strong
                                               if i in profs]}

    # ------------------------------------------------------------------ queue
    @app.get("/api/queue", dependencies=A)
    async def queue(task: str = "", state: str = "PENDING", page: int = Query(1, ge=1),
                    page_size: int = Query(50, ge=1, le=200)) -> dict[str, Any]:
        cond = [QueueItem.state == state.upper()] if state else []
        if task:
            cond.append(QueueItem.task == task.upper())
        async with db.session() as s:
            base = select(QueueItem, Profile).join(Profile, Profile.id == QueueItem.profile_id).where(*cond)
            total = (await s.execute(select(func.count()).select_from(QueueItem).where(*cond))).scalar_one()
            order = (QueueItem.priority.desc(),) if state.upper() in ("PENDING", "") else (
                QueueItem.finished_ts.desc().nulls_last(),)
            rows_ = (await s.execute(base.order_by(*order).offset((page - 1) * page_size).limit(page_size))).all()
            counts = (await s.execute(select(QueueItem.task, QueueItem.state, func.count())
                                      .group_by(QueueItem.task, QueueItem.state))).all()
        return clean({"total": total, "page": page, "pages": max(1, -(-total // page_size)),
                      "counts": [{"task": t, "state": st, "n": n} for t, st, n in counts],
                      "items": [{**row(q), "profile": brief(p)} for q, p in rows_]})

    # ------------------------------------------------------------------ watchlist / declining
    @app.get("/api/watchlist", dependencies=A)
    async def watchlist(limit: int = Query(200, le=500)) -> dict[str, Any]:
        async with db.session() as s:
            items = (await s.execute(select(Profile).where(Profile.classification.in_(
                ("ELITE", "PROMISING", "WATCHLIST"))).order_by(Profile.score.desc()).limit(limit))).scalars().all()
        return {"items": [brief(p) for p in items]}

    @app.get("/api/declining", dependencies=A)
    async def declining(limit: int = Query(200, le=500)) -> dict[str, Any]:
        async with db.session() as s:
            items = (await s.execute(select(Profile).where(Profile.classification == "DECLINING")
                                     .order_by(Profile.classification_ts.desc()).limit(limit))).scalars().all()
        return {"items": [brief(p) for p in items]}

    # ------------------------------------------------------------------ research history / reports
    @app.get("/api/history", dependencies=A)
    async def history(kind: str = "", min_importance: int = 1, page: int = Query(1, ge=1),
                      page_size: int = Query(100, ge=1, le=300)) -> dict[str, Any]:
        cond = [ResearchEvent.importance >= min_importance]
        if kind:
            cond.append(ResearchEvent.kind.in_(kind.upper().split(",")))
        async with db.session() as s:
            total = (await s.execute(select(func.count()).select_from(ResearchEvent).where(*cond))).scalar_one()
            items = (await s.execute(select(ResearchEvent).where(*cond).order_by(ResearchEvent.ts.desc())
                                     .offset((page - 1) * page_size).limit(page_size))).scalars().all()
            kinds = dict((await s.execute(select(ResearchEvent.kind, func.count())
                                          .group_by(ResearchEvent.kind))).all())
            errors = (await s.execute(select(ErrorLog).order_by(ErrorLog.ts.desc()).limit(30))).scalars().all()
            yields = await s.get(StateKV, "yields")
        return clean({"total": total, "page": page, "pages": max(1, -(-total // page_size)), "kinds": kinds,
                      "items": [row(e) for e in items], "errors": [row(e) for e in errors],
                      "yields": yields.value if yields else {}})

    @app.get("/api/reports", dependencies=A)
    async def reports(kind: str = "", page: int = Query(1, ge=1), page_size: int = Query(30, le=100)) -> dict[str, Any]:
        cond = [Report.kind == kind.upper()] if kind else []
        async with db.session() as s:
            total = (await s.execute(select(func.count()).select_from(Report).where(*cond))).scalar_one()
            items = (await s.execute(select(Report).where(*cond).order_by(Report.ts.desc())
                                     .offset((page - 1) * page_size).limit(page_size))).scalars().all()
        return clean({"total": total, "page": page, "pages": max(1, -(-total // page_size)),
                      "items": [row(r) for r in items]})

    # ------------------------------------------------------------------ static web UI
    dist = Path(settings.web_dist)
    if not dist.is_absolute():
        dist = (Path(__file__).resolve().parents[1] / settings.web_dist).resolve()
    if (dist / "index.html").exists():
        if (dist / "assets").exists():
            app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        async def spa(path: str) -> Any:
            if path.startswith("api/"):
                return JSONResponse({"detail": "not found"}, status_code=404)
            f = dist / path
            if path and f.is_file() and dist in f.resolve().parents:
                return FileResponse(f)
            return FileResponse(dist / "index.html")

    return app
