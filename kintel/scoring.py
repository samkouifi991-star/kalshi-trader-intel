"""Trader Intelligence Score (0–100), classification, network score and discovery priority.

Pure functions. Two independent kinds of performance evidence feed the score:

* TRADES: P&L reconstructed from the trader's public trade history (``kintel.analysis``).
  Available only when the trader shows their activity publicly.
* LEADERBOARD: repeated appearances on Kalshi's public profit leaderboards over time. Kalshi's
  leaderboard profit includes open positions at recent prices, so it is evidence of
  profitability, not of realized profit, and is labelled that way everywhere.

Design rules (see docs/SCORING.md):

* Social signals carry at most 5% of the score and can never lift an account with no
  performance evidence above "Unverified".
* A small sample is shrunk toward a neutral prior, so a short winning streak cannot produce a
  high score. Elite and Promising need minimum sample sizes AND time spans.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

WEIGHTS = {
    "long_term": 0.25,
    "recent": 0.15,
    "consistency": 0.20,
    "return_on_capital": 0.10,
    "risk": 0.10,
    "sample": 0.10,
    "specialization": 0.05,
}
SOCIAL_WEIGHT = 0.05
NEUTRAL = 35.0  # where a score with little evidence is pulled toward
CLASSES = ("ELITE", "PROMISING", "WATCHLIST", "DECLINING", "UNVERIFIED")
GOOD = {"ELITE": 1.0, "PROMISING": 0.7, "WATCHLIST": 0.15, "DECLINING": 0.3}


def _tanh01(x: float, scale: float) -> float:
    return 0.5 + 0.5 * math.tanh(x / scale)


def _rank01(rank: int | None, limit: int = 100) -> float | None:
    if rank is None or rank < 1:
        return None
    return max(0.0, 1.0 - 0.5 * math.log(rank) / math.log(limit + 1))


def _avg(xs: list[float | None]) -> float | None:
    v = [x for x in xs if x is not None]
    return sum(v) / len(v) if v else None


# ===================================================================================== evidence


def trade_evidence(m: dict[str, Any] | None) -> str:
    """NONE / WEAK / MODERATE / STRONG from trade-reconstructed metrics."""
    if not m or not m.get("closed_positions"):
        return "NONE"
    n = m.get("closed_positions") or 0
    span = m.get("span_days") or 0
    weeks = m.get("active_weeks") or 0
    if n >= 100 and span >= 30 and weeks >= 6:
        return "STRONG"
    if n >= 25 and span >= 14 and weeks >= 3:
        return "MODERATE"
    return "WEAK"


def leaderboard_evidence(lb: dict[str, Any] | None) -> str:
    if not lb or not lb.get("profit_days"):
        return "NONE"
    days = lb.get("profit_days") or 0
    periods = len(lb.get("profit_periods") or [])
    if days >= 30 or (days >= 14 and periods >= 2):
        return "STRONG"
    if days >= 5:
        return "MODERATE"
    return "WEAK"


_LEVEL = {"NONE": 0, "WEAK": 1, "MODERATE": 2, "STRONG": 3}


# ===================================================================================== score


@dataclass(slots=True)
class ScoreResult:
    score: float
    components: dict[str, Any]
    classification: str
    evidence: str  # NONE / TRADES / LEADERBOARD / BOTH
    reasons: list[str] = field(default_factory=list)


def components(m: dict[str, Any] | None, lb: dict[str, Any] | None, stats: dict[str, Any] | None,
               lb_limit: int = 100) -> dict[str, float | None]:
    m = m or {}
    lb = lb or {}
    n = m.get("closed_positions") or 0
    roi = m.get("roi")
    shrunk_roi = roi * n / (n + 40) if roi is not None else None

    # long-term profitability
    lt_t = _tanh01(shrunk_roi, 0.10) if shrunk_roi is not None else None
    lt_l = None
    if lb.get("profit_best_rank") is not None:
        lt_l = _rank01(lb.get("profit_best_rank"), lb_limit)
        if (lb.get("profit_value") or 0) <= 0:
            lt_l = 0.3
    elif stats and stats.get("pnl") is not None:
        lt_l = _tanh01(stats["pnl"], 5000.0)  # public stats profit (unit per stats endpoint)
    long_term = _avg([lt_t, lt_l])

    # recent profitability
    r30 = m.get("recent_30d") or {}
    rc_t = None
    if (r30.get("n") or 0) >= 3 and r30.get("roi") is not None:
        rn = r30["n"]
        rc_t = _tanh01(r30["roi"] * rn / (rn + 20), 0.10)
    elif n >= 10 and m.get("last_trade_ts") and r30.get("n") == 0:
        rc_t = 0.4  # established trader, nothing closed in the last 30 days
    rc_l = None
    if lb.get("profit_recent_rank") is not None:
        rc_l = 0.6 + 0.4 * (_rank01(lb["profit_recent_rank"], lb_limit) or 0)
    elif lb.get("profit_days"):
        rc_l = 0.3  # was on profit boards, not in the last 7 days
    recent = _avg([rc_t, rc_l])

    # consistency
    cs_t = None
    if m.get("active_weeks"):
        cs_t = ((m.get("positive_weeks") or 0) + 0.5 * 4) / (m["active_weeks"] + 4)
    cs_l = None
    if lb.get("profit_days"):
        d = lb["profit_days"]
        cs_l = 0.5 * d / (d + 10) + 0.5 * min(1.0, len(lb.get("profit_periods") or []) / 3)
    consistency = _avg([cs_t, cs_l])

    # return on capital
    roc_t = _tanh01(roi, 0.15) if roi is not None and n >= 10 else None
    roc_l = None
    if lb.get("profit_value") and lb.get("volume_value"):
        roc_l = _tanh01(lb["profit_value"] / lb["volume_value"], 0.05)
    return_on_capital = _avg([roc_t, roc_l])

    # risk / drawdowns
    risk = None
    if n >= 10 and m.get("max_drawdown") is not None and m.get("closed_cost"):
        risk = max(0.0, 1.0 - min(1.0, m["max_drawdown"] / max(m["closed_cost"] * 0.25, 1.0)))

    # sample size
    sm_t = n / (n + 40) if n else None
    sm_l = lb["profit_days"] / (lb["profit_days"] + 14) if lb.get("profit_days") else None
    sample = max([x for x in (sm_t, sm_l) if x is not None], default=None)

    # market specialization: a profitable top category with enough positions
    spec = None
    cats = m.get("by_category") or {}
    if cats and n >= 10:
        top_name, top = max(cats.items(), key=lambda kv: kv[1].get("n") or 0)
        share = (top.get("n") or 0) / n
        if top.get("roi") is not None:
            spec = max(0.0, min(1.0, 0.4 + share * 0.3 + (0.3 if top["roi"] > 0 else -0.3)))
    return {"long_term": long_term, "recent": recent, "consistency": consistency,
            "return_on_capital": return_on_capital, "risk": risk, "sample": sample, "specialization": spec}


def score_profile(m: dict[str, Any] | None, lb: dict[str, Any] | None, stats: dict[str, Any] | None,
                  network_score: float | None, prev_class: str | None, peak_score: float | None,
                  lb_limit: int = 100) -> ScoreResult:
    comps = components(m, lb, stats, lb_limit)
    te, le = trade_evidence(m), leaderboard_evidence(lb)
    evidence = {(False, False): "NONE", (True, False): "TRADES", (False, True): "LEADERBOARD",
                (True, True): "BOTH"}[(te != "NONE", le != "NONE")]
    social = (network_score or 0.0) / 100.0
    out_comps: dict[str, Any] = {k: (None if v is None else round(v, 4)) for k, v in comps.items()}
    out_comps["social"] = round(social, 4)
    out_comps["evidence_trades"] = te
    out_comps["evidence_leaderboard"] = le

    avail = {k: v for k, v in comps.items() if v is not None}
    if not avail or evidence == "NONE":
        # no performance evidence: social signals alone can never make a trader look skilled
        s = round(min(20.0, 10.0 + 10.0 * social), 1)
        out_comps["confidence"] = 0.0
        return ScoreResult(s, out_comps, "UNVERIFIED", evidence, ["no public performance evidence"])

    wsum = sum(WEIGHTS[k] for k in avail)
    perf = sum(WEIGHTS[k] * v for k, v in avail.items()) / wsum
    raw = 100.0 * ((1 - SOCIAL_WEIGHT) * perf + SOCIAL_WEIGHT * social)
    conf = comps["sample"] or 0.0
    conf = max(conf, 0.25 if _LEVEL[max(te, le, key=_LEVEL.get)] >= 2 else conf)
    score = round(conf * raw + (1 - conf) * NEUTRAL, 1)
    out_comps["confidence"] = round(conf, 4)
    out_comps["raw"] = round(raw, 1)

    best = max(te, le, key=_LEVEL.get)
    positive = ((m or {}).get("realized_pnl") or 0) > 0 or ((lb or {}).get("profit_value") or 0) > 0
    if te != "NONE" and (m or {}).get("realized_pnl") is not None and m["realized_pnl"] <= 0 and le == "NONE":
        positive = False
    recent = comps["recent"]
    reasons: list[str] = []
    was_good = prev_class in ("ELITE", "PROMISING") or (peak_score or 0) >= 60
    weakening = (recent is not None and recent < 0.4) or (peak_score is not None and peak_score - score >= 12)
    if was_good and weakening:
        cls = "DECLINING"
        reasons.append("previously strong; recent performance or score has weakened")
    elif best == "STRONG" and positive and score >= 70 and (recent is None or recent >= 0.45):
        cls = "ELITE"
        reasons.append("strong, long, positive public track record")
    elif _LEVEL[best] >= 2 and positive and score >= 55:
        cls = "PROMISING"
        reasons.append("positive performance with sufficient evidence emerging")
    elif positive or social >= 0.4 or score >= 45:
        cls = "WATCHLIST"
        reasons.append("interesting, but the evidence is still insufficient")
    else:
        cls = "WATCHLIST" if _LEVEL[best] >= 2 else "UNVERIFIED"
        reasons.append("evidence does not show profitability" if _LEVEL[best] >= 2 else "too little data")
    return ScoreResult(score, out_comps, cls, evidence, reasons)


# ===================================================================================== network


def network_score(follower_classes: list[tuple[str, float | None]], following_classes: list[tuple[str, float | None]],
                  counterparty_classes: list[tuple[str, float | None]]) -> tuple[float, dict[str, Any]]:
    """Connections to consistently profitable traders (a discovery signal, not proof of skill).

    Each list holds (classification, score) of the neighbours.
    """
    def good(xs: list[tuple[str, float | None]]) -> tuple[float, int]:
        w = [GOOD.get(c, 0.0) for c, _ in xs]
        return sum(w), sum(1 for c, _ in xs if c in ("ELITE", "PROMISING"))

    fb, fb_n = good(follower_classes)
    fg, fg_n = good(following_classes)
    cp, cp_n = good(counterparty_classes)
    x = 1.0 * fb + 0.6 * fg + 0.3 * cp
    val = round(100.0 * (1.0 - math.exp(-x / 2.5)), 1)
    fq = [s for _, s in follower_classes if s is not None]
    return val, {"followed_by_strong": fb_n, "follows_strong": fg_n, "counterparty_strong": cp_n,
                 "followers_known": len(follower_classes), "following_known": len(following_classes),
                 "follower_quality": round(sum(fq) / len(fq), 1) if fq else None}


# ===================================================================================== priority

SOURCE_BASE = {
    "LEADERBOARD": 60.0,
    "FOLLOWING": 45.0,  # accounts a trader chose to follow
    "FOLLOWER": 30.0,
    "COUNTERPARTY": 28.0,
    "FEED": 25.0,
    "MANUAL": 90.0,
    "SEED": 80.0,
}


def investigate_priority(source: str, *, rank: int | None = None, parent_score: float | None = None,
                         parent_class: str | None = None, hints: dict[str, Any] | None = None,
                         strong_links: int = 0, source_yield: float | None = None,
                         parent_yield: float | None = None, depth: int = 0) -> float:
    """How urgently a newly discovered (or re-discovered) profile should be investigated, 0–100.

    A profitable trader with 500 followers should not have them investigated at random: the
    followers who carry visible activity hints, are linked to several strong accounts, or were
    found through paths that produced good traders before, come first.
    """
    p = SOURCE_BASE.get(source, 20.0)
    if rank is not None:
        p += 30.0 * (_rank01(rank) or 0.0)
    if parent_class in ("ELITE", "PROMISING") and parent_score is not None:
        p += 0.25 * parent_score
    elif parent_score is not None:
        p += 0.08 * parent_score
    h = hints or {}
    if h.get("follower_count"):
        p += min(8.0, 2.0 * math.log10(1 + h["follower_count"]))
    for k in ("pnl", "profit", "projected_pnl"):
        if h.get(k) is not None:
            p += 10.0 if h[k] > 0 else -5.0
            break
    if h.get("volume") or h.get("num_markets_traded"):
        p += 4.0  # visible trading activity
    p += min(20.0, 6.0 * strong_links)
    if source_yield is not None:
        p += 25.0 * (source_yield - 0.05)  # learned: share of this path's finds that proved strong
    if parent_yield is not None:
        p += 30.0 * (parent_yield - 0.05)
    p -= 3.0 * max(0, depth - 1)
    return round(max(0.0, min(100.0, p)), 2)


def expand_priority(score: float | None, classification: str, best_rank: int | None,
                    follower_count: int | None, following_count: int | None) -> float:
    """How valuable reading this profile's follower/following lists is."""
    p = (score or 0.0) * 0.6
    p += {"ELITE": 35.0, "PROMISING": 25.0, "WATCHLIST": 8.0, "DECLINING": 10.0}.get(classification, 0.0)
    if best_rank is not None:
        p += 20.0 * (_rank01(best_rank) or 0.0)
    if not (follower_count or following_count):
        p -= 40.0  # nothing to read
    return round(max(0.0, min(100.0, p)), 2)


REINVESTIGATE_SECONDS = {
    "ELITE": 6 * 3600, "PROMISING": 12 * 3600, "DECLINING": 12 * 3600, "WATCHLIST": 2 * 86400,
    "UNVERIFIED": 7 * 86400,
}
REEXPAND_SECONDS = {"ELITE": 2 * 86400, "PROMISING": 3 * 86400, "DECLINING": 7 * 86400, "WATCHLIST": 14 * 86400}
