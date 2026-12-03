"""Hourly research reports and the daily summary.

A report lists only meaningful changes. When nothing significant happened it says so in one
line instead of repeating unchanged data.
"""

from __future__ import annotations

import logging
import time
from typing import Any

import httpx
from sqlalchemy import func, select

from kintel.config import Settings
from kintel.db import Database, Edge, ErrorLog, Profile, ProfileSnapshot, Report, ResearchEvent

log = logging.getLogger(__name__)

STRONG = ("ELITE", "PROMISING")


def _p(p: Profile) -> dict[str, Any]:
    m = p.metrics or {}
    lb = p.leaderboard or {}
    return {"nickname": p.nickname, "score": p.score, "classification": p.classification, "evidence": p.evidence,
            "first_source": p.first_source, "best_rank": p.best_rank, "realized_pnl": m.get("realized_pnl"),
            "closed_positions": m.get("closed_positions"), "profit_value": lb.get("profit_value"),
            "network_score": p.network_score, "followers": p.follower_count}


def _ev(e: ResearchEvent) -> dict[str, Any]:
    return {"ts": e.ts, "kind": e.kind, "nickname": e.nickname, "message": e.message, "importance": e.importance}


async def build_report(db: Database, kind: str, start: float, end: float) -> Report:
    async with db.session() as s:
        new_q = select(Profile).where(Profile.first_seen_ts >= start, Profile.first_seen_ts < end)
        new_count = (await s.execute(select(func.count()).select_from(new_q.subquery()))).scalar_one()
        new_top = (await s.execute(new_q.where(Profile.score.is_not(None)).order_by(Profile.score.desc())
                                   .limit(10))).scalars().all()
        explored = (await s.execute(select(func.count()).select_from(Profile).where(
            Profile.last_investigated_ts >= start, Profile.last_investigated_ts < end))).scalar_one()
        new_edges = (await s.execute(select(Edge.kind, func.count()).where(
            Edge.first_seen_ts >= start, Edge.first_seen_ts < end).group_by(Edge.kind))).all()
        events = (await s.execute(select(ResearchEvent).where(ResearchEvent.ts >= start, ResearchEvent.ts < end)
                                  .order_by(ResearchEvent.importance.desc(), ResearchEvent.ts.desc())
                                  .limit(2000))).scalars().all()
        errors = (await s.execute(select(ErrorLog.kind, func.count()).where(
            ErrorLog.ts >= start, ErrorLog.ts < end).group_by(ErrorLog.kind))).all()
        # strong connections: new FOLLOWS edges touching a strong profile
        strong_ids = select(Profile.id).where(Profile.classification.in_(STRONG))
        sc = (await s.execute(select(Edge).where(Edge.kind == "FOLLOWS", Edge.first_seen_ts >= start,
                                                 Edge.first_seen_ts < end, Edge.dst_id.in_(strong_ids))
                              .limit(200))).scalars().all()
        ids = {e.src_id for e in sc} | {e.dst_id for e in sc}
        names = {p.id: p for p in (await s.execute(select(Profile).where(Profile.id.in_(ids)))).scalars()} if ids else {}

    by_kind: dict[str, list[ResearchEvent]] = {}
    for e in events:
        by_kind.setdefault(e.kind, []).append(e)
    newly_strong = [e for e in by_kind.get("CLASS_CHANGE", []) if (e.data or {}).get("to") in STRONG]
    declining = [e for e in by_kind.get("CLASS_CHANGE", []) if (e.data or {}).get("to") == "DECLINING"]
    movers = by_kind.get("RANK_UP", []) + by_kind.get("NEW_ON_BOARD", [])
    fallers = by_kind.get("RANK_DOWN", []) + by_kind.get("LEFT_BOARD", [])
    connections = []
    for e in sc:
        a, b = names.get(e.src_id), names.get(e.dst_id)
        if a and b:
            connections.append({"follower": a.nickname, "follower_class": a.classification,
                                "followed": b.nickname, "followed_class": b.classification})
    important_other = [e for e in events if e.importance >= 2 and e.kind not in (
        "CLASS_CHANGE", "RANK_UP", "RANK_DOWN", "NEW_ON_BOARD", "LEFT_BOARD")]
    inaccessible = by_kind.get("INACCESSIBLE", [])
    promising_new = [p for p in new_top if (p.score or 0) >= 55 or p.classification in STRONG]

    body: dict[str, Any] = {
        "new_profiles": new_count,
        "profiles_explored": explored,
        "new_relationships": {k: n for k, n in new_edges},
        "most_promising_discoveries": [_p(p) for p in new_top],
        "newly_profitable": [_ev(e) for e in newly_strong[:25]],
        "moving_up": [_ev(e) for e in sorted(movers, key=lambda e: -e.importance)[:25]],
        "moving_down": [_ev(e) for e in sorted(fallers, key=lambda e: -e.importance)[:25]],
        "declining": [_ev(e) for e in declining[:25]],
        "interesting_connections": connections[:25],
        "important_changes": [_ev(e) for e in important_other[:25]],
        "inaccessible": {"count": len(inaccessible), "examples": [_ev(e) for e in inaccessible[:10]]},
        "errors": {k: n for k, n in errors},
    }
    significant = bool(newly_strong or declining or promising_new or connections
                       or any(e.importance >= 2 for e in movers + fallers) or important_other)

    if kind == "DAILY":
        body["assessment_check"] = await assessment_check(db, end)
        significant = True  # the daily summary is always sent

    lines: list[str] = []
    label = "Daily summary" if kind == "DAILY" else "Hourly research report"
    if not significant:
        lines.append(f"{label}: no significant discoveries. Explored {explored} profiles, found {new_count} new "
                     f"accounts (none promising yet).")
    else:
        lines.append(f"{label}: explored {explored} profiles, discovered {new_count} new accounts.")
        if newly_strong:
            lines.append("Newly identified profitable traders: " + ", ".join(
                f"{e.nickname} ({(e.data or {}).get('to', '').lower()}, score {(e.data or {}).get('score')})"
                for e in newly_strong[:8]))
        if promising_new:
            lines.append("Most promising new discoveries: " + ", ".join(
                f"{p.nickname} ({p.score})" for p in promising_new[:8]))
        if movers:
            lines.append("Moving up: " + "; ".join(e.message for e in movers[:6]))
        if declining or fallers:
            lines.append("Declining: " + "; ".join(e.message for e in (declining + fallers)[:6]))
        if connections:
            lines.append("Connections to strong traders: " + "; ".join(
                f"{c['follower']} → {c['followed']}" for c in connections[:6]))
        if important_other:
            lines.append("Other changes: " + "; ".join(e.message for e in important_other[:5]))
        if kind == "DAILY" and body["assessment_check"].get("evaluated"):
            a = body["assessment_check"]
            lines.append(f"Self-check: of {a['evaluated']} traders rated Elite/Promising a week or more ago, "
                         f"{a['still_strong']} still are ({a['hold_rate']:.0%}).")
    if inaccessible or body["errors"]:
        lines.append(f"Inaccessible profiles/lists: {len(inaccessible)}. Errors: "
                     + (", ".join(f"{k} ×{n}" for k, n in body["errors"].items()) or "none") + ".")
    rep = Report(ts=time.time(), kind=kind, period_start=start, period_end=end, significant=significant,
                 summary="\n".join(lines), body=body)
    async with db.tx() as s:
        s.add(rep)
    return rep


