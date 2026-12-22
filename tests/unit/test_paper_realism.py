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


def test_forward_paper_rejects_deteriorated_net_reward_at_actual_fill() -> None:
    engine = PaperExecutionEngine(ExecutionConfig(min_net_risk_reward=D("2")))
    order = _order()
    result = engine.enter(
        order, datetime(2026, 8, 24, 10, 15, tzinfo=UTC), D("102"), D("100000"), []
    )
    assert result is None
    assert order.rejection_reason == "REJECTED_NET_RISK_REWARD"


def test_forward_paper_sizes_with_costs_at_executable_fill() -> None:
    from app.paper.execution import net_trade_levels

    config = ExecutionConfig(min_net_risk_reward=D("2"), max_position_percent=D("100"))
    engine = PaperExecutionEngine(config)
    order = _order()
    trade = engine.enter(
        order, datetime(2026, 8, 24, 10, 15, tzinfo=UTC), D("100"), D("100000"), []
    )
    assert trade is not None
    loss, reward = net_trade_levels(trade.entry_price, order.stop, order.target_2, config)
    assert reward / loss >= D("2")
    assert trade.quantity * loss <= D("750")
    assert (trade.quantity + 1) * loss > D("750")
    assert trade.initial_risk == trade.quantity * loss
