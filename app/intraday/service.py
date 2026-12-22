import logging
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from itertools import groupby
from time import perf_counter
from typing import Any

import pandas as pd
from sqlalchemy import select

from app.core.config import get_settings
from app.data.research_repository import ResearchRepository
from app.database.base import MarketBarRow, SessionLocal
from app.intraday.core import completed_frame, scan_symbol, stage_a_eligible
from app.intraday.outcomes import label_signal, level_audit
from app.intraday.repository import IntradayRepository
from app.risk.trade_plan_view import build_research_trade_plan
from app.universe.service import UniverseRepository


class IntradayResearchService:
    """Processes persisted canonical bars; network acquisition remains provider-isolated."""

    def __init__(
        self,
        session_factory: Any = SessionLocal,
        repository: IntradayRepository | None = None,
        reports: ResearchRepository | None = None,
    ) -> None:
        self.session_factory = session_factory
        self.repository = repository or IntradayRepository(session_factory)
        self.reports = reports or ResearchRepository(session_factory)
        self.universe = UniverseRepository(session_factory)

    def _frames(self, now: datetime | None = None) -> dict[str, pd.DataFrame]:
        settings = get_settings()
        cutoff = (now or datetime.now(UTC)) - timedelta(days=settings.intraday_frame_lookback_days)
        active = set(self.universe.active_symbols(available_only=True))
        query = select(
            MarketBarRow.symbol,
            MarketBarRow.timestamp,
            MarketBarRow.open,
            MarketBarRow.high,
            MarketBarRow.low,
            MarketBarRow.close,
            MarketBarRow.volume,
        ).where(
            MarketBarRow.provider_id == "yfinance-research",
            MarketBarRow.timeframe == "15m",
            MarketBarRow.timestamp >= cutoff,
        )
        if active:
            query = query.where(MarketBarRow.symbol.in_(active))
        query = query.order_by(MarketBarRow.symbol, MarketBarRow.timestamp)
        # Keep only compact numeric frames, not the entire history as detached ORM
        # objects with repeated JSON and identity-map state.
        frames: dict[str, pd.DataFrame] = {}
        with self.session_factory() as session:
            rows = session.execute(query.execution_options(yield_per=2000))
            for symbol, items in groupby(rows, key=lambda row: row.symbol):
                frame = pd.DataFrame.from_records(
                    [
                        (row.timestamp, row.open, row.high, row.low, row.close, row.volume)
                        for row in items
                    ],
                    columns=["timestamp", "open", "high", "low", "close", "volume"],
                )
                index = pd.DatetimeIndex(pd.to_datetime(frame.pop("timestamp"), utc=True))
                frame.index = index
                frames[symbol] = frame
        return frames

    def run(self, now: datetime | None = None) -> dict[str, object]:
        settings = get_settings()
        current = now or datetime.now(UTC)
        started = perf_counter()
        candidates: list[dict[str, object]] = []
        stage_a_rejections: dict[str, int] = {}
        stage_b_symbols = 0
        frames = self._frames(current)
        load_seconds = perf_counter() - started
        fresh_symbols = 0
        scored_symbols = 0
        signals_created = 0
        latest_observation: datetime | None = None
        for symbol, raw in frames.items():
            frame = completed_frame(raw, 15, current)
            if frame.empty:
                stage_a_rejections["NO_COMPLETED_DATA"] = (
                    stage_a_rejections.get("NO_COMPLETED_DATA", 0) + 1
                )
                continue
            latest = pd.Timestamp(frame.index[-1]).to_pydatetime()
            if latest_observation is None or latest > latest_observation:
                latest_observation = latest
            if current.astimezone(UTC) - latest.astimezone(UTC) > timedelta(
                minutes=settings.intraday_stale_minutes
            ):
                stage_a_rejections["STALE"] = stage_a_rejections.get("STALE", 0) + 1
                continue
            fresh_symbols += 1
            eligible, eligibility_reason = stage_a_eligible(frame)
            if not eligible:
                stage_a_rejections[eligibility_reason] = (
                    stage_a_rejections.get(eligibility_reason, 0) + 1
                )
                continue
            stage_b_symbols += 1
            scored_symbols += 1
            received = current
            snapshot = scan_symbol(symbol, frame, received)
            if snapshot.radar_score >= 70:
                plan = build_research_trade_plan(
                    snapshot.payload(),
                    list(frame.low.tail(10)),
                    account_equity=Decimal(str(settings.paper_default_account_equity)),
                    risk_percent=Decimal(str(settings.max_risk_per_trade_percent)),
                    max_position_percent=Decimal(str(settings.max_position_percent)),
                    now=current,
                    stale_minutes=settings.intraday_stale_minutes,
                )
                disposition = self.repository.save_signal(
                    snapshot,
                    settings.intraday_signal_cooldown_minutes,
                    settings.intraday_signal_upgrade_points,
                    plan,
                )
                candidates.append(
                    snapshot.payload()
                    | {
                        "disposition": disposition,
                        "action_state": plan.get("status", "GECERSIZ"),
                        "risk_reward": plan.get("risk_reward"),
                        # The worker owns financial computation. Dashboard reads must only
                        # expose this immutable, completed-bar plan snapshot.
                        "trade_plan_snapshot": plan,
                    }
                )
                if disposition in {"SIGNAL_CREATED", "SIGNAL_UPGRADED"}:
                    signals_created += 1

        action_priority = {
            "BREAKOUT_ONAYI": 0,
            "GIRIS_BOLGESINDE": 1,
            "GIRIS_BEKLENIYOR": 2,
            "KACMIS_KOVALAMA": 3,
            "GECERSIZ": 4,
        }

        def rank(row: dict[str, object]) -> tuple[int, int, str]:
            score = row["radar_score"]
            if not isinstance(score, int):
                raise ValueError("invalid radar score")
            return action_priority.get(str(row.get("action_state")), 5), -score, str(row["symbol"])

        candidates.sort(key=rank)
        universe = self.universe.summary(settings.intraday_stale_minutes)
        report: dict[str, object] = {
            "strategy_id": "radar-intraday-v1",
            "provider": "yfinance-research",
            "research_only": True,
            "generated_at": current,
            "data_timestamp": latest_observation,
            "candidates": candidates,
            # Backward-compatible alias: evaluated now means actually scored.
            "evaluated_symbols": scored_symbols,
            "universe_symbols": universe["total_active_equities"],
            "provider_available_symbols": universe["provider_available"],
            "frames_loaded": len(frames),
            "fresh_symbols": fresh_symbols,
            "scored_symbols": scored_symbols,
            "stage_b_candidates": len(candidates),
            "signals_created": signals_created,
            "provider_unavailable_symbols": universe["provider_unavailable"],
            "stale_symbols": universe["stale"],
            "stage_b_symbols": stage_b_symbols,
            "stage_a_rejections": stage_a_rejections,
            "timing": {
                "db_frame_load_seconds": round(load_seconds, 3),
                "scan_and_persistence_seconds": round(perf_counter() - started - load_seconds, 3),
                "total_seconds": round(perf_counter() - started, 3),
                "lookback_days": settings.intraday_frame_lookback_days,
            },
        }
        self.reports.save_report("intraday_scan", "intraday-live", report)
        return report

    def update_outcomes(self, now: datetime | None = None) -> int:
        current = now or datetime.now(UTC)
        frames = self._frames(current)
        updated = 0
        cutoff = current - timedelta(days=get_settings().intraday_frame_lookback_days)
        for signal in self.repository.signals(since=cutoff, unfinished_only=True):
            symbol = str(signal["symbol"])
            if symbol not in frames:
                continue
            # Never label a historical signal using a truncated, unrelated later window.
            if pd.Timestamp(signal["timestamp"]) not in frames[symbol].index:
                continue
            price = signal["price"]
            if not isinstance(price, (int, float)):
                raise ValueError("invalid signal price")
            plan = signal.get("trade_plan_snapshot")
            stop = (
                float(plan["stop_price"])
                if isinstance(plan, dict) and isinstance(plan.get("stop_price"), (int, float))
                else None
            )
            outcomes = label_signal(
                pd.Timestamp(signal["timestamp"]).to_pydatetime(),
                float(price),
                frames[symbol],
                current,
                stop=stop,
            )
            self.repository.save_outcomes(str(signal["signal_id"]), outcomes)
            if isinstance(plan, dict):
                completed = frames[symbol].loc[
                    frames[symbol].index <= current - timedelta(minutes=15)
                ]
                self.repository.save_audit(
                    str(signal["signal_id"]),
                    level_audit(pd.Timestamp(signal["timestamp"]).to_pydatetime(), completed, plan),
                    current,
                )
            updated += 1
        return updated


