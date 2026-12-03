import json
from pathlib import Path

from kintel import scoring
from kintel.analysis import MarketResult, analyze, category_of, to_fill
from tests.fake_kalshi import T0, FakeKalshi

FIX = Path(__file__).parent / "fixtures"
DAY = 86400.0


def test_live_fixture_fills_parse_with_yes_price_and_taker_side() -> None:
    trades = json.loads((FIX / "social_trades_trader.json").read_text())["trades"]
    fills = [to_fill(t, "public_trader_2") for t in trades]
    fills = [f for f in fills if f]
    assert fills, "the captured trader's own trades must parse"
    f = fills[0]
    # taker_side "yes" with taker_action "sell": the taker GAINED yes at the YES price 0.9070
    assert f.side == "yes" and abs(f.yes_price - 0.907) < 1e-9 and f.role == "taker"


def test_realized_pnl_from_sells_and_settlement_and_open_valuation_kept_apart() -> None:
    k = FakeKalshi()
    # +2.00: buy 10 YES @0.40, sell 10 YES @0.60
    k.trade("al", "KXNBA-A", "yes", "buy", 0.40, 10, T0 - 10 * DAY)
    k.trade("al", "KXNBA-A", "yes", "sell", 0.60, 10, T0 - 9 * DAY)
    # +3.50: buy 5 NO @0.30 (as maker), market settles NO
    k.trade("al", "KXBTC-B", "no", "buy", 0.30, 5, T0 - 8 * DAY, role="maker", other="zed")
    # open: buy 4 YES @0.50, last price 0.70 -> unrealized +0.80, NOT realized
    k.trade("al", "KXFED-C", "yes", "buy", 0.50, 4, T0 - DAY)
    markets = {"KXBTC-B": MarketResult("finalized", 0.0, 0.01, T0 - 7 * DAY),
               "KXFED-C": MarketResult("active", None, 0.70, None)}
    m = analyze(k.trades["al"], "al", markets, T0, history_complete=True).metrics
    assert m["closed_positions"] == 2
    assert abs(m["realized_pnl"] - 5.5) < 1e-6
    assert abs(m["open_valuation"] - 0.8) < 1e-6 and m["open_positions"] == 1
    assert m["wins"] == 2 and m["win_rate"] == 1.0
    assert abs(m["roi"] - 5.5 / (4.0 + 1.5)) < 1e-3
    assert m["by_category"]["Sports"]["pnl"] == 2.0 and m["by_category"]["Crypto"]["pnl"] == 3.5
    assert m["top_counterparties"][0][0] == "zed"


def test_unknown_baseline_sells_are_excluded_not_invented() -> None:
    k = FakeKalshi()
    k.trade("al", "KXNBA-A", "yes", "sell", 0.60, 10, T0 - 2 * DAY)  # position opened before our window
    m = analyze(k.trades["al"], "al", {}, T0, history_complete=False).metrics
    assert m["closed_positions"] == 0 and m["realized_pnl"] is None
    assert m["fills_excluded_unknown_baseline"] == 1 and m["open_positions"] == 0


def test_category_inference() -> None:
    assert category_of("KXBTC15M-26SEP221915-15") == "Crypto"
    assert category_of("KXMLBGAME-26OCT062130MILSD-SD") == "Sports"
    assert category_of("WEIRD-1") == "Other"


def _metrics(n: int, roi: float, span: float, weeks: int, pos_weeks: int, recent_roi: float) -> dict:
    cost = 50.0 * n
    return {"closed_positions": n, "roi": roi, "realized_pnl": roi * cost, "closed_cost": cost, "span_days": span,
            "active_weeks": weeks, "positive_weeks": pos_weeks, "max_drawdown": cost * 0.03,
            "recent_30d": {"n": max(3, n // 4), "roi": recent_roi, "pnl": recent_roi * cost / 4},
            "by_category": {"Sports": {"n": n, "roi": roi, "pnl": roi * cost}}, "last_trade_ts": T0}


def test_no_evidence_is_unverified_even_with_strong_social_signals() -> None:
    r = scoring.score_profile(None, None, None, network_score=100.0, prev_class=None, peak_score=None)
    assert r.classification == "UNVERIFIED" and r.score <= 20


def test_short_winning_streak_is_not_promising() -> None:
    r = scoring.score_profile(_metrics(5, 0.8, 3, 1, 1, 0.8), None, None, 0, None, None)
    assert r.classification not in ("ELITE", "PROMISING")
    assert r.score < 55


def test_long_consistent_record_is_elite_and_social_cannot_outweigh() -> None:
    m = _metrics(400, 0.12, 120, 16, 13, 0.10)
    elite = scoring.score_profile(m, None, None, 0, None, None)
    assert elite.classification == "ELITE", elite
    social = scoring.score_profile(m, None, None, 100, None, None)
    assert 0 < social.score - elite.score <= 5.0  # social is capped at 5% of the score


def test_declining_when_recent_performance_weakens() -> None:
    m = _metrics(400, 0.12, 120, 16, 13, -0.25)
    r = scoring.score_profile(m, None, None, 0, prev_class="ELITE", peak_score=80)
    assert r.classification == "DECLINING"


def test_leaderboard_only_evidence() -> None:
    lb = {"profit_best_rank": 3, "profit_value": 50000.0, "volume_value": 900000.0, "profit_days": 40,
          "profit_periods": ["default", "weekly"], "profit_recent_rank": 5}
    r = scoring.score_profile(None, lb, None, 0, None, None)
    assert r.evidence == "LEADERBOARD" and r.classification in ("ELITE", "PROMISING")
    few = scoring.score_profile(None, {**lb, "profit_days": 1, "profit_periods": ["default"]}, None, 0, None, None)
    assert few.classification not in ("ELITE", "PROMISING")


def test_priority_prefers_active_connected_followers_from_productive_paths() -> None:
    plain = scoring.investigate_priority("FOLLOWER", parent_score=80, parent_class="ELITE", depth=1)
    active = scoring.investigate_priority("FOLLOWER", parent_score=80, parent_class="ELITE", depth=1,
                                          hints={"follower_count": 300, "pnl": 1200.0, "volume": 5e4},
                                          strong_links=2, parent_yield=0.3)
    weak_parent = scoring.investigate_priority("FOLLOWER", parent_score=20, parent_class="WATCHLIST", depth=1)
    assert active > plain > weak_parent
    assert scoring.investigate_priority("FOLLOWER", depth=6) < scoring.investigate_priority("FOLLOWER", depth=1)


def test_network_score_counts_strong_neighbours() -> None:
    v0, _ = scoring.network_score([], [], [])
    v1, d = scoring.network_score([("ELITE", 80), ("PROMISING", 60)], [("ELITE", 90)], [])
    assert v0 == 0 and v1 > 40 and d["followed_by_strong"] == 2 and d["follows_strong"] == 1
