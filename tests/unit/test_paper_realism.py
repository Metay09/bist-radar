from datetime import UTC, datetime
from decimal import Decimal

from app.backtest.replay_models import ExecutionOrder, ExecutionState
from app.paper.execution import ExecutionConfig, PaperExecutionEngine

D = Decimal


def _order() -> ExecutionOrder:
    order = ExecutionOrder(
        "real-signal",
        "paper-eligibility-v1:real-signal",
        "paper-default",
        "radar-intraday-v1",
        "ASELS",
        datetime(2026, 8, 24, 10, tzinfo=UTC),
        D("100"),
        D("97"),
        D("105"),
        D("110"),
        85,
        100,
    )
    order.transition(ExecutionState.PENDING_ENTRY)
    return order


def test_locked_upper_limit_and_suspension_are_no_fill() -> None:
    engine = PaperExecutionEngine(ExecutionConfig())
    order = _order()
    assert (
        engine.enter(
            order,
            datetime(2026, 8, 24, 10, 15, tzinfo=UTC),
            D("110"),
            D("100000"),
            [],
            volume=D("100"),
            previous_close=D("100"),
            high=D("110"),
            low=D("110"),
            close=D("110"),
        )
        is None
    )
    assert order.rejection_reason == "NO_FILL_LOCKED_UPPER_LIMIT"

    suspended = _order()
    assert (
        engine.enter(
            suspended,
            datetime(2026, 8, 24, 10, 15, tzinfo=UTC),
            D("100"),
            D("100000"),
            [],
            volume=D("0"),
        )
        is None
    )
    assert suspended.rejection_reason == "NO_FILL_SUSPENDED_OR_NO_SESSION_VOLUME"


def test_participation_cap_produces_deterministic_partial_fill_provenance() -> None:
    engine = PaperExecutionEngine(
        ExecutionConfig(slippage_bps=D("0"), max_participation_rate=D("0.10"))
    )
    order = _order()
    trade = engine.enter(
        order,
        datetime(2026, 8, 24, 10, 15, tzinfo=UTC),
        D("100"),
        D("100000"),
        [],
        volume=D("100"),
        previous_close=D("100"),
        high=D("101"),
        low=D("99"),
        close=D("100"),
    )
    assert trade is not None
    assert trade.quantity == D("10")
    assert trade.liquidity_constrained is True
    assert trade.rejected_quantity > 0
    assert order.execution_provenance["fill_reason"] == "NEXT_BAR_OPEN_PARTIAL"


def test_actual_fill_above_target_is_rejected() -> None:
    engine = PaperExecutionEngine(ExecutionConfig(max_entry_gap_percent=D("10")))
    order = _order()
    assert (
        engine.enter(order, datetime(2026, 8, 24, 10, 15, tzinfo=UTC), D("105"), D("100000"), [])
        is None
    )
    assert order.rejection_reason == "REJECTED_INVALID_FILL_LEVELS"
