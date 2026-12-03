"""``kintel <command>``

Processes (run each under systemd / Docker with automatic restart):
    kintel worker     the autonomous research agent (background, persistent)
    kintel api        dashboard + API (http://127.0.0.1:8100)
    kintel all        both, supervised (single box / development)

Utilities:
    kintel init-db | probe | leaderboard | investigate NICK | add NICK | report [--daily] |
    rescore | backup | config
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import signal
import subprocess
import sys
import time

from kintel.config import Settings, get_settings

log = logging.getLogger("kintel")


def _setup_logging(level: str) -> None:
    logging.basicConfig(level=level.upper(), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)


def _db(s: Settings):  # type: ignore[no-untyped-def]
    from kintel.db import Database
    return Database(s.database_url)


async def _with(s: Settings, fn):  # type: ignore[no-untyped-def]
    from kintel.crawler import Crawler
    from kintel.kalshi import KalshiPublic
    db = _db(s)
    await db.create_all()
    k = KalshiPublic(s)
    c = Crawler(s, db, k)
    await c.load()
    try:
        return await fn(db, c)
    finally:
        await k.close()
        await db.dispose()


async def _worker(s: Settings) -> None:
    from kintel.worker import Worker
    db = _db(s)
    w = Worker(s, db)
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, w.stop.set)
        except NotImplementedError:
            pass
    try:
        await w.run()
    finally:
        await db.dispose()


def _api(s: Settings) -> None:
    import uvicorn

    from kintel.api import create_app
    db = _db(s)
    asyncio.run(db.create_all())
    if s.dashboard_token is None and s.api_host not in ("127.0.0.1", "localhost"):
        log.warning("dashboard exposed on %s without KINTEL_DASHBOARD_TOKEN", s.api_host)
    uvicorn.run(create_app(s, _db(s)), host=s.api_host, port=s.api_port, log_level="warning")


def _all() -> None:
    procs: dict[str, subprocess.Popen[bytes]] = {}
    stopping = False

    def start(name: str) -> None:
        procs[name] = subprocess.Popen([sys.executable, "-m", "kintel.cli", name])

    def stop(*_a: object) -> None:
        nonlocal stopping
        stopping = True
        for p in procs.values():
            p.terminate()

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)
    for n in ("worker", "api"):
        start(n)
    backoff = {"worker": 1.0, "api": 1.0}
    while not stopping:
        time.sleep(1)
        for n, p in list(procs.items()):
            if p.poll() is not None and not stopping:
                log.warning("%s exited (%s); restarting in %.0fs", n, p.returncode, backoff[n])
                time.sleep(backoff[n])
                backoff[n] = min(60.0, backoff[n] * 2)
                start(n)
    for p in procs.values():
        p.wait(timeout=20)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="kintel", description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for n in ("worker", "api", "all", "init-db", "probe", "leaderboard", "rescore", "backup", "config"):
        sub.add_parser(n)
    for n in ("investigate", "add", "expand"):
        sub.add_parser(n).add_argument("nickname")
    r = sub.add_parser("report")
    r.add_argument("--daily", action="store_true")
    a = ap.parse_args(argv)
    s = get_settings()
    _setup_logging(s.log_level)

    def show(x: object) -> None:
        print(json.dumps(x, indent=2, default=str))

    if a.cmd == "worker":
        asyncio.run(_worker(s))
    elif a.cmd == "api":
        _api(s)
    elif a.cmd == "all":
        _all()
    elif a.cmd == "init-db":
        async def init() -> None:
            db = _db(s)
            await db.create_all()
            await db.dispose()
        asyncio.run(init())
        print("database ready")
    elif a.cmd == "probe":
        show(asyncio.run(_with(s, lambda db, c: c.probe_endpoints(force=True))))
    elif a.cmd == "leaderboard":
        show(asyncio.run(_with(s, lambda db, c: c.run_leaderboards())))
    elif a.cmd == "rescore":
        show(asyncio.run(_with(s, lambda db, c: c.rescore_all())))
    elif a.cmd in ("investigate", "add", "expand"):
        async def one(db, c):  # type: ignore[no-untyped-def]
            from kintel.store import enqueue, get_or_create
            now = time.time()
            async with db.tx() as ss:
                p, _ = await get_or_create(ss, s, a.nickname, "MANUAL", now)
                await enqueue(db, ss, p.id, "INVESTIGATE", 90.0, "added from the command line", now, reopen=True)
            if a.cmd == "investigate":
                return await c.investigate(p.id)
            if a.cmd == "expand":
                return await c.expand(p.id)
            return {"queued": p.nickname}
        show(asyncio.run(_with(s, one)))
    elif a.cmd == "report":
        async def rep(db, c):  # type: ignore[no-untyped-def]
            from kintel.reports import build_report
            end = time.time()
            r = await build_report(db, "DAILY" if a.daily else "HOURLY", end - (86400 if a.daily else 3600), end)
            return r.summary
        print(asyncio.run(_with(s, rep)))
    elif a.cmd == "backup":
        from kintel.worker import backup_database
        show(backup_database(s))
    elif a.cmd == "config":
        show(s.redacted())


if __name__ == "__main__":
    main()
