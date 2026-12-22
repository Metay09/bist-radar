from datetime import UTC, datetime, timedelta

from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

from app.database.base import Base, MarketBarRow, PaperExecutionEventRow, PaperTradeRow
from app.paper.bridge import PAPER_SOURCE, RadarPaperBridge, execution_id


def test_real_v2_signal_registers_then_fills_only_on_next_bar() -> None:
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    signal_time = datetime(2026, 8, 24, 10, tzinfo=UTC)
    candidate = {
        "signal_id": "ASELS:15m:real",
        "symbol": "ASELS",
        "timestamp": signal_time,
        "radar_score": 85,
        "data_quality": 100,
        "disposition": "SIGNAL_CREATED",
        "trade_plan_snapshot": {
            "plan_policy_version": "trade-plan-v2-breakout-inverse",
            "status": "BREAKOUT_ONAYI",
            "entry_zone_high": 100,
            "stop_price": 97,
            "targets": [{"price": 105}, {"price": 110}],
        },
    }
    bridge = RadarPaperBridge(sessions)
    assert len(execution_id(candidate["signal_id"])) <= 80  # type: ignore[arg-type]
    first = bridge.process({"candidates": [candidate]}, signal_time + timedelta(minutes=1))
    assert first == {"registered": 1, "executed": 0, "no_fill": 0, "ineligible": 0}
    with sessions.begin() as session:
        session.add_all(
            [
                MarketBarRow(
                    symbol="ASELS",
                    timestamp=signal_time,
                    open=99,
                    high=101,
                    low=98,
                    close=100,
                    volume=10000,
                    timeframe="15m",
                    provider_id="yfinance-research",
                ),
                MarketBarRow(
                    symbol="ASELS",
                    timestamp=signal_time + timedelta(minutes=15),
                    open=100,
                    high=101,
                    low=99,
                    close=100,
                    volume=10000,
                    timeframe="15m",
                    provider_id="yfinance-research",
                ),
            ]
        )
    second = bridge.process({"candidates": []}, signal_time + timedelta(minutes=30))
    assert second["executed"] == 1
    with sessions() as session:
        event = session.scalar(select(PaperExecutionEventRow))
        assert event is not None and event.status == "FILLED" and event.source == PAPER_SOURCE
        assert event.provenance["acceptance_fixture"] is False
        assert session.scalar(select(func.count()).select_from(PaperTradeRow)) == 1


def test_bridge_rejects_non_actionable_and_fixture_like_candidate() -> None:
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    bridge = RadarPaperBridge(sessions)
    result = bridge.process(
        {
            "candidates": [
                {
                    "signal_id": "fixture",
                    "symbol": "FIXTURE",
                    "disposition": "REJECTED_COOLDOWN",
                }
            ]
        }
    )
    assert result["registered"] == 0 and result["ineligible"] == 1


def test_bridge_never_backfills_a_bar_from_before_order_request_time() -> None:
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    signal_time = datetime(2026, 8, 24, 10, tzinfo=UTC)
    bridge = RadarPaperBridge(sessions)
    candidate = {
        "signal_id": "ASELS:late-registration",
        "symbol": "ASELS",
        "timestamp": signal_time,
        "radar_score": 85,
        "data_quality": 100,
        "disposition": "SIGNAL_CREATED",
        "trade_plan_snapshot": {
            "plan_policy_version": "trade-plan-v2-breakout-inverse",
            "status": "BREAKOUT_ONAYI",
            "entry_zone_high": 100,
            "stop_price": 97,
            "targets": [{"price": 105}, {"price": 110}],
        },
    }
    requested_at = signal_time + timedelta(minutes=20)
    assert bridge.process({"candidates": [candidate]}, requested_at)["registered"] == 1
    with sessions.begin() as session:
        session.add(
            MarketBarRow(
                symbol="ASELS",
                timestamp=signal_time + timedelta(minutes=15),
                open=100,
                high=101,
                low=99,
                close=100,
                volume=10000,
                timeframe="15m",
                provider_id="yfinance-research",
            )
        )
    result = bridge.process({"candidates": []}, signal_time + timedelta(minutes=30))
    assert result["executed"] == 0
    with sessions() as session:
        event = session.scalar(select(PaperExecutionEventRow))
        assert event is not None and event.status == "PENDING_NEXT_BAR"