async def assessment_check(db: Database, now: float) -> dict[str, Any]:
    """Were earlier assessments right? Profiles rated ELITE/PROMISING 7–30 days ago: how many
    still are, and did their score hold up."""
    async with db.session() as s:
        old = (await s.execute(select(ProfileSnapshot.profile_id, func.max(ProfileSnapshot.score)).where(
            ProfileSnapshot.ts < now - 7 * 86400, ProfileSnapshot.ts >= now - 30 * 86400,
            ProfileSnapshot.classification.in_(STRONG)).group_by(ProfileSnapshot.profile_id))).all()
        if not old:
            return {"evaluated": 0, "note": "not enough history yet (needs ratings at least 7 days old)"}
        ids = [i for i, _ in old]
        cur = {p.id: p for p in (await s.execute(select(Profile).where(Profile.id.in_(ids)))).scalars()}
    still = sum(1 for i, _ in old if cur.get(i) and cur[i].classification in STRONG)
    dropped = [cur[i].nickname for i, _ in old if cur.get(i) and cur[i].classification == "DECLINING"]
    deltas = [(cur[i].score or 0) - (sc or 0) for i, sc in old if cur.get(i)]
    return {"evaluated": len(old), "still_strong": still, "hold_rate": still / len(old),
            "now_declining": dropped[:20], "avg_score_change": round(sum(deltas) / len(deltas), 1) if deltas else None}


async def deliver(settings: Settings, rep: Report) -> None:
    if settings.report_webhook_url is None or not rep.significant:
        return
    text = rep.summary
    try:
        async with httpx.AsyncClient(timeout=10) as c:
            await c.post(settings.report_webhook_url.get_secret_value(), json={"text": text, "content": text[:1900]})
    except Exception as e:  # never break the worker on delivery
        log.warning("report delivery failed: %s", type(e).__name__)
