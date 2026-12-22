from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select, text

from app.core.config import get_settings
from app.database.base import MarketBarRow, MlPredictionRow, SessionLocal

POLICY_VERSION = "storage-retention-v1-nondestructive"


def _daily_growth(session: Any, model: Any, timestamp: Any, days: int = 30) -> float:
    since = datetime.now(UTC) - timedelta(days=days)
    count = session.scalar(select(func.count()).select_from(model).where(timestamp >= since)) or 0
    return float(count) / days


def storage_projection() -> dict[str, object]:
    settings = get_settings()
    with SessionLocal() as session:
        bars_per_day = _daily_growth(session, MarketBarRow, MarketBarRow.timestamp)
        predictions_per_day = _daily_growth(session, MlPredictionRow, MlPredictionRow.created_at)
        bar_count = session.scalar(select(func.count()).select_from(MarketBarRow)) or 0
        prediction_count = session.scalar(select(func.count()).select_from(MlPredictionRow)) or 0
        sizes: dict[str, int | None] = {
            "database": None,
            "market_bars": None,
            "ml_predictions": None,
        }
        if session.bind is not None and session.bind.dialect.name == "postgresql":
            sizes = {
                "database": session.scalar(text("SELECT pg_database_size(current_database())")),
                "market_bars": session.scalar(text("SELECT pg_total_relation_size('market_bars')")),
                "ml_predictions": session.scalar(
                    text("SELECT pg_total_relation_size('ml_predictions')")
                ),
            }
    bytes_per_bar = (sizes["market_bars"] or 0) / bar_count if bar_count else None
    bytes_per_prediction = (
        (sizes["ml_predictions"] or 0) / prediction_count if prediction_count else None
    )
    projections = {
        str(horizon): {
            "market_bars": round(bars_per_day * horizon),
            "ml_predictions": round(predictions_per_day * horizon),
            "estimated_additional_bytes": round(
                bars_per_day * horizon * (bytes_per_bar or 0)
                + predictions_per_day * horizon * (bytes_per_prediction or 0)
            ),
        }
        for horizon in (30, 90, 365)
    }
    return {
        "policy_version": POLICY_VERSION,
        "destructive_purge_enabled": settings.storage_destructive_purge_enabled,
        "retention": {
            "online_predictions_days": settings.storage_online_prediction_retention_days,
            "backfill_predictions_days": settings.storage_backfill_prediction_retention_days,
            "online_immutable": True,
        },
        "current_bytes": sizes,
        "daily_growth_rows": {
            "market_bars": round(bars_per_day, 2),
            "ml_predictions": round(predictions_per_day, 2),
        },
        "projected_growth": projections,
        "generated_at": datetime.now(UTC),
    }


def purge_storage() -> None:
    """A deliberate fail-closed guard; Stage 3-4 never deletes production history."""
    if not get_settings().storage_destructive_purge_enabled:
        raise RuntimeError("DESTRUCTIVE_STORAGE_PURGE_DISABLED")
    raise RuntimeError("NO_DESTRUCTIVE_PURGE_IMPLEMENTED")
