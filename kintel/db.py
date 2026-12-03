"""Database schema and async access.

SQLite (WAL) is the default for a single host; PostgreSQL works through DATABASE_URL.
Nothing is ever deleted: profiles are upserted, history lives in the snapshot tables,
so the agent can later check whether its earlier assessments were right.

Timestamps are epoch seconds (float).
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterable, Sequence
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Double,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    event,
)
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

ID = BigInteger().with_variant(Integer, "sqlite")
JSONType = JSON().with_variant(JSONB(), "postgresql")
SCHEMA_VERSION = 1


class Base(DeclarativeBase):
    pass


def pk() -> Mapped[int]:
    return mapped_column(ID, primary_key=True, autoincrement=True)


class Profile(Base):
    """One public Kalshi profile, identified by nickname (social_id kept when known)."""

    __tablename__ = "profiles"
    __table_args__ = (
        Index("ix_profiles_score", "score"),
        Index("ix_profiles_class_score", "classification", "score"),
    )

    id: Mapped[int] = pk()
    nickname: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    nickname_lc: Mapped[str] = mapped_column(String(128), index=True)
    social_id: Mapped[str | None] = mapped_column(String(128), index=True)
    profile_url: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default="NEW")  # NEW / OK / NOT_FOUND / ERROR
    first_seen_ts: Mapped[float] = mapped_column(Double, index=True)
    first_source: Mapped[str] = mapped_column(String(24))
    discovered_via_id: Mapped[int | None] = mapped_column(ID, index=True)
    depth: Mapped[int] = mapped_column(Integer, default=0)
    sources: Mapped[dict | None] = mapped_column(JSONType)  # {source: times seen}
    # public profile fields (always public on Kalshi)
    follower_count: Mapped[int | None] = mapped_column(Integer)
    following_count: Mapped[int | None] = mapped_column(Integer)
    posts_count: Mapped[int | None] = mapped_column(Integer)
    profile_view_count: Mapped[int | None] = mapped_column(Integer)
    joined_at: Mapped[str | None] = mapped_column(String(32))
    top_categories: Mapped[list | None] = mapped_column(JSONType)
    description: Mapped[str | None] = mapped_column(Text)
    # what the owner's privacy settings let the public see (recorded, never bypassed)
    trades_visibility: Mapped[str] = mapped_column(String(16), default="UNKNOWN")  # VISIBLE / HIDDEN / UNKNOWN
    followers_access: Mapped[str] = mapped_column(String(24), default="UNKNOWN")
    following_access: Mapped[str] = mapped_column(String(24), default="UNKNOWN")
    stats: Mapped[dict | None] = mapped_column(JSONType)  # public stats endpoint, when available
    metrics: Mapped[dict | None] = mapped_column(JSONType)  # trade-reconstructed performance
    leaderboard: Mapped[dict | None] = mapped_column(JSONType)  # leaderboard evidence summary
    best_rank: Mapped[int | None] = mapped_column(Integer)
    # scoring
    score: Mapped[float | None] = mapped_column(Double)
    score_components: Mapped[dict | None] = mapped_column(JSONType)
    network_score: Mapped[float | None] = mapped_column(Double)
    network: Mapped[dict | None] = mapped_column(JSONType)
    classification: Mapped[str] = mapped_column(String(16), default="UNVERIFIED")
    classification_ts: Mapped[float | None] = mapped_column(Double)
    prev_classification: Mapped[str | None] = mapped_column(String(16))
    evidence: Mapped[str] = mapped_column(String(16), default="NONE")  # NONE / LEADERBOARD / TRADES / BOTH
    peak_score: Mapped[float | None] = mapped_column(Double)
    # crawl bookkeeping
    last_investigated_ts: Mapped[float | None] = mapped_column(Double)
    last_expanded_ts: Mapped[float | None] = mapped_column(Double)
    investigations: Mapped[int] = mapped_column(Integer, default=0)
    consecutive_errors: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(Text)
    updated_ts: Mapped[float | None] = mapped_column(Double)


class ProfileSnapshot(Base):
    __tablename__ = "profile_snapshots"
    __table_args__ = (Index("ix_profile_snapshots_profile_ts", "profile_id", "ts"),)

    id: Mapped[int] = pk()
    profile_id: Mapped[int] = mapped_column(ID)
    ts: Mapped[float] = mapped_column(Double, index=True)
    follower_count: Mapped[int | None] = mapped_column(Integer)
    following_count: Mapped[int | None] = mapped_column(Integer)
    score: Mapped[float | None] = mapped_column(Double)
    network_score: Mapped[float | None] = mapped_column(Double)
    classification: Mapped[str | None] = mapped_column(String(16))
    realized_pnl: Mapped[float | None] = mapped_column(Double)
    closed_positions: Mapped[int | None] = mapped_column(Integer)
    best_rank: Mapped[int | None] = mapped_column(Integer)
    data: Mapped[dict | None] = mapped_column(JSONType)


class LeaderboardEntry(Base):
    __tablename__ = "leaderboard_entries"
    __table_args__ = (
        Index("ix_lb_board_ts", "board", "ts"),
        Index("ix_lb_profile_ts", "profile_id", "ts"),
    )

    id: Mapped[int] = pk()
    ts: Mapped[float] = mapped_column(Double, index=True)  # one timestamp per board fetch
    board: Mapped[str] = mapped_column(String(96))  # metric|period|category
    metric: Mapped[str] = mapped_column(String(32))
    period: Mapped[str] = mapped_column(String(32))
    category: Mapped[str] = mapped_column(String(48))
    rank: Mapped[int] = mapped_column(Integer)
    profile_id: Mapped[int | None] = mapped_column(ID)
    nickname: Mapped[str] = mapped_column(String(128))
    value_raw: Mapped[float | None] = mapped_column(Double)
    value: Mapped[float | None] = mapped_column(Double)  # dollars for money metrics (unit UNVERIFIED)


class Edge(Base):
    """Directed relationship src → dst.

    FOLLOWS: src follows dst. COUNTERPARTY: both named on one public trade (src = taker).
    A relationship is a discovery signal, never proof of skill or shared strategy.
    """

    __tablename__ = "edges"
    __table_args__ = (
        UniqueConstraint("src_id", "dst_id", "kind", name="uq_edges"),
        Index("ix_edges_dst", "dst_id", "kind"),
    )

    id: Mapped[int] = pk()
    src_id: Mapped[int] = mapped_column(ID)
    dst_id: Mapped[int] = mapped_column(ID)
    kind: Mapped[str] = mapped_column(String(16))
    first_seen_ts: Mapped[float] = mapped_column(Double)
    last_seen_ts: Mapped[float] = mapped_column(Double)
    seen_count: Mapped[int] = mapped_column(Integer, default=1)
    observed_via: Mapped[str | None] = mapped_column(String(24))


class QueueItem(Base):
    """Persistent discovery queue: one row per (profile, task), so re-discovery raises the
    priority instead of duplicating work, and the queue survives restarts and crashes.

    task INVESTIGATE: profile + public activity + scoring. EXPAND: follower/following lists.
    """

    __tablename__ = "queue"
    __table_args__ = (
        UniqueConstraint("profile_id", "task", name="uq_queue"),
        Index("ix_queue_pick", "state", "not_before_ts", "priority"),
    )

    id: Mapped[int] = pk()
    profile_id: Mapped[int] = mapped_column(ID)
    task: Mapped[str] = mapped_column(String(16))
    state: Mapped[str] = mapped_column(String(12), default="PENDING")  # PENDING / RUNNING / DONE / FAILED
    priority: Mapped[float] = mapped_column(Double, default=0.0)
    reason: Mapped[str | None] = mapped_column(String(200))
    enqueued_ts: Mapped[float] = mapped_column(Double)
    not_before_ts: Mapped[float] = mapped_column(Double, default=0.0)
    started_ts: Mapped[float | None] = mapped_column(Double)
    finished_ts: Mapped[float | None] = mapped_column(Double)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(Text)


class MarketInfo(Base):
    """Public market results, used to settle reconstructed positions."""

    __tablename__ = "markets"

    ticker: Mapped[str] = mapped_column(String(128), primary_key=True)
    status: Mapped[str | None] = mapped_column(String(24))
    result: Mapped[str | None] = mapped_column(String(16))
    settlement_value: Mapped[float | None] = mapped_column(Double)  # YES payout, dollars
    last_price: Mapped[float | None] = mapped_column(Double)
    close_ts: Mapped[float | None] = mapped_column(Double)
    title: Mapped[str | None] = mapped_column(Text)
    updated_ts: Mapped[float] = mapped_column(Double)


class ResearchEvent(Base):
    """Research history: what the agent discovered or learned, and when."""

    __tablename__ = "events"
    __table_args__ = (Index("ix_events_kind_ts", "kind", "ts"),)

    id: Mapped[int] = pk()
    ts: Mapped[float] = mapped_column(Double, index=True)
    kind: Mapped[str] = mapped_column(String(32))
    profile_id: Mapped[int | None] = mapped_column(ID, index=True)
    nickname: Mapped[str | None] = mapped_column(String(128))
    importance: Mapped[int] = mapped_column(Integer, default=1)  # 1 info · 2 notable · 3 important
    message: Mapped[str] = mapped_column(Text)
    data: Mapped[dict | None] = mapped_column(JSONType)


class Report(Base):
    __tablename__ = "reports"
    __table_args__ = (Index("ix_reports_kind_ts", "kind", "ts"),)

    id: Mapped[int] = pk()
    ts: Mapped[float] = mapped_column(Double, index=True)
    kind: Mapped[str] = mapped_column(String(8))  # HOURLY / DAILY
    period_start: Mapped[float] = mapped_column(Double)
    period_end: Mapped[float] = mapped_column(Double)
    significant: Mapped[bool] = mapped_column(Boolean, default=False)
    summary: Mapped[str] = mapped_column(Text)
    body: Mapped[dict | None] = mapped_column(JSONType)


class StateKV(Base):
    __tablename__ = "state_kv"

    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    value: Mapped[Any] = mapped_column(JSONType)
    updated_ts: Mapped[float | None] = mapped_column(Double)


class Heartbeat(Base):
    __tablename__ = "heartbeats"

    component: Mapped[str] = mapped_column(String(32), primary_key=True)
    ts: Mapped[float] = mapped_column(Double)
    started_ts: Mapped[float | None] = mapped_column(Double)
    status: Mapped[str] = mapped_column(String(16))
    pid: Mapped[int | None] = mapped_column(Integer)
    data: Mapped[dict | None] = mapped_column(JSONType)


class ErrorLog(Base):
    __tablename__ = "error_log"

    id: Mapped[int] = pk()
    ts: Mapped[float] = mapped_column(Double, index=True)
    component: Mapped[str] = mapped_column(String(32))
    kind: Mapped[str] = mapped_column(String(48))
    message: Mapped[str] = mapped_column(Text)
    nickname: Mapped[str | None] = mapped_column(String(128))


# ===================================================================================== access


def _sqlite_pragmas(dbapi_conn: Any, _record: Any) -> None:
    cur = dbapi_conn.cursor()
    cur.execute("PRAGMA journal_mode=WAL")
    cur.execute("PRAGMA synchronous=NORMAL")
    cur.execute("PRAGMA busy_timeout=30000")
    cur.close()


class Database:
    def __init__(self, url: str) -> None:
        self.url = url
        self.is_sqlite = url.startswith("sqlite")
        kwargs: dict[str, Any] = {}
        if self.is_sqlite:
            if ":///" in url and ":memory:" not in url:
                Path(url.split(":///", 1)[1]).parent.mkdir(parents=True, exist_ok=True)
            kwargs["connect_args"] = {"timeout": 30}
        else:
            kwargs.update(pool_size=10, max_overflow=5, pool_pre_ping=True, pool_recycle=1800)
        self.engine = create_async_engine(url, **kwargs)
        if self.is_sqlite:
            event.listen(self.engine.sync_engine, "connect", _sqlite_pragmas)
        self.sessionmaker = async_sessionmaker(self.engine, expire_on_commit=False, class_=AsyncSession)

    async def create_all(self) -> None:
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    async def dispose(self) -> None:
        await self.engine.dispose()

    @asynccontextmanager
    async def session(self) -> AsyncIterator[AsyncSession]:
        async with self.sessionmaker() as s:
            yield s

    @asynccontextmanager
    async def tx(self) -> AsyncIterator[AsyncSession]:
        async with self.sessionmaker() as s, s.begin():
            yield s

    def insert(self, table: Any) -> Any:
        return (sqlite if self.is_sqlite else postgresql).insert(table)

    def upsert(self, table: Any, row: dict[str, Any], keys: Iterable[str],
               update_cols: Sequence[str] | None = None) -> Any:
        stmt = self.insert(table).values(**row)
        idx = list(keys)
        cols = list(update_cols) if update_cols is not None else [k for k in row if k not in idx]
        if not cols:
            return stmt.on_conflict_do_nothing(index_elements=idx)
        return stmt.on_conflict_do_update(index_elements=idx, set_={c: stmt.excluded[c] for c in cols})
