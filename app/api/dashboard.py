import logging
from datetime import UTC, datetime
from decimal import Decimal
from hashlib import sha256
from pathlib import Path

from sqlalchemy import desc, func, select

from app.core.config import get_settings
from app.data.research import load_universe
from app.data.research_repository import ResearchRepository
from app.database.base import (
    MarketBarRow,
    MlFeatureSnapshotRow,
    MlOutcomeRow,
    NotificationEventRow,
    PaperTradeRow,
    SessionLocal,
    UniverseSymbolRow,
    WorkerStateRow,
)
from app.intraday.repository import IntradayRepository
from app.market.bist import canonical_bist_symbol
from app.market.calendar import bist_calendar
from app.operations.health import health_snapshot

log = logging.getLogger(__name__)

ACTION_PRIORITY = {
    "BREAKOUT_ONAYI": 0,
    "GIRIS_BOLGESINDE": 1,
    "GIRIS_BEKLENIYOR": 2,
    "KACMIS_KOVALAMA": 3,
    "GECERSIZ": 4,
}


def _radar_snapshot_id(data_timestamp: object) -> str:
    return sha256(f"radar:{data_timestamp}".encode()).hexdigest()[:24]


def market_open(now: datetime | None = None) -> bool:
    return bist_calendar().market_open(now)


def _parse_timestamp(value: object) -> datetime | None:
    if isinstance(value, datetime):
        return value
    if isinstance(value, str):
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    return None


def freshness(timestamp: datetime | None, stale_minutes: int = 45) -> dict[str, object]:
    if timestamp is None:
        return {"state": "UNKNOWN", "age_minutes": None, "label": "Veri yok"}
    age = max(0.0, (datetime.now(UTC) - timestamp.astimezone(UTC)).total_seconds() / 60)
    if not market_open():
        state, label = "MARKET_CLOSED", "Piyasa kapalı — son tamamlanmış veri"
    elif age <= stale_minutes:
        state, label = "FRESH", f"Veri {age:.0f} dk yaşında"
    elif age <= stale_minutes * 3:
        state, label = "DELAYED", f"Veri {age:.0f} dk gecikmeli"
    else:
        state, label = "STALE", f"Veri eski: {age / 60:.1f} saat"
    return {"state": state, "age_minutes": age, "label": label}


def dashboard_summary() -> dict[str, object]:
    report = ResearchRepository().latest_report("intraday_scan") or {}
    report_candidates = report.get("candidates", [])
    candidates = _unique_candidates(
        report_candidates if isinstance(report_candidates, list) else []
    )
    timestamp_value = report.get("data_timestamp")
    timestamp: datetime | None = (
        datetime.fromisoformat(timestamp_value)
        if isinstance(timestamp_value, str)
        else timestamp_value
        if isinstance(timestamp_value, datetime)
        else None
    )
    counts = {
        name: 0 for name in ("VERY_STRONG_CANDIDATE", "STRONG_CANDIDATE", "CANDIDATE", "WATCH")
    }
    for row in candidates:
        if isinstance(row, dict) and row.get("classification") in counts:
            counts[str(row["classification"])] += 1
    ml = IntradayRepository().status()
    with SessionLocal() as session:
        data_job = session.get(WorkerStateRow, "intraday_data_update")
        scan_job = session.get(WorkerStateRow, "intraday_radar_scan")
    operational_health = health_snapshot()
    health_components = operational_health["subsystems"]
    assert isinstance(health_components, dict)
    return {
        "provider": "Yahoo Finance via yfinance",
        "provider_health": health_components["provider"]["status"],
        "system_health": operational_health["overall_status"],
        "paper_mode": True,
        "research_only": True,
        "market_open": market_open(),
        "data_timestamp": timestamp,
        "freshness": freshness(timestamp),
        "counts": counts | {"PENDING_OUTCOMES": ml["pending"]},
        "last_data_update": data_job.last_success_at if data_job else None,
        "last_provider_attempt": data_job.last_started_at if data_job else None,
        "last_scan": scan_job.last_success_at if scan_job else None,
    }


def candidates() -> list[dict[str, object]]:
    report = ResearchRepository().latest_report("intraday_scan") or {}
    return _candidates_from_report(report)


def _candidates_from_report(report: dict[str, object]) -> list[dict[str, object]]:
    rows = report.get("candidates", [])
    if not isinstance(rows, list):
        return []
    bist100 = {
        member.symbol
        for member in load_universe(Path("config/universes/bist100.csv")).members
        if member.active
    }
    return [row | {"bist100_member": row["symbol"] in bist100} for row in _unique_candidates(rows)]


def _candidate_timestamp(row: dict[str, object]) -> datetime:
    value = row.get("timestamp")
    if isinstance(value, datetime):
        return value
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            pass
    return datetime.min.replace(tzinfo=UTC)


