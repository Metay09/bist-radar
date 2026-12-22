from functools import lru_cache
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
    app_name: str = "BIST Radar"
    trading_mode: Literal["paper", "live"] = "paper"
    live_trading: bool = False
    database_url: str = "sqlite:///./bist_radar.db"
    timezone: str = "Europe/Istanbul"
    min_data_quality_score: float = 90
    data_stale_minutes: int = 1440
    provider_price_tolerance_percent: float = 0.25
    ema_fast: int = 20
    ema_medium: int = 50
    ema_slow: int = 200
    rsi_period: int = 14
    rvol_lookback: int = 20
    breakout_lookback: int = 20
    max_risk_per_trade_percent: float = 0.75
    min_risk_reward: float = 2.0
    max_position_percent: float = 20
    paper_default_account_equity: float = 100000
    commission_bps: float = 10
    slippage_bps: float = 5
    execution_model: Literal["NEXT_BAR_OPEN"] = "NEXT_BAR_OPEN"
    max_entry_gap_percent: float = 3
    intrabar_ambiguity_policy: Literal["STOP_FIRST"] = "STOP_FIRST"
    max_open_positions: int = 5
    max_total_open_risk_percent: float = 3
    reject_possible_corporate_action: bool = True
    data_environment: Literal["fixture", "research", "production"] = "fixture"
    require_verified_calendar: bool = True
    raw_payload_archive_enabled: bool = False
    raw_payload_retention_days: int = 7
    research_price_mode: Literal["adjusted", "unadjusted"] = "adjusted"
    research_cache_dir: str = "data/research-cache"
    research_cache_ttl_hours: int = 24
    research_download_attempts: int = 3
    research_batch_size: int = 25
    intraday_provider_batch_size: int = 25
    intraday_provider_max_concurrency: int = 1
    intraday_provider_retry_limit: int = 2
    min_warmup_bars: int = 200
    min_avg_daily_value_traded: float = 0
    min_avg_daily_volume: float = 0
    min_history_bars: int = 200
    min_price: float = 0
    bist_daily_close_time: str = "18:10"
    research_close_delay_minutes: int = 30
    intraday_scan_minutes: int = 15
    intraday_signal_cooldown_minutes: int = 60
    intraday_signal_upgrade_points: int = 5
    intraday_stale_minutes: int = 45
    intraday_frame_lookback_days: int = 45
    paper_max_participation_rate: float = 0.10
    storage_destructive_purge_enabled: bool = False
    storage_backfill_prediction_retention_days: int = 365
    storage_online_prediction_retention_days: int | None = None
    ml_mode: Literal["shadow"] = "shadow"
    allow_ml_to_change_radar: bool = False
    ml_training_threshold: int = 200
    research_15m_lookback_days: int = 59
    research_5m_lookback_days: int = 59
    research_5m_liquid_symbols: int = 30
    research_latency_min_symbols: int = 20
    research_latency_max_symbols: int = 30
    research_latency_policy_version: str = "latency-v1"
    research_latency_min_sessions: int = 3
    research_latency_min_completeness: float = 0.9
    research_latency_ready_p95_seconds: int = 180
    research_latency_degraded_p95_seconds: int = 300
    research_latency_max_observation_age_minutes: int = 30
    research_retrain_min_new_labels: int = 50
    research_retrain_min_total_labels: int = 250
    research_retrain_min_elapsed_hours: int = 168
    research_health_stale_hours: int = 26
    research_governance_min_oos: int = 500
    research_governance_min_folds: int = 3
    research_governance_min_winning_fold_ratio: float = 0.67
    research_governance_max_drawdown_r: float = 15
    auto_promotion: bool = False
    api_host: str = "127.0.0.1"
    api_port: int = 8765
    telegram_bot_token: str | None = Field(default=None, repr=False)
    telegram_chat_id: str | None = Field(default=None, repr=False)
    telegram_enabled: bool = False
    telegram_alert_types: str = (
        "STRONG_CANDIDATE,VERY_STRONG_CANDIDATE,SIGNAL_UPGRADED,"
        "PAPER_TRADE_OPENED,PAPER_TRADE_CLOSED,PROVIDER_STALE,PROVIDER_RECOVERED,DAILY_SUMMARY"
    )
    telegram_cooldown_minutes: int = 60
    telegram_upgrade_points: int = 5
    max_alert_data_age_minutes: int = 45
    web_port: int = 8770

    @model_validator(mode="after")
    def reject_live(self) -> "Settings":
        if self.trading_mode != "paper":
            raise ValueError("LIVE TRADING IS DISABLED: TRADING_MODE must be paper")
        if self.live_trading:
            raise ValueError("LIVE TRADING IS DISABLED: LIVE_TRADING must be false")
        if self.data_environment == "production" and not self.require_verified_calendar:
            raise ValueError("production requires verified calendar")
        if self.ml_mode != "shadow" or self.allow_ml_to_change_radar:
            raise ValueError("ML is diagnostic-only: shadow mode is mandatory")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
