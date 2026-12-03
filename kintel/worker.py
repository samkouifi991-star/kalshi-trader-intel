"""The autonomous research agent: a persistent background process.

Runs independently of any browser tab. Under systemd or Docker it restarts automatically after
a crash; on start it puts interrupted tasks back in the queue, so exploration resumes where it
stopped. All state is in the database.

Loops (each configurable, see .env.example):

* leaderboards → snapshots, rank movements, new profiles (every KINTEL_LEADERBOARD_INTERVAL)
* public feed sample → traders with visible activity (every KINTEL_FEED_INTERVAL)
* endpoint probe → are follower/following lists and stats publicly readable (KINTEL_PROBE_INTERVAL)
* queue consumers → INVESTIGATE / EXPAND tasks, highest priority first (KINTEL_CONCURRENCY)
* rescore → network scores, classifications, learned discovery yields (KINTEL_RESCORE_INTERVAL)
* reports → hourly report and daily summary (KINTEL_REPORT_INTERVAL)
* backups → database copies (KINTEL_BACKUP_INTERVAL, keeps KINTEL_BACKUP_KEEP)
"""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import sqlite3
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import psutil
from sqlalchemy import func, select, update

from kintel.config import Settings
from kintel.crawler import Crawler
from kintel.db import Database, Heartbeat, QueueItem
from kintel.kalshi import KalshiPublic
from kintel.reports import build_report, deliver
from kintel.store import get_state, log_error, reset_running, set_state

log = logging.getLogger(__name__)

RETRY_DELAYS = (60, 300, 1800, 7200)  # per attempt, then FAILED


