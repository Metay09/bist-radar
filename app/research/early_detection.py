from collections import defaultdict
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any

from sqlalchemy import func, select

from app.database.base import (
    DataFreshnessObservationRow,
    EarlyDetectionEventRow,
    MarketBarRow,
    MlFeatureSnapshotRow,
    SessionLocal,
)


class EarlyClassification(StrEnum):
    PROVIDER_IMPOSSIBLE = "PROVIDER_IMPOSSIBLE"
    RADAR_MISSED = "RADAR_MISSED"
    RADAR_EARLY = "RADAR_EARLY"
    RADAR_LATE = "RADAR_LATE"
    UNKNOWN = "UNKNOWN"


class EarlyDetectionService:
    """Availability-time-aware +1% event ledger; incomplete provenance stays UNKNOWN."""

    def __init__(self, session_factory: Any = SessionLocal) -> None:
        self.session_factory = session_factory

    def refresh(self, now: datetime | None = None, lookback_days: int = 2) -> int:
        current = now or datetime.now(UTC)
        since = current - timedelta(days=lookback_days)
        with self.session_factory() as session:
            bars = session.scalars(
                select(MarketBarRow)
                .where(
                    MarketBarRow.provider_id == "yfinance-research",
                    MarketBarRow.timeframe == "15m",
                    MarketBarRow.timestamp >= since,
                )
                .order_by(MarketBarRow.symbol, MarketBarRow.timestamp)
            ).all()
            freshness = session.scalars(
                select(DataFreshnessObservationRow).where(
                    DataFreshnessObservationRow.provider_id == "yfinance-research",
                    DataFreshnessObservationRow.timeframe == "15m",
                    DataFreshnessObservationRow.bar_close_time >= since,
                )
            ).all()
            signals = session.scalars(
                select(MlFeatureSnapshotRow).where(MlFeatureSnapshotRow.signal_time >= since)
            ).all()
        available = {(row.symbol, row.bar_close_time): row for row in freshness}
        signals_by_day: dict[tuple[str, object], list[MlFeatureSnapshotRow]] = defaultdict(list)
        for signal in signals:
            signals_by_day[(signal.symbol, signal.signal_time.date())].append(signal)
        grouped: dict[tuple[str, object], list[MarketBarRow]] = defaultdict(list)
        for bar in bars:
            grouped[(bar.symbol, bar.timestamp.date())].append(bar)
        events: list[EarlyDetectionEventRow] = []
        for (symbol, day), rows in grouped.items():
            if len(rows) < 2 or rows[0].open <= 0:
                continue
            event = next((row for row in rows if (row.high / rows[0].open - 1) * 100 >= 1), None)
            if event is None:
                continue
            event_freshness = available.get((symbol, event.timestamp))
            prior = [row for row in rows if row.timestamp < event.timestamp]
            prior_freshness = available.get((symbol, prior[-1].timestamp)) if prior else None
            first_signal = min(
                signals_by_day.get((symbol, day), []),
                key=lambda row: row.signal_time,
                default=None,
            )
            classification = EarlyClassification.UNKNOWN
            if event_freshness is not None and prior_freshness is not None:
                if prior_freshness.provider_available_time > event.timestamp:
                    classification = EarlyClassification.PROVIDER_IMPOSSIBLE
                elif first_signal is None:
                    classification = EarlyClassification.RADAR_MISSED
                elif first_signal.signal_time < event.timestamp:
                    signal_freshness = available.get((symbol, first_signal.signal_time))
                    classification = (
                        EarlyClassification.RADAR_EARLY
                        if signal_freshness is not None
                        and signal_freshness.provider_available_time <= event.timestamp
                        else EarlyClassification.UNKNOWN
                    )
                else:
                    classification = EarlyClassification.RADAR_LATE
            event_id = f"{symbol}:1pct:{event.timestamp.isoformat()}"
            events.append(
                EarlyDetectionEventRow(
                    event_id=event_id,
                    symbol=symbol,
                    threshold_percent=1.0,
                    market_event_timestamp=event.timestamp,
                    bar_close=event.timestamp,
                    provider_available_at=(
                        event_freshness.provider_available_time if event_freshness else None
                    ),
                    persisted_at=event_freshness.persist_time if event_freshness else None,
                    first_radar_signal_at=first_signal.signal_time if first_signal else None,
                    classification=classification.value,
                    provenance={
                        "policy_version": "provider-aware-early-v1",
                        "threshold_basis": "session_first_open_to_bar_high",
                        "timestamp_semantics": "provider_bar_timestamp",
                        "coverage_complete": event_freshness is not None
                        and prior_freshness is not None,
                    },
                    updated_at=current,
                )
            )
        with self.session_factory.begin() as session:
            for detection_event in events:
                existing = session.get(EarlyDetectionEventRow, detection_event.event_id)
                if existing is None:
                    session.add(detection_event)
                else:
                    for name in (
                        "provider_available_at",
                        "persisted_at",
                        "first_radar_signal_at",
                        "classification",
                        "provenance",
                        "updated_at",
                    ):
                        setattr(existing, name, getattr(detection_event, name))
        return len(events)

    def report(self) -> dict[str, object]:
        with self.session_factory() as session:
            rows = session.execute(
                select(EarlyDetectionEventRow.classification, func.count()).group_by(
                    EarlyDetectionEventRow.classification
                )
            ).all()
        counts = {kind.value: 0 for kind in EarlyClassification}
        counts.update({classification: count for classification, count in rows})
        known = sum(value for key, value in counts.items() if key != EarlyClassification.UNKNOWN)
        detectable = (
            counts[EarlyClassification.RADAR_EARLY] + counts[EarlyClassification.RADAR_MISSED]
        )
        return {
            "policy_version": "provider-aware-early-v1",
            "theoretical_detectable_events": detectable,
            "provider_impossible_events": counts[EarlyClassification.PROVIDER_IMPOSSIBLE],
            "radar_early": counts[EarlyClassification.RADAR_EARLY],
            "radar_missed": counts[EarlyClassification.RADAR_MISSED],
            "radar_late": counts[EarlyClassification.RADAR_LATE],
            "unknown_events": counts[EarlyClassification.UNKNOWN],
            "radar_early_recall": (
                counts[EarlyClassification.RADAR_EARLY] / detectable if detectable else None
            ),
            "unknown_coverage": counts[EarlyClassification.UNKNOWN] / sum(counts.values())
            if sum(counts.values())
            else None,
            "known_events": known,
        }