def _unique_candidates(rows: list[object]) -> list[dict[str, object]]:
    """Keep the newest canonical observation per symbol, then rank deterministically."""
    newest: dict[str, dict[str, object]] = {}
    for raw in rows:
        if not isinstance(raw, dict):
            continue
        row = {str(key): value for key, value in raw.items()}
        symbol = canonical_bist_symbol(row.get("symbol", ""))
        if not symbol:
            continue
        row["symbol"] = symbol
        strategies = row.get("matched_strategies")
        strategy = row.get("strategy_id")
        matched = set(strategies if isinstance(strategies, list) else [])
        if strategy:
            matched.add(str(strategy))
        current = newest.get(symbol)
        if current is not None:
            current_matched = current.get("matched_strategies")
            matched.update(current_matched if isinstance(current_matched, list) else [])
            current_strategy = current.get("strategy_id")
            if current_strategy:
                matched.add(str(current_strategy))

        # Newest observation wins; ties use score then confidence, never input order.
        def preference(item: dict[str, object]) -> tuple[int, datetime, float, float]:
            score = item.get("radar_score", 0)
            confidence = item.get("confidence", item.get("data_quality", 0))
            return (
                -ACTION_PRIORITY.get(str(item.get("action_state", "")), 5),
                _candidate_timestamp(item),
                float(score) if isinstance(score, (int, float)) else 0,
                float(confidence) if isinstance(confidence, (int, float)) else 0,
            )

        winner = row if current is None or preference(row) > preference(current) else current
        winner["matched_strategies"] = sorted(matched)
        newest[symbol] = winner
        if current is not None:
            log.debug("duplicate_symbol_merged symbol=%s strategies=%s", symbol, sorted(matched))

    def rank(row: dict[str, object]) -> tuple[int, float, float, int, str]:
        value = row.get("radar_score", 0)
        score = int(value) if isinstance(value, (int, float, str)) else 0
        distance = row.get("breakout_distance", float("inf"))
        return (
            ACTION_PRIORITY.get(str(row.get("action_state", "")), 5),
            abs(float(distance)) if isinstance(distance, (int, float)) else float("inf"),
            -_candidate_timestamp(row).timestamp(),
            -score,
            str(row["symbol"]),
        )

    return sorted(newest.values(), key=rank)


def trade_plan(symbol: str) -> dict[str, object]:
    canonical = symbol.upper()
    candidate = next((row for row in candidates() if row.get("symbol") == canonical), None)
    if candidate is None:
        return {
            "symbol": canonical,
            "status": "GECERSIZ",
            "research_only": True,
            "explanation": ["Henüz yeterli aday ve risk bağlamı yok."],
        }
    stored = _persisted_plans([candidate]).get(canonical)
    if stored is not None:
        return stored
    return {
        "symbol": canonical,
        "status": "PLAN_UNAVAILABLE",
        "research_only": True,
        "explanation": ["Persist edilmiş işlem planı henüz hazır değil."],
    }


def dashboard_trade_plans() -> list[dict[str, object]]:
    return list(_persisted_plans(candidates()).values())


def _persisted_plans(candidate_rows: list[dict[str, object]]) -> dict[str, dict[str, object]]:
    closed = not market_open()

    def view(plan: dict[str, object]) -> dict[str, object]:
        stamp = _parse_timestamp(plan.get("timestamp"))
        age = (datetime.now(UTC) - stamp.astimezone(UTC)).total_seconds() / 60 if stamp else None
        return {str(key): value for key, value in plan.items()} | {
            "market_closed": closed,
            "data_age_minutes": max(0, age) if age is not None else None,
            "stale": age is None or age > get_settings().intraday_stale_minutes,
        }

    result: dict[str, dict[str, object]] = {}
    missing_ids: dict[str, str] = {}
    for candidate in candidate_rows:
        plan = candidate.get("trade_plan_snapshot")
        if isinstance(plan, dict):
            result[str(candidate["symbol"])] = view(plan)
        elif candidate.get("signal_id"):
            missing_ids[str(candidate["signal_id"])] = str(candidate["symbol"])
    if missing_ids:
        with SessionLocal() as session:
            rows = session.scalars(
                select(MlFeatureSnapshotRow).where(MlFeatureSnapshotRow.signal_id.in_(missing_ids))
            ).all()
        for row in rows:
            plan = row.features.get("trade_plan_snapshot")
            if isinstance(plan, dict):
                result[missing_ids[row.signal_id]] = view(plan)
    return result


def dashboard_opportunities() -> dict[str, object]:
    """Coherent candidate + backend-owned plan view from a single completed scan."""
    report = ResearchRepository().latest_report("intraday_scan") or {}
    candidate_rows = _candidates_from_report(report)
    plans = _persisted_plans(candidate_rows)
    data_timestamp = report.get("data_timestamp")
    if data_timestamp is None and candidate_rows:
        data_timestamp = max(_candidate_timestamp(row) for row in candidate_rows)
    snapshot_id = _radar_snapshot_id(data_timestamp)
    return {
        "snapshot_id": snapshot_id,
        "data_timestamp": data_timestamp,
        "opportunities": [
            {
                "candidate": row,
                "plan": plans.get(str(row["symbol"])),
                "snapshot_id": snapshot_id,
                "data_timestamp": data_timestamp,
            }
            for row in candidate_rows
        ],
    }


