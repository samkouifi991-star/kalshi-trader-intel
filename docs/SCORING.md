# Trader Intelligence Score and classes

Code: `kintel/scoring.py`. All inputs are public.

## Evidence

| Source | NONE | WEAK | MODERATE | STRONG |
|---|---|---|---|---|
| Public trades | no closed positions | some | ≥25 closed, ≥14 days, ≥3 active weeks | ≥100 closed, ≥30 days, ≥6 active weeks |
| Leaderboards (profit) | never on a profit board | <5 distinct days | ≥5 days | ≥30 days, or ≥14 days on ≥2 periods |

## Components (0–1) and weights

| Component | Weight | From trades | From leaderboards |
|---|---|---|---|
| Long-term profitability | 25% | ROI shrunk by n/(n+40) | best profit rank (value ≤ 0 → low) |
| Recent profitability | 15% | last-30-day ROI, shrunk | rank on a non-default (weekly/monthly) board in the last 7 days |
| Consistency | 20% | profitable weeks / active weeks, shrunk toward 50% | distinct days on profit boards, number of periods |
| Return on capital | 10% | ROI (≥10 closed) | profit / volume |
| Risk / drawdowns | 10% | max drawdown vs. capital deployed | — |
| Sample size | 10% | n/(n+40) | days/(days+14) |
| Market specialization | 5% | profitable dominant category | — |
| Social signals | **5% max** | network discovery score | |

Missing components are left out and the rest re-weighted, except social, which stays at 5%.
The result is pulled toward a neutral 35 in proportion to the lack of evidence (confidence =
the sample component), so a short winning streak cannot produce a high score.

## Classes

* **Unverified**: no public performance evidence. Social signals cannot change this.
* **Elite**: strong evidence, positive, score ≥ 70, recent performance not weak.
* **Promising**: at least moderate evidence, positive, score ≥ 55.
* **Declining**: previously Elite/Promising (or peak score ≥ 60) and either recent performance
  is weak or the score fell ≥ 12 points from its peak.
* **Watchlist**: interesting (positive, socially connected, or score ≥ 45) but not enough evidence.

## Network discovery score (0–100)

`100 × (1 − e^(−x/2.5))` with `x = 1.0 × Σ strong followers + 0.6 × Σ strong accounts followed
+ 0.3 × Σ strong counterparties` (Elite = 1, Promising = 0.7, Declining = 0.3, Watchlist = 0.15).
It is a discovery signal: following someone does not mean copying them.

## Discovery priority (0–100)

`investigate_priority` combines: discovery path (leaderboard 60, following 45, follower 30,
counterparty 28, feed 25), leaderboard rank, the parent's score and class, activity hints in the
list entry (follower count, any public P&L or volume), links to strong traders, the learned
yield of the path and of the parent account, and a depth penalty. Learned yields are shrunk
toward the overall rate so one lucky find does not dominate.
