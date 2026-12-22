import logging
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from hashlib import sha256
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.backtest.replay_models import ExecutedTrade, ExecutionOrder, ExecutionState
from app.backtest.repository import jsonable
from app.core.config import get_settings
from app.database.base import (
    MarketBarRow,
    PaperExecutionEventRow,
    PaperTradeRow,
    SessionLocal,
)
from app.market.calendar import bist_calendar
from app.paper.execution import ExecutionConfig, PaperExecutionEngine, net_trade_levels
from app.risk.trade_plan_view import TRADE_PLAN_POLICY_VERSION

log = logging.getLogger(__name__)
PAPER_ELIGIBILITY_POLICY_VERSION = "paper-eligibility-v1-existing-replay-guards"
PAPER_SOURCE = "RESEARCH_PAPER"


def execution_id(signal_id: str) -> str:
    digest = sha256(f"{PAPER_ELIGIBILITY_POLICY_VERSION}:{signal_id}".encode()).hexdigest()
    return f"paper-v1:{digest}"


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


class RadarPaperBridge:
    """Paper-only, restart-safe bridge; it never sends an external order."""

    def __init__(self, session_factory: Any = SessionLocal) -> None:
        self.session_factory = session_factory
        settings = get_settings()
        self.settings = settings
        self.execution = PaperExecutionEngine(
            ExecutionConfig(
                max_entry_gap_percent=Decimal(str(settings.max_entry_gap_percent)),
                min_net_risk_reward=Decimal(str(settings.min_risk_reward)),
                max_open_positions=settings.max_open_positions,
                max_total_open_risk_percent=Decimal(str(settings.max_total_open_risk_percent)),
                max_position_percent=Decimal(str(settings.max_position_percent)),
                risk_percent=Decimal(str(settings.max_risk_per_trade_percent)),
                commission_bps=Decimal(str(settings.commission_bps)),
                slippage_bps=Decimal(str(settings.slippage_bps)),
                max_participation_rate=Decimal(str(settings.paper_max_participation_rate)),
            )
        )

    @staticmethod
    def _eligible(candidate: dict[str, object]) -> tuple[bool, str]:
        plan = candidate.get("trade_plan_snapshot")
        if candidate.get("disposition") not in {"SIGNAL_CREATED", "SIGNAL_UPGRADED"}:
            return False, "NOT_NEW_IMMUTABLE_SIGNAL"
        if (
            not isinstance(plan, dict)
            or plan.get("plan_policy_version") != TRADE_PLAN_POLICY_VERSION
        ):
            return False, "NOT_TRADE_PLAN_V2"
        score = candidate.get("radar_score", 0)
        quality = candidate.get("data_quality", 0)
        if not isinstance(score, (int, float)) or score < 80:
            return False, "REJECTED_LOW_SCORE"
        if not isinstance(quality, (int, float)) or quality < 90:
            return False, "REJECTED_LOW_DATA_QUALITY"
        if plan.get("status") not in {"GIRIS_BOLGESINDE", "BREAKOUT_ONAYI"}:
            return False, "PLAN_NOT_ACTIONABLE"
        return True, "ELIGIBLE"

    def process(self, report: dict[str, object], now: datetime | None = None) -> dict[str, int]:
        if self.settings.trading_mode != "paper" or self.settings.live_trading:
            raise RuntimeError("PAPER_BRIDGE_REQUIRES_PAPER_ONLY_MODE")
        current = now or datetime.now(UTC)
        self._close_open_positions(current)
        executed, no_fill = self._execute_pending(current)
        if executed:
            self._close_open_positions(current)
        registered = ineligible = 0
        candidates = report.get("candidates", [])
        for raw in candidates if isinstance(candidates, list) else []:
            if not isinstance(raw, dict):
                continue
            candidate = {str(key): value for key, value in raw.items()}
            signal_id = str(candidate.get("signal_id", ""))
            if not signal_id:
                continue
            eligible, reason = self._eligible(candidate)
            if not eligible:
                ineligible += 1
                continue
            stamp = candidate.get("timestamp")
            signal_time = datetime.fromisoformat(stamp) if isinstance(stamp, str) else stamp
            if not isinstance(signal_time, datetime):
                continue
            event = PaperExecutionEventRow(
                execution_id=execution_id(signal_id),
                signal_id=signal_id,
                symbol=str(candidate["symbol"]),
                source=PAPER_SOURCE,
                policy_version=PAPER_ELIGIBILITY_POLICY_VERSION,
                requested_at=current,
                eligible_bar=None,
                status="PENDING_NEXT_BAR",
                provenance=jsonable(
                    {
                        "eligibility_reason": reason,
                        "signal_time": signal_time,
                        "candidate": candidate,
                        "acceptance_fixture": False,
                    }
                ),
                created_at=current,
            )
            try:
                with self.session_factory.begin() as session:
                    session.add(event)
                registered += 1
            except IntegrityError:
                pass
        return {
            "registered": registered,
            "executed": executed,
            "no_fill": no_fill,
            "ineligible": ineligible,
        }

    def _execute_pending(self, now: datetime) -> tuple[int, int]:
        with self.session_factory() as session:
            pending = session.scalars(
                select(PaperExecutionEventRow).where(
                    PaperExecutionEventRow.source == PAPER_SOURCE,
                    PaperExecutionEventRow.status == "PENDING_NEXT_BAR",
                )
            ).all()
        executed = no_fill = 0
        for event in pending:
            payload = event.provenance.get("candidate", {})
            plan = payload.get("trade_plan_snapshot", {}) if isinstance(payload, dict) else {}
            signal_value = event.provenance.get("signal_time")
            signal_time = (
                datetime.fromisoformat(signal_value)
                if isinstance(signal_value, str)
                else event.requested_at
            )
            eligible_after = max(_utc(signal_time), _utc(event.requested_at))
            with self.session_factory() as session:
                bars = session.scalars(
                    select(MarketBarRow)
                    .where(
                        MarketBarRow.symbol == event.symbol,
                        MarketBarRow.timeframe == "15m",
                        MarketBarRow.provider_id == "yfinance-research",
                        MarketBarRow.timestamp > eligible_after,
                        MarketBarRow.timestamp <= now - timedelta(minutes=15),
                    )
                    .order_by(MarketBarRow.timestamp)
                    .limit(2)
                ).all()
                prior = session.scalar(
                    select(MarketBarRow)
                    .where(
                        MarketBarRow.symbol == event.symbol,
                        MarketBarRow.timeframe == "15m",
                        MarketBarRow.provider_id == "yfinance-research",
                        MarketBarRow.timestamp <= signal_time,
                    )
                    .order_by(MarketBarRow.timestamp.desc())
                    .limit(1)
                )
                realized = session.scalar(
                    select(func.sum(PaperTradeRow.net_return)).where(
                        PaperTradeRow.portfolio_id == "paper-default",
                        PaperTradeRow.strategy_id == "radar-intraday-v1",
                        PaperTradeRow.exit_time.is_not(None),
                    )
                ) or Decimal("0")
                open_rows = session.scalars(
                    select(PaperTradeRow).where(
                        PaperTradeRow.portfolio_id == "paper-default",
                        PaperTradeRow.strategy_id == "radar-intraday-v1",
                        PaperTradeRow.exit_time.is_(None),
                        PaperTradeRow.active_symbol.is_not(None),
                    )
                ).all()
            if not bars:
                if now - eligible_after > timedelta(hours=2):
                    self._reject(event.execution_id, None, "ENTRY_WINDOW_EXPIRED")
                    no_fill += 1
                continue
            bar = bars[0]
            if _utc(bar.timestamp) - eligible_after > timedelta(hours=2):
                self._reject(event.execution_id, None, "ENTRY_WINDOW_EXPIRED")
                no_fill += 1
                continue
            if not isinstance(plan, dict):
                self._reject(event.execution_id, bar.timestamp, "INVALID_IMMUTABLE_PLAN")
                no_fill += 1
                continue
            targets = plan.get("targets", [])
            if not isinstance(targets, list) or len(targets) < 2:
                self._reject(event.execution_id, bar.timestamp, "INVALID_IMMUTABLE_PLAN")
                no_fill += 1
                continue
            order = ExecutionOrder(
                event.signal_id,
                event.execution_id,
                "paper-default",
                "radar-intraday-v1",
                event.symbol,
                signal_time,
                Decimal(str(plan["entry_zone_high"])),
                Decimal(str(plan["stop_price"])),
                Decimal(str(targets[0]["price"])),
                Decimal(str(targets[1]["price"])),
                int(payload.get("radar_score", 0)),
                int(payload.get("data_quality", 0)),
            )
            order.transition(ExecutionState.PENDING_ENTRY)
            existing = [self._domain_open(row) for row in open_rows]
            trade = self.execution.enter(
                order,
                bar.timestamp,
                Decimal(str(bar.open)),
                Decimal(str(self.settings.paper_default_account_equity)) + realized,
                existing,
                volume=Decimal(str(bar.volume)),
                previous_close=Decimal(str(prior.close)) if prior else None,
                high=Decimal(str(bar.high)),
                low=Decimal(str(bar.low)),
                close=Decimal(str(bar.close)),
            )
            if trade is None:
                self._reject(
                    event.execution_id,
                    bar.timestamp,
                    order.rejection_reason or "NO_FILL_UNKNOWN",
                    order.execution_provenance,
                )
                no_fill += 1
                continue
            try:
                self._persist_fill(event.execution_id, trade, order.execution_provenance)
                executed += 1
            except IntegrityError:
                self._reject(event.execution_id, bar.timestamp, "REJECTED_DUPLICATE_OPEN_POSITION")
                no_fill += 1
        return executed, no_fill

    @staticmethod
    def _next_expected_bar(stamp: datetime) -> datetime | None:
        """Only advance across known sessions; missing bars are not trade evidence."""
        calendar = bist_calendar()
        session = calendar.session(stamp)
        step = timedelta(minutes=15)
        if not session.verified or session.closes_at is None:
            return None
        candidate = _utc(stamp) + step
        if candidate + step <= _utc(session.closes_at):
            return candidate
        for offset in range(1, 11):
            following = calendar.session(session.day + timedelta(days=offset))
            if not following.verified:
                return None
            if following.opens_at is not None:
                return _utc(following.opens_at)
        return None

    def _close_open_positions(self, now: datetime) -> None:
        """Replay actual completed bars from the entry, conservatively stop at any gap."""
        with self.session_factory() as session:
            ids = list(
                session.scalars(
                    select(PaperTradeRow.trade_id).where(
                        PaperTradeRow.portfolio_id == "paper-default",
                        PaperTradeRow.strategy_id == "radar-intraday-v1",
                        PaperTradeRow.exit_time.is_(None),
                        PaperTradeRow.active_symbol.is_not(None),
                    )
                )
            )
        for trade_id in ids:
            with self.session_factory.begin() as session:
                row = session.scalar(
                    select(PaperTradeRow)
                    .where(
                        PaperTradeRow.trade_id == trade_id,
                        PaperTradeRow.exit_time.is_(None),
                        PaperTradeRow.active_symbol.is_not(None),
                    )
                    .with_for_update()
                )
                if row is None:
                    continue
                # Do not invent a valid plan for a legacy trade with invalid levels.
                if not row.stop_price < row.entry_price < row.target_1 < row.target_2:
                    row.active_symbol = None
                    row.exit_reason = "UNVERIFIABLE_INVALID_LEVELS"
                    log.warning("paper_exit_invalid_legacy_levels trade_id=%s", trade_id)
                    continue
                trade = self._domain_open(row)
                expected = _utc(row.entry_time)
                prior = session.scalar(
                    select(MarketBarRow.close)
                    .where(
                        MarketBarRow.symbol == row.symbol,
                        MarketBarRow.provider_id == "yfinance-research",
                        MarketBarRow.timeframe == "15m",
                        MarketBarRow.timestamp < row.entry_time,
                    )
                    .order_by(MarketBarRow.timestamp.desc())
                    .limit(1)
                )
                bars = session.scalars(
                    select(MarketBarRow)
                    .where(
                        MarketBarRow.symbol == row.symbol,
                        MarketBarRow.provider_id == "yfinance-research",
                        MarketBarRow.timeframe == "15m",
                        MarketBarRow.timestamp >= row.entry_time,
                        MarketBarRow.timestamp <= now - timedelta(minutes=15),
                    )
                    .order_by(MarketBarRow.timestamp)
                    .execution_options(yield_per=250)
                )
                for bar in bars:
                    stamp = _utc(bar.timestamp)
                    if stamp != expected:
                        log.warning(
                            "paper_exit_missing_history trade_id=%s expected=%s", trade_id, expected
                        )
                        # The provider's intraday history window cannot repair this old gap.
                        # Archive without inventing an exit, price or realized P/L.
                        if now - expected > timedelta(
                            days=self.settings.research_15m_lookback_days
                        ):
                            row.active_symbol = None
                            row.exit_reason = "UNVERIFIABLE_HISTORY_GAP"
                        break
                    self.execution.evaluate_exit(
                        trade,
                        stamp,
                        Decimal(str(bar.open)),
                        Decimal(str(bar.high)),
                        Decimal(str(bar.low)),
                        Decimal("0"),
                        volume=Decimal(str(bar.volume)),
                        previous_close=Decimal(str(prior)) if prior is not None else None,
                        close=Decimal(str(bar.close)),
                    )
                    if trade.exit_time is not None:
                        row.active_symbol = None
                        row.exit_time, row.exit_price, row.exit_reason = (
                            trade.exit_time,
                            trade.exit_price,
                            trade.exit_reason,
                        )
                        row.gross_return = trade.gross_pnl
                        row.fees = trade.commission
                        row.slippage = trade.slippage
                        row.net_return = trade.net_pnl
                        break
                    prior = bar.close
                    following = self._next_expected_bar(stamp)
                    if following is None:
                        break
                    expected = following
                bars.close()
                if (
                    row.active_symbol
                    and row.exit_time is None
                    and (now - expected > timedelta(days=self.settings.research_15m_lookback_days))
                ):
                    row.active_symbol = None
                    row.exit_reason = "UNVERIFIABLE_HISTORY_GAP"

    def _domain_open(self, row: PaperTradeRow) -> ExecutedTrade:
        # Existing positions keep their original levels, but reserve risk including
        # estimated fees/slippage in the budget for new positions.
        try:
            unit_risk, _ = net_trade_levels(
                row.entry_price, row.stop_price, row.target_2, self.execution.config
            )
        except ValueError:
            unit_risk = max(Decimal("0"), row.entry_price - row.stop_price)
        return ExecutedTrade(
            "persisted",
            row.trade_id,
            row.trade_id,
            row.portfolio_id,
            row.strategy_id,
            row.symbol,
            row.signal_time,
            row.entry_time,
            row.entry_price,
            row.stop_price,
            row.target_1,
            row.target_2,
            row.position_size,
            Decimal("0"),
            "NEXT_BAR_OPEN",
            initial_risk=row.position_size * unit_risk,
            slippage=row.slippage,
        )

    def _reject(
        self,
        execution_id: str,
        bar: datetime | None,
        reason: str,
        provenance: dict[str, object] | None = None,
    ) -> None:
        with self.session_factory.begin() as session:
            row = session.scalar(
                select(PaperExecutionEventRow)
                .where(PaperExecutionEventRow.execution_id == execution_id)
                .with_for_update()
            )
            if row is not None and row.status == "PENDING_NEXT_BAR":
                row.eligible_bar = bar
                row.status = "NO_FILL"
                row.provenance = (
                    row.provenance | jsonable(provenance or {}) | {"no_fill_reason": reason}
                )

    def _persist_fill(
        self, execution_id: str, trade: ExecutedTrade, provenance: dict[str, object]
    ) -> None:
        with self.session_factory.begin() as session:
            event = session.scalar(
                select(PaperExecutionEventRow)
                .where(PaperExecutionEventRow.execution_id == execution_id)
                .with_for_update()
            )
            if event is None or event.status != "PENDING_NEXT_BAR":
                return
            session.add(
                PaperTradeRow(
                    trade_id=trade.trade_id,
                    symbol=trade.symbol,
                    portfolio_id=trade.portfolio_id,
                    strategy_id=trade.strategy_id,
                    active_symbol=trade.symbol,
                    signal_time=trade.signal_time,
                    entry_time=trade.entry_time,
                    entry_price=trade.entry_price,
                    position_size=trade.quantity,
                    stop_price=trade.stop,
                    target_1=trade.target_1,
                    target_2=trade.target_2,
                    fees=trade.commission,
                    slippage=trade.slippage,
                )
            )
            event.eligible_bar = trade.entry_time
            event.status = "FILLED"
            event.provenance = (
                event.provenance | jsonable(provenance) | {"trade_id": trade.trade_id}
            )
