from datetime import UTC, datetime, timedelta

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database.base import (
    Base,
    DataFreshnessObservationRow,
    EventRow,
    MarketBarRow,
    ResearchCycleRow,
    UniverseSymbolRow,
    WorkerStateRow,
)
from app.operations import health as health_module


def test_health_exposes_partial_provider_failure_and_real_metrics(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    now = datetime(2026, 8, 24, 12, tzinfo=UTC)
    with sessions.begin() as session:
        session.add_all(
            [
                UniverseSymbolRow(
                    symbol="GOOD",
                    canonical_symbol="GOOD",
                    instrument_type="EQUITY",
                    source="test",
                    first_seen=now,
                    last_seen=now,
                    active=True,
                    provider_symbol="GOOD.IS",
                    provider_status="AVAILABLE",
                    validation_status="VALID",
                    latest_provider_timestamp=now - timedelta(minutes=15),
                ),
                UniverseSymbolRow(
                    symbol="BAD",
                    canonical_symbol="BAD",
                    instrument_type="EQUITY",
                    source="test",
                    first_seen=now,
                    last_seen=now,
                    active=True,
                    provider_symbol="BAD.IS",
                    provider_status="PROVIDER_UNAVAILABLE",
                    validation_status="FAILED",
                ),
                MarketBarRow(
                    symbol="GOOD",
                    timestamp=now - timedelta(minutes=15),
                    open=10,
                    high=10,
                    low=10,
                    close=10,
                    volume=100,
                    timeframe="15m",
                    provider_id="yfinance-research",
                ),
                DataFreshnessObservationRow(
                    provider_id="yfinance-research",
                    symbol="GOOD",
                    timeframe="15m",
                    bar_close_time=now - timedelta(minutes=15),
                    provider_available_time=now - timedelta(minutes=14),
                    persist_time=now - timedelta(minutes=13),
                    metadata_json={},
                ),
                WorkerStateRow(
                    job_name="intraday_data_update",
                    status="HEALTHY",
                    last_started_at=now,
                    last_success_at=now,
                    detail={"requested_symbols": 2},
                ),
                WorkerStateRow(
                    job_name="intraday_radar_scan",
                    status="HEALTHY",
                    last_started_at=now,
                    last_success_at=now,
                    detail={},
                ),
                ResearchCycleRow(
                    cycle_id="cycle",
                    completed_bar_at=now,
                    created_at=now,
                    status="COMPLETED",
                    checkpoints={},
                    metrics={},
                ),
            ]
        )
    monkeypatch.setattr(health_module, "SessionLocal", sessions)
    result = health_module.health_snapshot(now)
    assert result["overall_status"] == "DEGRADED"
    provider = result["subsystems"]["provider"]  # type: ignore[index]
    assert provider["status"] == "DEGRADED"
    assert provider["metrics"]["available_symbols"] == 1
    assert provider["metrics"]["missing_symbols"] == 1
    assert provider["metrics"]["latency_p95_seconds"] == 60


def test_health_database_failure_does_not_claim_healthy(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    def broken():  # type: ignore[no-untyped-def]
        raise RuntimeError("db unavailable")

    monkeypatch.setattr(health_module, "SessionLocal", broken)
    result = health_module.health_snapshot(datetime(2026, 8, 24, tzinfo=UTC))
    assert result["overall_status"] == "UNHEALTHY"
    assert result["subsystems"]["provider"]["status"] == "UNKNOWN"  # type: ignore[index]


def test_health_tolerates_isolated_missing_symbols_and_recovered_scan(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    now = datetime(2026, 8, 25, 8, tzinfo=UTC)
    symbols = [
        UniverseSymbolRow(
            symbol=f"SYM{index}",
            canonical_symbol=f"SYM{index}",
            instrument_type="EQUITY",
            source="test",
            first_seen=now,
            last_seen=now,
            active=True,
            provider_symbol=f"SYM{index}.IS",
            provider_status="PROVIDER_UNAVAILABLE" if index == 0 else "AVAILABLE",
            validation_status="FAILED" if index == 0 else "VALID",
            latest_provider_timestamp=None if index == 0 else now - timedelta(minutes=15),
        )
        for index in range(101)
    ]
    with sessions.begin() as session:
        session.add_all(symbols)
        session.add_all(
            [
                MarketBarRow(
                    symbol="SYM1",
                    timestamp=now - timedelta(minutes=15),
                    open=10,
                    high=10,
                    low=10,
                    close=10,
                    volume=100,
                    timeframe="15m",
                    provider_id="yfinance-research",
                ),
                WorkerStateRow(
                    job_name="intraday_data_update",
                    status="HEALTHY",
                    last_started_at=now,
                    last_success_at=now,
                    detail={"requested_symbols": 101},
                ),
                WorkerStateRow(
                    job_name="intraday_radar_scan",
                    status="HEALTHY",
                    last_started_at=now,
                    last_success_at=now,
                    detail={},
                ),
                WorkerStateRow(
                    job_name="autonomous_market_scan",
                    status="HEALTHY",
                    last_started_at=now,
                    last_success_at=now,
                    last_failure_at=now - timedelta(minutes=20),
                    detail={},
                ),
                EventRow(
                    event="job_status",
                    created_at=now - timedelta(minutes=20),
                    detail={"job_name": "autonomous_market_scan", "success": False},
                ),
                EventRow(
                    event="job_status",
                    created_at=now,
                    detail={"job_name": "autonomous_market_scan", "success": True},
                ),
            ]
        )
    monkeypatch.setattr(health_module, "SessionLocal", sessions)

    result = health_module.health_snapshot(now)

    assert result["subsystems"]["provider"]["status"] == "HEALTHY"  # type: ignore[index]
    assert result["subsystems"]["scan_scheduler"]["status"] == "HEALTHY"  # type: ignore[index]