def dashboard_snapshot_status() -> dict[str, object]:
    """Return persisted snapshot metadata only; never run financial computation."""
    with SessionLocal() as session:
        job = session.get(WorkerStateRow, "intraday_radar_scan")
    data_timestamp = job.last_processed_bar if job else None
    generated_at = job.last_success_at if job else None
    return {
        "snapshot_id": _radar_snapshot_id(data_timestamp),
        "data_timestamp": data_timestamp,
        "generated_at": generated_at,
        "market_open": market_open(),
        "freshness": freshness(_parse_timestamp(data_timestamp)),
    }


def symbol_detail(symbol: str, limit: int = 160) -> dict[str, object] | None:
    canonical = symbol.upper()
    candidate = next((row for row in candidates() if row.get("symbol") == canonical), None)
    with SessionLocal() as session:
        bars = session.scalars(
            select(MarketBarRow)
            .where(MarketBarRow.symbol == canonical, MarketBarRow.timeframe == "15m")
            .order_by(desc(MarketBarRow.timestamp))
            .limit(min(max(limit, 20), 500))
        ).all()
        progression = session.scalars(
            select(MlFeatureSnapshotRow)
            .where(MlFeatureSnapshotRow.symbol == canonical)
            .order_by(MlFeatureSnapshotRow.signal_time)
            .limit(200)
        ).all()
        universe = session.get(UniverseSymbolRow, canonical)
    if candidate is None and not bars:
        return None
    return {
        "symbol": canonical,
        "candidate": candidate,
        "bars": [
            {
                "timestamp": row.timestamp,
                "open": row.open,
                "high": row.high,
                "low": row.low,
                "close": row.close,
                "volume": row.volume,
            }
            for row in reversed(bars)
        ],
        "progression": [dict(row.features) | {"lifecycle": row.lifecycle} for row in progression],
        "freshness": freshness(bars[0].timestamp if bars else None),
        "trade_plan": trade_plan(canonical),
        "universe_metadata": (
            {
                "universe": "BIST Tüm",
                "company_name": universe.company_name,
                "market": universe.market,
                "provider": "Yahoo Research",
                "provider_status": universe.provider_status,
                "validation_status": universe.validation_status,
            }
            if universe is not None
            else None
        ),
    }


def signal_history(limit: int = 100, symbol: str | None = None) -> list[dict[str, object]]:
    with SessionLocal() as session:
        query = (
            select(MlFeatureSnapshotRow)
            .order_by(desc(MlFeatureSnapshotRow.signal_time))
            .limit(min(max(limit, 1), 500))
        )
        if symbol:
            query = query.where(MlFeatureSnapshotRow.symbol == symbol.upper())
        rows = session.scalars(query).all()
        return [dict(row.features) | {"lifecycle": row.lifecycle} for row in rows]


def performance_summary() -> dict[str, object]:
    with SessionLocal() as session:
        trades = session.scalars(
            select(PaperTradeRow).where(
                PaperTradeRow.portfolio_id == "paper-default",
                PaperTradeRow.strategy_id == "radar-intraday-v1",
            )
        ).all()
    realized = sum((trade.net_return for trade in trades if trade.exit_time), Decimal("0"))
    return {
        "paper_only": True,
        "trade_count": len(trades),
        "open_positions": sum(
            trade.exit_time is None and trade.active_symbol is not None for trade in trades
        ),
        "unverifiable_trades": sum(
            trade.exit_time is None and trade.active_symbol is None for trade in trades
        ),
        "closed_trades": sum(trade.exit_time is not None for trade in trades),
        "realized_pnl": float(realized),
        "unrealized_pnl": None,
        "mtm_equity": None,
        "message": "Güncel araştırma fiyatı yoksa unrealized P&L uydurulmaz.",
    }


def system_overview() -> dict[str, object]:
    with SessionLocal() as session:
        jobs = session.scalars(select(WorkerStateRow)).all()
        notifications = session.scalar(select(func.count()).select_from(NotificationEventRow)) or 0
        outcomes = session.scalar(select(func.count()).select_from(MlOutcomeRow)) or 0
    operational = health_snapshot()
    subsystems = operational["subsystems"]
    assert isinstance(subsystems, dict)
    return {
        "database": subsystems["database"]["status"],
        "overall_status": operational["overall_status"],
        "subsystems": subsystems,
        "worker_jobs": [
            {
                "job_name": row.job_name,
                "status": row.status,
                "last_success": row.last_success_at,
                "last_failure": row.last_failure_at,
                "detail": row.detail,
            }
            for row in jobs
        ],
        "notifications": notifications,
        "outcome_labels": outcomes,
        "telegram": "CONFIGURED_EXTERNALLY_OR_DISABLED",
    }
