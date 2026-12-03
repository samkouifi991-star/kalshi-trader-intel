"""Configuration, from environment variables (optionally a git-ignored ``.env`` file).

Secrets are ``SecretStr`` so they never appear in logs or ``repr``; ``Settings.redacted``
is the only way configuration is displayed.
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


def csv(value: str, keep_empty: bool = False) -> list[str]:
    out: list[str] = []
    for x in value.split(","):
        x = x.strip()
        if (x or keep_empty) and x not in out:
            out.append(x)
    return out


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=os.environ.get("KINTEL_ENV_FILE", ".env"),
                                      env_file_encoding="utf-8", extra="ignore", case_sensitive=False)

    # ------------------------------------------------------------------ runtime
    database_url: str = Field("sqlite+aiosqlite:///./data/kintel.db", alias="DATABASE_URL")
    data_dir: Path = Field(Path("./data"), alias="KINTEL_DATA_DIR")
    log_level: str = Field("INFO", alias="KINTEL_LOG_LEVEL")

    # ------------------------------------------------------------------ Kalshi (public, read-only)
    social_url: str = Field("https://api.elections.kalshi.com/v1/social", alias="KALSHI_SOCIAL_URL")
    trade_api_url: str = Field("https://api.elections.kalshi.com/trade-api/v2", alias="KALSHI_TRADE_API_URL")
    web_url: str = Field("https://kalshi.com", alias="KALSHI_WEB_URL")
    profile_url_template: str = Field("{web}/ideas/profiles/{nickname}", alias="KALSHI_PROFILE_URL_TEMPLATE")
    user_agent: str = Field("kalshi-trader-intel/1.0 (public data research)", alias="KINTEL_USER_AGENT")
    # Optional: YOUR OWN logged-in web session, only if a list Kalshi shows to logged-in users is
    # needed. Never a password. Put it in the env file on the server, never in chat or git.
    social_cookie: SecretStr | None = Field(None, alias="KALSHI_SOCIAL_COOKIE")
    social_bearer: SecretStr | None = Field(None, alias="KALSHI_SOCIAL_BEARER")

    # Endpoint paths (Kalshi Social is undocumented, so every path is configurable).
    trades_path: str = Field("/trades", alias="KALSHI_SOCIAL_TRADES_PATH")  # observed live 2026-10
    profile_path: str = Field("/profile", alias="KALSHI_SOCIAL_PROFILE_PATH")  # observed live 2026-10
    leaderboard_path: str = Field("/leaderboard", alias="KALSHI_SOCIAL_LEADERBOARD_PATH")  # observed live
    # NOT documented / not yet observed: candidates are probed a few times a day and the first one
    # that returns a recognisable list is used. 401/403 is recorded as "needs login".
    followers_paths: str = Field("/profile/followers,/followers", alias="KALSHI_SOCIAL_FOLLOWERS_PATHS")
    following_paths: str = Field("/profile/following,/following", alias="KALSHI_SOCIAL_FOLLOWING_PATHS")
    stats_paths: str = Field("/profile/metrics,/profile/stats", alias="KALSHI_SOCIAL_STATS_PATHS")

    # ------------------------------------------------------------------ rate limits / resources
    rps: float = Field(1.0, alias="KINTEL_RPS", gt=0)  # sustained requests per second (all endpoints)
    min_rps: float = Field(0.05, alias="KINTEL_MIN_RPS", gt=0)  # floor after repeated 429s
    backoff_max: float = Field(300.0, alias="KINTEL_429_BACKOFF_MAX_SECONDS", ge=5)
    concurrency: int = Field(2, alias="KINTEL_CONCURRENCY", ge=1, le=16)
    max_profiles: int = Field(250_000, alias="KINTEL_MAX_PROFILES", ge=100)
    queue_max_pending: int = Field(100_000, alias="KINTEL_QUEUE_MAX_PENDING", ge=100)
    max_depth: int = Field(6, alias="KINTEL_MAX_DEPTH", ge=0)
    daily_request_budget: int = Field(60_000, alias="KINTEL_DAILY_REQUEST_BUDGET", ge=100)

    # ------------------------------------------------------------------ schedules (seconds)
    leaderboard_interval: float = Field(3600.0, alias="KINTEL_LEADERBOARD_INTERVAL", ge=300)
    feed_interval: float = Field(300.0, alias="KINTEL_FEED_INTERVAL", ge=30)
    probe_interval: float = Field(6 * 3600.0, alias="KINTEL_PROBE_INTERVAL", ge=600)
    rescore_interval: float = Field(600.0, alias="KINTEL_RESCORE_INTERVAL", ge=30)
    report_interval: float = Field(3600.0, alias="KINTEL_REPORT_INTERVAL", ge=300)
    backup_interval: float = Field(6 * 3600.0, alias="KINTEL_BACKUP_INTERVAL", ge=600)
    backup_keep: int = Field(28, alias="KINTEL_BACKUP_KEEP", ge=1)

    # ------------------------------------------------------------------ leaderboard
    leaderboard_metrics: str = Field("projected_pnl,volume,num_markets_traded", alias="KINTEL_LEADERBOARD_METRICS")
    # "" = Kalshi's default board (observed: all-time). Other values UNVERIFIED: a board identical to
    # the default is flagged period_ignored and not counted as separate evidence.
    leaderboard_periods: str = Field(",daily,weekly,monthly", alias="KINTEL_LEADERBOARD_PERIODS")
    leaderboard_period_param: str = Field("time_period", alias="KINTEL_LEADERBOARD_PERIOD_PARAM")
    leaderboard_categories: str = Field("", alias="KINTEL_LEADERBOARD_CATEGORIES")
    leaderboard_category_param: str = Field("category", alias="KINTEL_LEADERBOARD_CATEGORY_PARAM")
    leaderboard_limit: int = Field(100, alias="KINTEL_LEADERBOARD_LIMIT", ge=1, le=1000)
    # Units of money leaderboard values are UNVERIFIED (raw values like 8237927 were observed).
    # The raw value is always stored; the divisor converts to dollars for display and scoring.
    leaderboard_money_divisor: float = Field(100.0, alias="KINTEL_LEADERBOARD_MONEY_DIVISOR", gt=0)

    # ------------------------------------------------------------------ crawling
    follow_page_size: int = Field(100, alias="KINTEL_FOLLOW_PAGE_SIZE", ge=1, le=500)
    follow_max_pages: int = Field(20, alias="KINTEL_FOLLOW_MAX_PAGES", ge=1)
    trades_page_size: int = Field(500, alias="KINTEL_TRADES_PAGE_SIZE", ge=1, le=1000)
    trades_max_pages: int = Field(6, alias="KINTEL_TRADES_MAX_PAGES", ge=1)
    feed_page_size: int = Field(200, alias="KINTEL_FEED_PAGE_SIZE", ge=1, le=1000)
    # EXPAND tasks (read follower/following lists) below this priority are not queued at all.
    # 0 = expand every account that has followers/following, in priority order (weak ones last).
    expand_min_priority: float = Field(0.0, alias="KINTEL_EXPAND_MIN_PRIORITY", ge=0)

    # ------------------------------------------------------------------ dashboard / alerts
    api_host: str = Field("127.0.0.1", alias="KINTEL_API_HOST")
    api_port: int = Field(8100, alias="KINTEL_API_PORT")
    dashboard_token: SecretStr | None = Field(None, alias="KINTEL_DASHBOARD_TOKEN")
    web_dist: Path = Field(Path("./web/dist"), alias="KINTEL_WEB_DIST")
    report_webhook_url: SecretStr | None = Field(None, alias="KINTEL_REPORT_WEBHOOK_URL")

    @property
    def has_session(self) -> bool:
        return self.social_cookie is not None or self.social_bearer is not None

    def profile_url(self, nickname: str) -> str:
        return self.profile_url_template.format(web=self.web_url.rstrip("/"), nickname=nickname)

    def redacted(self) -> dict[str, object]:
        out: dict[str, object] = {}
        for name, value in self.model_dump().items():
            if isinstance(getattr(self, name), SecretStr):
                out[name] = "set" if value is not None else None
            elif name == "database_url" and "@" in str(value):
                scheme, rest = str(value).split("://", 1)
                out[name] = f"{scheme}://***@{rest.rsplit('@', 1)[1]}"
            else:
                out[name] = str(value) if isinstance(value, Path) else value
        return out


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