class Worker:
    def __init__(self, settings: Settings, db: Database, client: KalshiPublic | None = None) -> None:
        self.s = settings
        self.db = db
        self.k = client or KalshiPublic(settings)
        self.c = Crawler(settings, db, self.k)
        self.started = time.time()
        self.current: dict[int, str] = {}
        self.loop_status: dict[str, Any] = {}
        self.stop = asyncio.Event()

    # ------------------------------------------------------------------ queue
    async def pick(self) -> QueueItem | None:
        now = time.time()
        async with self.db.tx() as s:
            q = (await s.execute(select(QueueItem).where(QueueItem.state == "PENDING",
                                                         QueueItem.not_before_ts <= now)
                                 .order_by(QueueItem.priority.desc(), QueueItem.enqueued_ts)
                                 .limit(1))).scalar_one_or_none()
            if q is None:
                return None
            r = await s.execute(update(QueueItem).where(QueueItem.id == q.id, QueueItem.state == "PENDING")
                                .values(state="RUNNING", started_ts=now, attempts=QueueItem.attempts + 1))
            if not r.rowcount:
                return None
        return q

    async def run_item(self, q: QueueItem) -> None:
        try:
            if q.task == "INVESTIGATE":
                await self.c.investigate(q.profile_id)
            elif q.task == "EXPAND":
                await self.c.expand(q.profile_id)
            async with self.db.tx() as s:
                await s.execute(update(QueueItem).where(QueueItem.id == q.id)
                                .values(state="DONE", finished_ts=time.time(), last_error=None))
        except asyncio.CancelledError:
            async with self.db.tx() as s:
                await s.execute(update(QueueItem).where(QueueItem.id == q.id).values(state="PENDING"))
            raise
        except Exception as e:
            msg = f"{type(e).__name__}: {e}"[:500]
            log.warning("task %s #%s failed: %s", q.task, q.profile_id, msg)
            attempt = (q.attempts or 0) + 1
            failed = attempt > len(RETRY_DELAYS)
            async with self.db.tx() as s:
                await s.execute(update(QueueItem).where(QueueItem.id == q.id).values(
                    state="FAILED" if failed else "PENDING", last_error=msg, finished_ts=time.time(),
                    not_before_ts=time.time() + (0 if failed else RETRY_DELAYS[attempt - 1])))
                from kintel.db import Profile
                p = await s.get(Profile, q.profile_id)
                if p is not None:
                    p.consecutive_errors += 1
                    p.last_error = msg
                    if failed:
                        p.status = "ERROR"
            await log_error(self.db, "worker", q.task, msg)

    async def consumer(self, n: int) -> None:
        while not self.stop.is_set():
            if self.k.limiter.budget_left() <= 0:
                self.current[n] = "daily request budget used: waiting"
                await asyncio.sleep(60)
                continue
            q = await self.pick()
            if q is None:
                self.current[n] = "idle"
                await asyncio.sleep(5)
                continue
            self.current[n] = f"{q.task} #{q.profile_id}"
            await self.run_item(q)

    # ------------------------------------------------------------------ periodic jobs
    async def periodic(self, name: str, interval: float, fn: Any, initial_delay: float = 0.0) -> None:
        state_key = f"job:{name}"
        last = (await get_state(self.db, state_key, {}) or {}).get("ts") or 0.0
        wait = max(initial_delay, last + interval - time.time())
        while not self.stop.is_set():
            if wait > 0:
                try:
                    await asyncio.wait_for(self.stop.wait(), timeout=wait)
                    return
                except TimeoutError:
                    pass
            t0 = time.time()
            try:
                res = await fn()
                self.loop_status[name] = {"ts": t0, "ok": True, "ms": round((time.time() - t0) * 1000),
                                          "result": res if isinstance(res, (dict, int, str)) else None}
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.exception("%s failed", name)
                self.loop_status[name] = {"ts": t0, "ok": False, "error": f"{type(e).__name__}: {e}"[:300]}
                await log_error(self.db, name, type(e).__name__, str(e))
            await set_state(self.db, state_key, {"ts": t0})
            wait = interval

    async def hourly_report(self) -> dict[str, Any]:
        end = time.time()
        last = (await get_state(self.db, "report:hourly", {}) or {}).get("end") or end - self.s.report_interval
        rep = await build_report(self.db, "HOURLY", last, end)
        await set_state(self.db, "report:hourly", {"end": end})
        await deliver(self.s, rep)
        out: dict[str, Any] = {"hourly_significant": rep.significant}
        dlast = (await get_state(self.db, "report:daily", {}) or {}).get("end")
        if dlast is None:
            await set_state(self.db, "report:daily", {"end": end})
        elif end - dlast >= 86400 - 60:
            drep = await build_report(self.db, "DAILY", dlast, end)
            await set_state(self.db, "report:daily", {"end": end})
            await deliver(self.s, drep)
            out["daily"] = True
        return out

    async def backup(self) -> dict[str, Any]:
        return await asyncio.to_thread(backup_database, self.s)

    async def heartbeat_loop(self) -> None:
        proc = psutil.Process()
        while not self.stop.is_set():
            try:
                async with self.db.session() as s:
                    qs = dict((await s.execute(select(QueueItem.state, func.count())
                                               .group_by(QueueItem.state))).all())
                data = {"limiter": self.k.limiter.stats(), "http_errors": self.k.errors, "workers": self.current,
                        "jobs": self.loop_status, "queue": qs, "stats": dict(self.c.stats),
                        "endpoints": self.c.endpoints, "rss_mb": round(proc.memory_info().rss / 2**20, 1),
                        "cpu_pct": proc.cpu_percent(None)}
                async with self.db.tx() as s:
                    await s.execute(self.db.upsert(Heartbeat, {"component": "worker", "ts": time.time(),
                                                               "started_ts": self.started, "status": "OK",
                                                               "pid": os.getpid(), "data": data}, ["component"]))
            except Exception:
                log.exception("heartbeat failed")
            try:
                await asyncio.wait_for(self.stop.wait(), timeout=10)
            except TimeoutError:
                pass

    async def run(self) -> None:
        await self.db.create_all()
        n = await reset_running(self.db)
        if n:
            log.info("resumed: %d interrupted task(s) returned to the queue", n)
        await self.c.load()
        log.info("trader intelligence agent started (%.2f req/s, %d workers, budget %d/day)", self.s.rps,
                 self.s.concurrency, self.s.daily_request_budget)
        tasks = [
            asyncio.create_task(self.heartbeat_loop()),
            asyncio.create_task(self.periodic("leaderboards", self.s.leaderboard_interval, self.c.run_leaderboards)),
            asyncio.create_task(self.periodic("probe", self.s.probe_interval, self.c.probe_endpoints, 90)),
            asyncio.create_task(self.periodic("feed", self.s.feed_interval, self.c.sample_feed, 30)),
            asyncio.create_task(self.periodic("rescore", self.s.rescore_interval, self.c.rescore_all, 120)),
            asyncio.create_task(self.periodic("revisits", 1800, self.c.schedule_revisits, 300)),
            asyncio.create_task(self.periodic("reports", self.s.report_interval, self.hourly_report, 60)),
            asyncio.create_task(self.periodic("backup", self.s.backup_interval, self.backup, 600)),
        ] + [asyncio.create_task(self.consumer(i)) for i in range(self.s.concurrency)]
        try:
            await self.stop.wait()
        finally:
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await self.k.close()


def backup_database(settings: Settings) -> dict[str, Any]:
    out_dir = Path(settings.data_dir) / "backups"
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    url = settings.database_url
    if url.startswith("sqlite"):
        src = url.split(":///", 1)[1]
        dst = out_dir / f"kintel-{stamp}.db"
        with sqlite3.connect(src) as a, sqlite3.connect(dst) as b:
            a.backup(b)
    else:
        if not shutil.which("pg_dump"):
            return {"skipped": "pg_dump not installed"}
        dst = out_dir / f"kintel-{stamp}.dump"
        plain = url.replace("postgresql+asyncpg://", "postgresql://")
        subprocess.run(["pg_dump", "--format=custom", f"--file={dst}", plain], check=True, timeout=3600)
    os.chmod(dst, 0o600)
    files = sorted(out_dir.glob("kintel-*"))
    for old in files[:-settings.backup_keep]:
        old.unlink(missing_ok=True)
    return {"file": dst.name, "kept": min(len(files), settings.backup_keep)}
