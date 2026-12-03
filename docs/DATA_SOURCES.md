# Kalshi data sources

All requests go to Kalshi's public endpoints through one rate limiter
(`KINTEL_RPS`, a rolling 24h budget, exponential back-off on HTTP 429 that honours
`Retry-After`). Kalshi Social is the undocumented API behind kalshi.com's profiles and
leaderboard, so every path is configurable and every unrecognised reply is reported as such,
never interpreted as "empty".

Base: `https://api.elections.kalshi.com/v1/social` (`KALSHI_SOCIAL_URL`).

| Purpose | Request | Status |
|---|---|---|
| Leaderboard | `GET /leaderboard?metric_name=projected_pnl\|volume\|num_markets_traded&limit≤100` → `{"rank_list":[{nickname, social_id, value, rank, is_anonymous}]}` | Observed live 2026-10 |
| Leaderboard period / category | extra parameter `time_period=` / `category=` (names configurable) | **Unverified.** A board identical to the default one is flagged "ignored" and not stored twice. |
| Profile | `GET /profile?nickname=` → `{"social_profile": {social_id, nickname, follower_count, following_count, posts_count, joined_at, profile_view_count, top_categories, description}}` | Observed live |
| Public trades | `GET /trades?nickname=&page_size=&cursor=` → `{"trades":[...], "cursor", "visibility_state"}`; hidden = HTTP 200 with an empty list and `"hidden"` | Observed live |
| Public feed | `GET /trades?page_size=` (no nickname). Kalshi names a party only when their activity is public. | Observed live |
| Followers / following lists | candidates `/profile/followers`, `/followers` / `/profile/following`, `/following` with `nickname`, `limit`, `cursor` | **Unverified**, probed |
| Profile stats | candidates `/profile/metrics`, `/profile/stats` | **Unverified**, probed |
| Market results | official Trade API `GET /trade-api/v2/markets?tickers=a,b` | Documented |

## Facts the analysis relies on (verified live)

* `price_dollars` on a social trade is the YES price for YES and NO takers alike.
* `taker_side` is the outcome side the taker gained, whatever `taker_action` says. The maker
  gained the opposite side.
* Kalshi's leaderboard "profit" includes open positions valued at recent prices (Kalshi help
  center), so it is shown as "leaderboard profit", never as realized profit.
* Trading-stats visibility and positions visibility are separate privacy settings. Follower
  and following counts are always public.

## How the probe classifies an endpoint

| Reply | Recorded as | Effect |
|---|---|---|
| 200 with a recognisable list | `OK` + path | Lists are read for every queued EXPAND task |
| 401 / 403 | `AUTH_REQUIRED` | Lists are skipped; the limitation is shown on the dashboard |
| 404 / 405 on every candidate | `NOT_SUPPORTED` | Same |
| 200 with an unknown shape | `UNRECOGNISED` | Same; the reply's keys are kept for debugging |
| hidden on a sample profile | next sample is tried | |

When a list endpoint becomes readable, the strongest profiles are queued for expansion at once.

## Finding the real paths

If the probe reports `NOT_SUPPORTED`, open a trader's profile on kalshi.com in your own
browser with DevTools → Network (Fetch/XHR), click "Followers", and note the request under
`/v1/social/`. Put that path in `KALSHI_SOCIAL_FOLLOWERS_PATHS` (and the following one in
`KALSHI_SOCIAL_FOLLOWING_PATHS`), then run `kintel probe`.

If that request only works while logged in, you may put **your own** session cookie in
`KALSHI_SOCIAL_COOKIE` in the server's env file. It is a session value, never your password;
it expires, is never logged, and is never stored in the database. Only do this if Kalshi's
Terms of Service allow it.
