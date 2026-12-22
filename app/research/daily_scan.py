"""After-close daily research refresh. Never publish an incomplete session as current."""

from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from app.backtest.research_replay import research_scan
from app.core.config import get_settings
from app.data.research import load_universe
from app.data.research_repository import ResearchRepository
from app.data.yfinance_provider import YFinanceResearchProvider
from app.database.base import SessionLocal, WorkerStateRow
from app.market.calendar import MarketSession, bist_calendar
from app.universe.service import UniverseRepository


def latest_closed_session(now: datetime) -> MarketSession | None:
    calendar = bist_calendar()
    current = calendar.session(now)
    for offset in range(11):
        session = calendar.session(current.day - timedelta(days=offset))
        if not session.verified:
            return None
        if session.closes_at and now >= session.closes_at + timedelta(
            minutes=get_settings().research_close_delay_minutes
        ):
            return session
    return None


class DailyResearchUpdater:
    def __init__(
        self,
        provider: YFinanceResearchProvider | None = None,
        session_factory: Any = SessionLocal,
    ) -> None:
        settings = get_settings()
        self.provider = provider or YFinanceResearchProvider(
            attempts=settings.research_download_attempts,
            price_mode=settings.research_price_mode,
            max_concurrency=settings.intraday_provider_max_concurrency,
        )
        self.session_factory = session_factory
        self.repository = ResearchRepository(session_factory)
        self.universe = UniverseRepository(session_factory)

    def due(self, now: datetime) -> bool:
        target = latest_closed_session(now)
        if target is None or target.closes_at is None:
            return False
        with self.session_factory() as session:
            state = session.get(WorkerStateRow, "daily_research_scan")
            if state and state.last_processed_bar is not None:
                stamp = state.last_processed_bar
                if stamp.tzinfo is None:
                    stamp = stamp.replace(tzinfo=UTC)
                if stamp >= target.closes_at:
                    return False
            if state and state.last_failure_at is not None:
                stamp = state.last_failure_at
                if stamp.tzinfo is None:
                    stamp = stamp.replace(tzinfo=UTC)
                if now - stamp < timedelta(hours=1):
                    return False
        return True

    def run(self, now: datetime) -> tuple[dict[str, object], datetime]:
        target = latest_closed_session(now)
        if target is None or target.closes_at is None:
            raise ValueError("NO_VERIFIED_COMPLETED_SESSION")
        settings = get_settings()
        tz = bist_calendar().timezone
        symbols = self.universe.active_symbols()
        if not symbols:
            symbols = [
                m.symbol
                for m in load_universe(Path("config/universes/bist100.csv")).members
                if m.active
            ]
        symbols = sorted(set(symbols) - {"XU100"})
        if not symbols:
            raise ValueError("NO_DAILY_UNIVERSE")
        end = target.day + timedelta(days=1)
        start = end - timedelta(days=max(400, settings.min_warmup_bars * 2))
        benchmark = self.provider.download("XU100", start, end)
        index_bars = [b for b in benchmark.bars if b.timestamp.astimezone(tz).date() <= target.day]
        if not index_bars or index_bars[-1].timestamp.astimezone(tz).date() != target.day:
            raise ValueError("STALE_DAILY_BENCHMARK")
        if len(index_bars) < settings.min_warmup_bars:
            raise ValueError("INSUFFICIENT_DAILY_BENCHMARK")
        candidates: list[dict[str, object]] = []
        rejected: Counter[str] = Counter()
        failed = stale = found = 0
        batch_size = max(1, settings.research_batch_size)
        for offset in range(0, len(symbols), batch_size):
            batch = symbols[offset : offset + batch_size]
            downloaded, errors = self.provider.download_many(batch, start, end, batch_size)
            failed += len(errors)
            bars = list(index_bars)
            for result in downloaded.values():
                stock = [b for b in result.bars if b.timestamp.astimezone(tz).date() <= target.day]
                if not stock or stock[-1].timestamp.astimezone(tz).date() != target.day:
                    stale += 1
                    continue
                found += 1
                bars.extend(stock)
            if len(bars) == len(index_bars):
                continue
            quality = {
                "provider": self.provider.metadata.provider_id,
                "timeframe": "1d",
                "requested_symbols": len(batch),
                "found_symbols": len(downloaded),
                "actual_start": min(b.timestamp for b in bars),
                "actual_end": max(b.timestamp for b in bars),
                "failures": errors,
            }
            self.repository.import_dataset(bars, quality, quality)
            scan = research_scan(bars, settings.min_warmup_bars)
            rows = scan.get("candidates")
            counts = scan.get("rejections")
            if isinstance(rows, list):
                candidates.extend(row for row in rows if isinstance(row, dict))
            if isinstance(counts, dict):
                rejected.update(
                    {str(key): value for key, value in counts.items() if isinstance(value, int)}
                )
        if not found:
            raise ValueError("DAILY_PROVIDER_EMPTY_OR_STALE")

        def rank(row: dict[str, object]) -> tuple[int, str]:
            score = row.get("score")
            return (-(score if isinstance(score, int) else 0), str(row.get("symbol")))

        candidates.sort(key=rank)
        report: dict[str, object] = {
            "warning": "RESEARCH DATA - NOT REALTIME - NOT INVESTMENT ADVICE",
            "flags": ["RESEARCH_ONLY", "UNVERIFIED_SOURCE", "SURVIVORSHIP_BIAS_POSSIBLE"],
            "generated_at": datetime.now(UTC),
            "data_timestamp": target.closes_at,
            "session_date": target.day.isoformat(),
            "candidates": candidates[:10],
            "rejections": dict(rejected),
            "requested_symbols": len(symbols),
            "fresh_symbols": found,
            "stale_symbols": stale,
            "failed_symbols": failed,
            "coverage_percent": round(found / len(symbols) * 100, 2),
        }
        self.repository.save_report("scan", "daily-live", report)
        return report, target.closes_at
