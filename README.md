# Kalshi Trader Intelligence & Social Network Discovery Agent

An autonomous research agent that discovers public Kalshi trader profiles, investigates them,
maps who follows whom, scores traders on their public track record, and keeps a permanent
history so it can tell who is improving, who is declining, and whether its own earlier
assessments held up.

**It is read-only.** There is no trading code in this project, it needs no Kalshi API key, and
it never asks for or stores a password. It reads only what Kalshi shows publicly, respects every
privacy setting, and records hidden profiles or lists as hidden instead of working around them.

## What it does

| Area | How |
|---|---|
| Leaderboard discovery | Reads every configured leaderboard (profit, volume, markets traded × periods × categories) on a schedule, stores a snapshot each time, records rank moves, new entries and drop-offs, and queues new traders. All 100 ranks are read, not just the top 10. |
| Deep profile exploration | For each profile: public profile fields, public trade history (paginated), counterparties named on its trades, and (when Kalshi exposes them) the follower and following lists, paginated. |
| Recursive discovery | Every account found in a list is queued, investigated, and its own lists read in turn, up to `KINTEL_MAX_DEPTH` hops. A visited-profile table, one queue row per (profile, task), and case-insensitive matching prevent duplicate work. |
| Prioritised queue | A profitable trader with 500 followers does not get them investigated at random: followers carrying activity hints, linked to several strong traders, or found through paths that produced strong traders before, go first. The agent learns those path yields as it goes. |
| Performance analysis | Positions are reconstructed from public trades: realized P&L (sells + final settlements), open-position valuation (kept separate, never called realized), volume, win rate with a 90% lower bound, ROI, average size, entry price, holding period, profit by category, recent vs. earlier, largest win/loss, drawdown, weekly consistency. Unavailable numbers stay "unavailable". |
| Social network | A graph of FOLLOWS and COUNTERPARTY relationships, a network discovery score, and lists of accounts followed by, or following, several strong traders. Relationships are discovery signals only. |
| Scoring | A 0–100 Trader Intelligence Score and the classes Elite / Promising / Watchlist / Declining / Unverified. Social signals are capped at 5% and can never lift an account without performance evidence. See [docs/SCORING.md](docs/SCORING.md). |
| Continuous learning | Every investigation updates the profile in place and writes a snapshot. The daily summary checks traders rated Elite/Promising a week or more ago against how they are rated now. |
| Reports | An hourly report of meaningful changes (or a one-line "no significant discoveries"), plus a daily summary. Optional webhook delivery (Slack/Discord). |
| Dashboard | Overview, Leaderboard, Trader Database, Trader Profile, Social Network (interactive graph), Discovery Queue, Watchlist, Declining Traders, Research History. Every username is clickable, including followers and following inside a profile. |
| Operations | Persistent background worker (systemd or Docker, auto-restart), persistent queue that resumes after a crash, retries with back-off, a shared rate limiter with 429 back-off, a daily request budget, CPU/memory limits, error log, heartbeat, and scheduled database backups. |

## Data access: what is confirmed and what is not

Read [docs/DATA_SOURCES.md](docs/DATA_SOURCES.md). In short:

* **Confirmed public** (observed live in October 2026): leaderboards, profiles (follower and
  following *counts* are always public), each trader's public trade history, and the public
  trade feed.
* **Not yet confirmed:** whether follower/following *lists* and per-profile stats are publicly
  readable, and at which path. The agent probes a few candidate paths a few times a day and
  shows the result on the Overview page. If Kalshi requires a login for them, the agent records
  that and continues with everything else. You can optionally give it **your own** browser
  session (never your password) in the env file; see `.env.example`.
* Leaderboard money values: the unit (cents vs. dollars) is not yet verified. The raw value is
  stored; `KINTEL_LEADERBOARD_MONEY_DIVISOR` converts it for display.

## Quick start

```bash
cp .env.example .env && chmod 600 .env     # review the rate limits
docker compose up -d --build
open http://127.0.0.1:8100
docker compose logs -f worker
```

Without Docker:

```bash
python3 -m venv .venv && . .venv/bin/activate && pip install -e '.[dev]'
(cd web && npm ci && npm run build)
kintel all                 # worker + dashboard, supervised
```

On a server with systemd: `sudo deploy/scripts/install-systemd.sh`.

Useful commands:

```bash
kintel probe               # which list/stats endpoints are readable right now
kintel leaderboard         # read the leaderboards once
kintel investigate NICK    # investigate one profile now and print the result
kintel add NICK            # queue a profile
kintel report [--daily]    # print a report for the last hour / day
kintel backup              # copy the database to $KINTEL_DATA_DIR/backups
```

## Tests

```bash
pytest -q          # runs the real client, crawler, worker and API against a scripted fake Kalshi
ruff check .
(cd web && npm run typecheck)
```

## Responsible use

Collect only public data, keep the default rate limits or lower, and follow Kalshi's Terms of
Service. A trader's ranking here is research, not advice, and past results do not predict
future ones.