def safe_intraday_cycle(completed_bar_at: datetime | None = None) -> dict[str, object] | None:
    log = logging.getLogger(__name__)
    try:
        service = IntradayResearchService()
        report = service.run()
        from app.operations.jobs import mark_job

        stamp = report.get("data_timestamp")
        candidates = report.get("candidates")
        mark_job(
            "intraday_radar_scan",
            True,
            {"candidates": len(candidates) if isinstance(candidates, list) else 0},
            stamp if isinstance(stamp, datetime) else None,
        )
        from app.paper.bridge import RadarPaperBridge

        paper_flow = RadarPaperBridge().process(report)
        updated = service.update_outcomes()
        from app.research.early_detection import EarlyDetectionService

        early_events = EarlyDetectionService().refresh()
        from app.adaptive.service import AdaptiveDecisionService

        try:
            adaptive_updated = AdaptiveDecisionService().update()
        except Exception as adaptive_exc:
            mark_job(
                "adaptive_lifecycle",
                False,
                {
                    "phase": "FAILED",
                    "error_class": type(adaptive_exc).__name__,
                    "error_message": str(adaptive_exc)[:300],
                },
            )
            raise
        from app.research.cycle import AutonomousResearchCycle

        report_stamp = report.get("data_timestamp")
        cycle_stamp = completed_bar_at or (
            report_stamp if isinstance(report_stamp, datetime) else None
        )
        if cycle_stamp is not None:
            AutonomousResearchCycle().run(cycle_stamp, datetime.now(UTC))
        log.info(
            "intraday_scan_finished candidates=%d outcomes_updated=%d "
            "adaptive_updated=%d early_events=%d paper_registered=%d paper_executed=%d",
            len(report["candidates"]),  # type: ignore[arg-type]
            updated,
            adaptive_updated,
            early_events,
            paper_flow["registered"],
            paper_flow["executed"],
        )
        return report
    except Exception as exc:
        # Research provider/data failure must never take down the core worker/API.
        log.exception(
            "intraday_research_unavailable error_class=%s error_message=%s",
            type(exc).__name__,
            str(exc)[:300],
        )
        return None
