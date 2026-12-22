from datetime import UTC, datetime, timedelta

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database.base import (
    Base,
    DataFreshnessObservationRow,
    MarketBarRow,
    MlFeatureSnapshotRow,
)
from app.research.early_detection import EarlyDetectionService


def test_early_detection_uses_availability_provenance_and_unknown_coverage() -> None:
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    now = datetime(2026, 8, 24, 12, tzinfo=UTC)
    stamps = [now - timedelta(minutes=45), now - timedelta(minutes=30)]
    with sessions.begin() as session:
        for symbol in ("EARLY", "UNKNOWN"):
            for index, stamp in enumerate(stamps):
                session.add(
                    MarketBarRow(
                        symbol=symbol,
                        timestamp=stamp,
                        open=100,
                        high=100 if index == 0 else 102,
                        low=99,
                        close=100 if index == 0 else 101,
                        volume=1000,
                        timeframe="15m",
                        provider_id="yfinance-research",
                    )
                )
        for stamp in stamps:
            session.add(
                DataFreshnessObservationRow(
                    provider_id="yfinance-research",
                    symbol="EARLY",
                    timeframe="15m",
                    bar_close_time=stamp,
                    provider_available_time=stamp - timedelta(minutes=1),
                    persist_time=stamp,
                    metadata_json={},
                )
            )
        session.add(
            MlFeatureSnapshotRow(
                signal_id="early-signal",
                symbol="EARLY",
                timeframe="15m",
                signal_time=stamps[0],
                lifecycle="OUTCOME_PENDING",
                feature_schema_version="v1",
                features={},
            )
        )
    service = EarlyDetectionService(sessions)
    assert service.refresh(now) == 2
    report = service.report()
    assert report["radar_early"] == 1
    assert report["unknown_events"] == 1
    assert report["radar_early_recall"] == 1
    assert report["unknown_coverage"] == 0.5
    assert service.refresh(now) == 2  # idempotent upsert
