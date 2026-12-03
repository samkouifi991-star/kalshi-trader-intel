"""Database operations shared by the crawler, the worker and the API."""

from __future__ import annotations

import time
from typing import Any

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from kintel.db import Database, Edge, ErrorLog, Profile, QueueItem, ResearchEvent, StateKV

DEFAULT_PERIOD = "default"


async def get_state(db: Database, key: str, default: Any = None) -> Any:
    async with db.session() as s:
        row = await s.get(StateKV, key)
    return default if row is None else row.value


async def set_state(db: Database, key: str, value: Any) -> None:
    async with db.tx() as s:
        await s.execute(db.upsert(StateKV, {"key": key, "value": value, "updated_ts": time.time()}, ["key"]))


async def find_profile(s: AsyncSession, nickname: str) -> Profile | None:
    nick = nickname.strip()
    p = (await s.execute(select(Profile).where(Profile.nickname == nick))).scalar_one_or_none()
    if p is None:
        p = (await s.execute(select(Profile).where(Profile.nickname_lc == nick.lower())
                             .order_by(Profile.id).limit(1))).scalar_one_or_none()
    return p


async def get_or_create(s: AsyncSession, settings: Any, nickname: str, source: str, now: float,
                        via: Profile | None = None, social_id: str | None = None,
                        allow_create: bool = True) -> tuple[Profile | None, bool]:
    """The profile for ``nickname`` (case-insensitive), created on first sight. Every way a
    profile is found is counted in ``sources`` (that is what discovery learning uses)."""
    nick = nickname.strip()
    if not nick:
        return None, False
    p = await find_profile(s, nick)
    created = False
    if p is None:
        if not allow_create:
            return None, False
        p = Profile(nickname=nick, nickname_lc=nick.lower(), social_id=social_id, profile_url=settings.profile_url(nick),
                    first_seen_ts=now, first_source=source, discovered_via_id=via.id if via else None,
                    depth=(via.depth + 1) if via else 0, sources={source: 1}, status="NEW",
                    classification="UNVERIFIED", evidence="NONE", updated_ts=now)
        s.add(p)
        await s.flush()
        created = True
    else:
        src = dict(p.sources or {})
        src[source] = src.get(source, 0) + 1
        p.sources = src
        if social_id and not p.social_id:
            p.social_id = social_id
        if via is not None and via.depth + 1 < p.depth:
            p.depth = via.depth + 1
    return p, created


async def count_profiles(s: AsyncSession) -> int:
    return (await s.execute(select(func.count()).select_from(Profile))).scalar_one()


async def enqueue(db: Database, s: AsyncSession, profile_id: int, task: str, priority: float, reason: str,
                  now: float, not_before: float = 0.0, reopen: bool = False) -> bool:
    """Queue a task. Re-queuing a PENDING task keeps the higher priority (no duplicates).
    A DONE/FAILED task is re-opened only when ``reopen`` (scheduled revisit)."""
    q = (await s.execute(select(QueueItem).where(QueueItem.profile_id == profile_id,
                                                 QueueItem.task == task))).scalar_one_or_none()
    if q is None:
        s.add(QueueItem(profile_id=profile_id, task=task, state="PENDING", priority=priority, reason=reason[:200],
                        enqueued_ts=now, not_before_ts=not_before, attempts=0))
        return True
    if q.state == "PENDING":
        if priority > q.priority:
            q.priority, q.reason = priority, reason[:200]
        q.not_before_ts = min(q.not_before_ts, not_before)
        return False
    if q.state == "RUNNING":
        return False
    if reopen:
        q.state, q.priority, q.reason = "PENDING", priority, reason[:200]
        q.enqueued_ts, q.not_before_ts, q.attempts, q.last_error = now, not_before, 0, None
        return True
    return False


async def pending_count(s: AsyncSession) -> int:
    return (await s.execute(select(func.count()).select_from(QueueItem)
                            .where(QueueItem.state == "PENDING"))).scalar_one()


async def add_edge(db: Database, s: AsyncSession, src: int, dst: int, kind: str, via: str, now: float) -> bool:
    """Upsert an edge; True when it is new."""
    if src == dst:
        return False
    e = (await s.execute(select(Edge).where(Edge.src_id == src, Edge.dst_id == dst,
                                            Edge.kind == kind))).scalar_one_or_none()
    if e is None:
        s.add(Edge(src_id=src, dst_id=dst, kind=kind, first_seen_ts=now, last_seen_ts=now, seen_count=1,
                   observed_via=via))
        return True
    e.last_seen_ts = now
    e.seen_count += 1
    return False


async def strong_links(s: AsyncSession, ids: list[int]) -> dict[int, int]:
    """For each profile id: number of distinct ELITE/PROMISING profiles it is linked to by FOLLOWS."""
    if not ids:
        return {}
    strong = select(Profile.id).where(Profile.classification.in_(("ELITE", "PROMISING")))
    out: dict[int, set[int]] = {i: set() for i in ids}
    rows = (await s.execute(select(Edge.src_id, Edge.dst_id).where(
        Edge.kind == "FOLLOWS",
        or_(and_(Edge.src_id.in_(ids), Edge.dst_id.in_(strong)), and_(Edge.dst_id.in_(ids), Edge.src_id.in_(strong)))
    ))).all()
    for a, b in rows:
        if a in out:
            out[a].add(b)
        if b in out:
            out[b].add(a)
    return {k: len(v) for k, v in out.items()}


def event(s: AsyncSession, kind: str, message: str, now: float, profile: Profile | None = None,
          importance: int = 1, data: dict[str, Any] | None = None) -> None:
    s.add(ResearchEvent(ts=now, kind=kind, profile_id=profile.id if profile else None,
                        nickname=profile.nickname if profile else None, importance=importance,
                        message=message, data=data))


async def log_error(db: Database, component: str, kind: str, message: str, nickname: str | None = None) -> None:
    async with db.tx() as s:
        s.add(ErrorLog(ts=time.time(), component=component, kind=kind[:48], message=message[:2000],
                       nickname=nickname))


async def reset_running(db: Database) -> int:
    """After a crash or restart, tasks left RUNNING go back to the queue."""
    async with db.tx() as s:
        r = await s.execute(update(QueueItem).where(QueueItem.state == "RUNNING").values(state="PENDING"))
    return r.rowcount or 0
