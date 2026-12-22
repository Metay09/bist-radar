from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_DOWN, Decimal
from enum import StrEnum
from uuid import uuid4

from app.backtest.replay_models import ExecutedTrade, ExecutionOrder, ExecutionState
from app.market.bist import TickDirection, round_to_tick
from app.risk.engine import MIN_STOP_DISTANCE_PERCENT, position_size

D = Decimal


class IntrabarPolicy(StrEnum):
    STOP_FIRST = "STOP_FIRST"


@dataclass(frozen=True)
class ExecutionConfig:
    max_entry_gap_percent: Decimal = D("3")
    max_open_positions: int = 5
    max_total_open_risk_percent: Decimal = D("3")
    max_position_percent: Decimal = D("20")
    risk_percent: Decimal = D("0.75")
    commission_bps: Decimal = D("10")
    slippage_bps: Decimal = D("5")
    ambiguity_policy: IntrabarPolicy = IntrabarPolicy.STOP_FIRST
    reject_corporate_actions: bool = True
    max_participation_rate: Decimal = D("0.10")
    price_limit_percent: Decimal = D("10")
    # Opt-in guard for forward paper execution; historical replays retain their
    # explicitly configured execution policy.
    min_net_risk_reward: Decimal | None = None


def net_trade_levels(
    fill: Decimal, stop: Decimal, target: Decimal, config: ExecutionConfig
) -> tuple[Decimal, Decimal]:
    """Estimated loss/reward per share, including exit slippage, ticks and fees.

    Stop gaps/limit locks can still cause larger losses. Entry slippage is already
    included in fill. Never treat estimated stop execution as a guarantee.
    """
    if not D("0") < stop < fill < target:
        raise ValueError("invalid executable levels")
    fee = config.commission_bps / D("10000")
    slip = config.slippage_bps / D("10000")
    stop_fill = round_to_tick(stop * (1 - slip), TickDirection.FLOOR)
    target_fill = round_to_tick(target * (1 - slip), TickDirection.FLOOR)
    loss = fill - stop_fill + (fill + stop_fill) * fee
    reward = target_fill - fill - (fill + target_fill) * fee
    return loss, reward


def _locked_limit_state(
    previous_close: Decimal | None,
    open_price: Decimal,
    high: Decimal | None,
    low: Decimal | None,
    close: Decimal | None,
    limit_percent: Decimal,
) -> str:
    if previous_close is None or any(value is None for value in (high, low, close)):
        return "UNKNOWN"
    upper = round_to_tick(previous_close * (1 + limit_percent / 100), TickDirection.FLOOR)
    lower = round_to_tick(previous_close * (1 - limit_percent / 100), TickDirection.CEIL)
    prices = (open_price, high, low, close)
    if all(value == upper for value in prices if value is not None):
        return "LOCKED_UPPER"
    if all(value == lower for value in prices if value is not None):
        return "LOCKED_LOWER"
    return "NONE"


