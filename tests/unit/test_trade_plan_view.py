from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from app.risk.trade_plan_view import (
    BREAKOUT_DISTANCE_UNIT,
    TRADE_PLAN_POLICY_VERSION,
    build_research_trade_plan,
    prior_high_from_breakout_distance_percentage_points,
)


def plan(distance: float, *, age_minutes: int = 0, lows: list[object] | None = None):  # type: ignore[no-untyped-def]
    now = datetime(2026, 8, 13, 12, tzinfo=UTC)
    return build_research_trade_plan(
        {
            "symbol": "ASELS",
            "timestamp": now - timedelta(minutes=age_minutes),
            "price": 100,
            "atr": 1,
            "breakout_distance": distance,
            "rvol": 2.5,
            "vwap_distance": 1,
            "ema9_distance": 1,
            "ema20_distance": 1,
        },
        lows or [98],
        account_equity=Decimal("100000"),
        risk_percent=Decimal("0.75"),
        max_position_percent=Decimal("20"),
        now=now,
    )


@pytest.mark.parametrize(
    ("distance", "expected"),
    [
        (1, "KACMIS_KOVALAMA"),
        (0.1, "BREAKOUT_ONAYI"),
        (-0.2, "GIRIS_BOLGESINDE"),
        (-1, "GIRIS_BEKLENIYOR"),
        (20, "GECERSIZ"),
    ],
)
def test_trade_plan_status_classification(distance: float, expected: str) -> None:
    lows = [119] if distance == 20 else None
    assert plan(distance, lows=lows)["status"] == expected


def test_trade_plan_risk_reward_position_math_and_stale_warning() -> None:
    result = plan(0.1, age_minutes=180)
    # Executable target is floored to its tick, so theoretical 2.5R cannot be overstated.
    assert result["risk_reward"] == 2.47
    assert result["status"] == "GECERSIZ"
    assert result["stale"] is True
    assert result["position_sizing"]["allowed_risk_amount"] == 750  # type: ignore[index]
    assert result["position_sizing"]["estimated_quantity"] > 0  # type: ignore[index,operator]
    assert any("Veri eski" in item for item in result["explanation"])  # type: ignore[union-attr]
    target = result["targets"][0]  # type: ignore[index]
    assert target["return_percent"] > 0


def test_breakout_distance_is_inverted_to_recover_prior_high() -> None:
    result = plan(-4.7368421053)
    assert result["breakout_trigger"] == 105
    assert result["plan_policy_version"] == "trade-plan-v2-breakout-inverse"
    assert result["breakout_distance_unit"] == "PERCENTAGE_POINTS"


def test_breakout_distance_cannot_confuse_ratio_with_percentage_points() -> None:
    assert TRADE_PLAN_POLICY_VERSION == "trade-plan-v2-breakout-inverse"
    assert BREAKOUT_DISTANCE_UNIT == "PERCENTAGE_POINTS"
    assert prior_high_from_breakout_distance_percentage_points(
        Decimal("98"), Decimal("-2")
    ) == Decimal("100")
    assert prior_high_from_breakout_distance_percentage_points(
        Decimal("98"), Decimal("-0.02")
    ) != Decimal("100")


def test_trade_plan_missing_context_fails_closed() -> None:
    result = build_research_trade_plan(
        {"symbol": "NONE"},
        [],
        account_equity=Decimal("100000"),
        risk_percent=Decimal("0.75"),
        max_position_percent=Decimal("20"),
    )
    assert result["status"] == "GECERSIZ"
    assert "reference_price" not in result
