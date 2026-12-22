from datetime import UTC, datetime

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database.base import Base, MarketBarRow, MlPredictionRow
from app.operations import storage as storage_module
from app.operations.storage import purge_storage


def test_storage_purge_is_destructive_off_by_default() -> None:
    with pytest.raises(RuntimeError, match="DESTRUCTIVE_STORAGE_PURGE_DISABLED"):
        purge_storage()


def test_storage_projection_is_nondestructive_and_has_all_horizons(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    now = datetime.now(UTC)
    with sessions.begin() as session:
        session.add(
            MarketBarRow(
                symbol="ASELS",
                timestamp=now,
                open=1,
                high=1,
                low=1,
                close=1,
                volume=1,
                timeframe="15m",
                provider_id="yfinance-research",
            )
        )
        session.add(
            MlPredictionRow(
                signal_id="signal",
                model_id="model",
                created_at=now,
                as_of=now,
                prediction_kind="ONLINE",
                predictions={},
            )
        )
    monkeypatch.setattr(storage_module, "SessionLocal", sessions)
    report = storage_module.storage_projection()
    assert report["destructive_purge_enabled"] is False
    assert set(report["projected_growth"]) == {"30", "90", "365"}  # type: ignore[arg-type]
    assert report["retention"]["online_immutable"] is True  # type: ignore[index]