class PaperExecutionEngine:
    def __init__(self, config: ExecutionConfig) -> None:
        self.config = config

    def enter(
        self,
        order: ExecutionOrder,
        timestamp: datetime,
        open_price: Decimal,
        equity: Decimal,
        open_trades: list[ExecutedTrade],
        *,
        volume: Decimal | None = None,
        previous_close: Decimal | None = None,
        high: Decimal | None = None,
        low: Decimal | None = None,
        close: Decimal | None = None,
        suspended: bool = False,
    ) -> ExecutedTrade | None:
        state = _locked_limit_state(
            previous_close,
            open_price,
            high,
            low,
            close,
            self.config.price_limit_percent,
        )
        order.execution_provenance = {
            "requested_at": order.signal_time,
            "eligible_bar": timestamp,
            "requested_price": order.expected_entry,
            "price_limit_state": state,
            "max_participation_rate": self.config.max_participation_rate,
        }
        if suspended or volume is not None and volume <= 0:
            order.transition(ExecutionState.REJECTED)
            order.rejection_reason = "NO_FILL_SUSPENDED_OR_NO_SESSION_VOLUME"
            order.execution_provenance["no_fill_reason"] = order.rejection_reason
            return None
        if state == "LOCKED_UPPER":
            order.transition(ExecutionState.REJECTED)
            order.rejection_reason = "NO_FILL_LOCKED_UPPER_LIMIT"
            order.execution_provenance["no_fill_reason"] = order.rejection_reason
            return None
        gap = abs(open_price / order.expected_entry - 1) * 100
        if gap > self.config.max_entry_gap_percent:
            order.transition(ExecutionState.REJECTED)
            order.rejection_reason = "REJECTED_ENTRY_GAP"
            return None
        fill = round_to_tick(
            open_price * (1 + self.config.slippage_bps / D("10000")), TickDirection.CEIL
        )
        if not order.stop < fill < order.target_1 < order.target_2:
            order.transition(ExecutionState.REJECTED)
            order.rejection_reason = "REJECTED_INVALID_FILL_LEVELS"
            order.execution_provenance["no_fill_reason"] = order.rejection_reason
            return None
        if len(open_trades) >= self.config.max_open_positions or equity <= 0:
            order.transition(ExecutionState.REJECTED)
            order.rejection_reason = "REJECTED_PORTFOLIO_RISK"
            return None
        current_risk = sum(t.initial_risk for t in open_trades)
        budget = equity * self.config.max_total_open_risk_percent / 100
        unit_risk = fill - order.stop
        if unit_risk / fill * 100 < MIN_STOP_DISTANCE_PERCENT:
            order.transition(ExecutionState.REJECTED)
            order.rejection_reason = "REJECTED_STOP_DISTANCE"
            return None
        if self.config.min_net_risk_reward is not None:
            try:
                unit_risk, reward = net_trade_levels(fill, order.stop, order.target_2, self.config)
                _, first_reward = net_trade_levels(fill, order.stop, order.target_1, self.config)
            except ValueError:
                order.transition(ExecutionState.REJECTED)
                order.rejection_reason = "REJECTED_INVALID_FILL_LEVELS"
                return None
            net_rr = reward / unit_risk
            order.execution_provenance.update(
                {
                    "net_rr_h2": net_rr,
                    "net_reward_h1_per_share": first_reward,
                    "estimated_loss_per_share": unit_risk,
                    "min_net_rr_h2": self.config.min_net_risk_reward,
                }
            )
            if net_rr < self.config.min_net_risk_reward or first_reward <= 0:
                order.transition(ExecutionState.REJECTED)
                order.rejection_reason = "REJECTED_NET_RISK_REWARD"
                return None
            requested_quantity = min(
                (equity * self.config.risk_percent / 100 / unit_risk).to_integral_value(
                    rounding=ROUND_DOWN
                ),
                (equity * self.config.max_position_percent / 100 / fill).to_integral_value(
                    rounding=ROUND_DOWN
                ),
            )
        else:
            try:
                requested_quantity = position_size(
                    equity,
                    open_price,
                    order.stop,
                    self.config.risk_percent,
                    self.config.max_position_percent,
                )
            except ValueError:
                order.transition(ExecutionState.REJECTED)
                order.rejection_reason = "REJECTED_STOP_DISTANCE"
                return None
        quantity = requested_quantity
        if volume is not None:
            quantity = min(
                quantity,
                (volume * self.config.max_participation_rate).to_integral_value(
                    rounding=ROUND_DOWN
                ),
            )
        planned_risk = quantity * (
            unit_risk if self.config.min_net_risk_reward is not None else open_price - order.stop
        )
        if quantity <= 0 or current_risk + planned_risk > budget:
            order.transition(ExecutionState.REJECTED)
            order.rejection_reason = "REJECTED_PORTFOLIO_RISK"
            return None
        order.transition(ExecutionState.OPEN)
        rejected_quantity = requested_quantity - quantity
        order.execution_provenance.update(
            {
                "fill_price": fill,
                "fill_qty": quantity,
                "rejected_qty": rejected_quantity,
                "fill_reason": "NEXT_BAR_OPEN_PARTIAL"
                if rejected_quantity > 0
                else "NEXT_BAR_OPEN",
                "slippage": (fill - open_price) * quantity,
            }
        )
        return ExecutedTrade(
            order.signal_id,
            str(uuid4()),
            order.idempotency_key,
            order.portfolio_id,
            order.strategy_id,
            order.symbol,
            order.signal_time,
            timestamp,
            fill,
            order.stop,
            order.target_1,
            order.target_2,
            quantity,
            equity,
            "NEXT_BAR_OPEN",
            initial_risk=quantity * unit_risk,
            slippage=(fill - open_price) * quantity,
            requested_quantity=requested_quantity,
            rejected_quantity=rejected_quantity,
            fill_reason=str(order.execution_provenance["fill_reason"]),
            liquidity_constrained=rejected_quantity > 0,
            price_limit_state=state,
        )

    def evaluate_exit(
        self,
        trade: ExecutedTrade,
        timestamp: datetime,
        open_price: Decimal,
        high: Decimal,
        low: Decimal,
        equity: Decimal,
        *,
        volume: Decimal | None = None,
        previous_close: Decimal | None = None,
        close: Decimal | None = None,
        suspended: bool = False,
    ) -> Decimal:
        if trade.state != ExecutionState.OPEN:
            return equity
        state = _locked_limit_state(
            previous_close,
            open_price,
            high,
            low,
            close,
            self.config.price_limit_percent,
        )
        if suspended or volume is not None and volume <= 0 or state == "LOCKED_LOWER":
            return equity
        reason: str | None = None
        raw_fill: Decimal | None = None
        if open_price <= trade.stop:
            reason, raw_fill = "STOP_GAP", open_price
        elif open_price >= trade.target_2:
            reason, raw_fill = "TARGET_2_GAP", open_price
        elif low <= trade.stop and high >= trade.target_1:
            reason, raw_fill = "STOP_FIRST_AMBIGUITY", trade.stop
        elif low <= trade.stop:
            reason, raw_fill = "STOP", trade.stop
        elif high >= trade.target_2:
            reason, raw_fill = "TARGET_2", trade.target_2
        elif high >= trade.target_1:
            reason, raw_fill = "TARGET_1", trade.target_1
        if raw_fill is None:
            return equity
        fill = round_to_tick(
            raw_fill * (1 - self.config.slippage_bps / D("10000")), TickDirection.FLOOR
        )
        trade.exit_time, trade.exit_price, trade.exit_reason = timestamp, fill, reason
        trade.gross_pnl = (fill - trade.entry_price) * trade.quantity
        trade.commission = (
            (trade.entry_price + fill) * trade.quantity * self.config.commission_bps / D("10000")
        )
        trade.slippage += (raw_fill - fill) * trade.quantity
        trade.net_pnl = trade.gross_pnl - trade.commission
        trade.equity_after = equity + trade.net_pnl
        trade.state = ExecutionState.CLOSED
        return trade.equity_after
