import shutil
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any

import numpy as np
from sqlalchemy import func, select, text

from app.core.config import get_settings
from app.database.base import (
    DataFreshnessObservationRow,
    EventRow,
    MarketBarRow,
    ResearchCycleRow,
    SessionLocal,
    UniverseSymbolRow,
    WorkerStateRow,
)
from app.market.calendar import SessionKind, bist_calendar


class HealthState(StrEnum):
    HEALTHY = "HEALTHY"
    DEGRADED = "DEGRADED"
    UNHEALTHY = "UNHEALTHY"
    UNKNOWN = "UNKNOWN"


_SEVERITY = {
    HealthState.UNKNOWN: 1,
    HealthState.HEALTHY: 0,
    HealthState.DEGRADED: 2,
    HealthState.UNHEALTHY: 3,
}


def _age(now: datetime, value: datetime | None) -> float | None:
    if value is None:
        return None
    aware = value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
    return max(0.0, (now - aware).total_seconds() / 60)


def _component(state: HealthState, **metrics: Any) -> dict[str, object]:
    return {"status": state.value, "metrics": metrics}


def health_snapshot(now: datetime | None = None) -> dict[str, object]:
    current = now or datetime.now(UTC)
    settings = get_settings()
    components: dict[str, dict[str, object]] = {"api": _component(HealthState.HEALTHY)}
    try:
        with SessionLocal() as session:
            session.execute(text("SELECT 1"))
            components["database"] = _component(HealthState.HEALTHY)
            workers = {row.job_name: row for row in session.scalars(select(WorkerStateRow)).all()}
            active_rows = session.scalars(
                select(UniverseSymbolRow).where(UniverseSymbolRow.active.is_(True))
            ).all()
            latest_bar = session.scalar(
                select(func.max(MarketBarRow.timestamp)).where(MarketBarRow.timeframe == "15m")
            )
            latency_rows = session.execute(
                select(
                    DataFreshnessObservationRow.bar_close_time,
                    DataFreshnessObservationRow.provider_available_time,
                ).where(
                    DataFreshnessObservationRow.provider_id == "yfinance-research",
                    DataFreshnessObservationRow.bar_close_time >= current - timedelta(days=7),
                )
            ).all()
            job_events = session.scalars(
                select(EventRow).where(
                    EventRow.event == "job_status",
                    EventRow.created_at >= current - timedelta(hours=24),
                )
            ).all()
            research = session.scalar(
                select(ResearchCycleRow).order_by(ResearchCycleRow.created_at.desc()).limit(1)
            )
    except Exception as exc:
        components["database"] = _component(
            HealthState.UNHEALTHY, error_class=type(exc).__name__, error_message=str(exc)[:200]
        )
        for name in (
            "worker",
            "provider",
            "market_data_freshness",
            "scan_scheduler",
            "research_cycle",
            "ml_shadow",
        ):
            components[name] = _component(HealthState.UNKNOWN)
        return _finish(components)

    update = workers.get("intraday_data_update")
    scan = workers.get("intraday_radar_scan") or workers.get("autonomous_market_scan")
    scheduler = workers.get("autonomous_market_scan") or scan
    ml = workers.get("autonomous_research_cycle")
    worker_age = _age(current, scan.last_success_at if scan else None)
    running_age = _age(current, scan.last_started_at if scan else None)
    worker_state = (
        HealthState.UNKNOWN
        if scan is None
        else HealthState.UNHEALTHY
        if scan.status == "RUNNING" and running_age is not None and running_age > 30
        else HealthState.DEGRADED
        if scan.status == "DEGRADED" or (worker_age is not None and worker_age > 45)
        else HealthState.HEALTHY
    )
    components["worker"] = _component(
        worker_state,
        last_success_at=scan.last_success_at if scan else None,
        last_failure_at=scan.last_failure_at if scan else None,
        last_success_age_minutes=worker_age,
        job_status=scan.status if scan else None,
    )

    active = len(active_rows)
    available = sum(row.provider_status == "AVAILABLE" for row in active_rows)
    unavailable = sum(row.provider_status == "PROVIDER_UNAVAILABLE" for row in active_rows)
    temporary = sum(row.provider_status == "TEMPORARILY_DEGRADED" for row in active_rows)
    missing = active - available
    stale = sum(
        row.provider_status == "AVAILABLE"
        and (_age(current, row.latest_provider_timestamp) or float("inf"))
        > settings.intraday_stale_minutes
        for row in active_rows
    )
    provider_age = _age(current, update.last_success_at if update else None)
    provider_coverage = available / active if active else None
    provider_state = (
        HealthState.UNKNOWN
        if update is None
        else HealthState.UNHEALTHY
        if available == 0 or (provider_age is not None and provider_age > 180)
        else HealthState.DEGRADED
        if update.status == "DEGRADED"
        or (provider_coverage is not None and provider_coverage < 0.99)
        or (provider_age is not None and provider_age > 45)
        else HealthState.HEALTHY
    )
    latencies = [
        (available_at - close.replace(tzinfo=available_at.tzinfo)).total_seconds()
        if close.tzinfo is None
        else (available_at - close).total_seconds()
        for close, available_at in latency_rows
    ]
    components["provider"] = _component(
        provider_state,
        provider_id="yfinance-research",
        data_environment=settings.data_environment,
        last_success_at=update.last_success_at if update else None,
        last_success_age_minutes=provider_age,
        requested_symbols=(update.detail or {}).get("requested_symbols") if update else None,
        available_symbols=available,
        missing_symbols=missing,
        coverage_percent=(
            round(provider_coverage * 100, 2) if provider_coverage is not None else None
        ),
        unavailable_symbols=unavailable,
        temporarily_degraded_symbols=temporary,
        possibly_delisted_symbols=unavailable,
        latency_p50_seconds=round(float(np.percentile(latencies, 50)), 2) if latencies else None,
        latency_p95_seconds=round(float(np.percentile(latencies, 95)), 2) if latencies else None,
        latency_observations=len(latencies),
    )

    bar_age = _age(current, latest_bar)
    market_session = bist_calendar().session(current)
    freshness_state = (
        HealthState.UNKNOWN
        if latest_bar is None or market_session.kind == SessionKind.UNKNOWN
        else HealthState.HEALTHY
        if not market_session.is_open_at(current)
        or (bar_age is not None and bar_age <= settings.intraday_stale_minutes)
        else HealthState.DEGRADED
        if bar_age is not None and bar_age <= settings.intraday_stale_minutes * 3
        else HealthState.UNHEALTHY
    )
    components["market_data_freshness"] = _component(
        freshness_state,
        latest_completed_market_bar=latest_bar,
        latest_bar_age_minutes=bar_age,
        stale_symbols=stale,
        calendar_status=market_session.kind.value,
        calendar_id=market_session.calendar_id,
        calendar_verified=market_session.verified,
    )

    relevant = [e for e in job_events if e.detail.get("job_name") == "autonomous_market_scan"]
    failed = sum(not bool(e.detail.get("success")) for e in relevant)
    ratio = failed / len(relevant) if relevant else None
    unresolved_scheduler_failure = bool(
        scheduler
        and scheduler.last_failure_at is not None
        and (
            scheduler.last_success_at is None
            or scheduler.last_failure_at > scheduler.last_success_at
        )
    )
    scheduler_state = (
        HealthState.UNKNOWN
        if scheduler is None
        else HealthState.UNHEALTHY
        if ratio is not None and ratio >= 0.5 and unresolved_scheduler_failure
        else HealthState.DEGRADED
        if scheduler.status == "DEGRADED" or unresolved_scheduler_failure
        else HealthState.HEALTHY
    )
    components["scan_scheduler"] = _component(
        scheduler_state,
        last_completed_scan=scheduler.last_success_at if scheduler else None,
        last_completed_scan_age_minutes=_age(
            current, scheduler.last_success_at if scheduler else None
        ),
        last_failed_scan=scheduler.last_failure_at if scheduler else None,
        failure_ratio_24h=ratio,
        terminal_runs_24h=len(relevant),
    )
    research_state = (
        HealthState.UNKNOWN
        if research is None
        else HealthState.HEALTHY
        if research.status == "COMPLETED"
        else HealthState.DEGRADED
        if research.status in {"PARTIAL", "RUNNING"}
        else HealthState.UNHEALTHY
    )
    components["research_cycle"] = _component(
        research_state,
        last_status=research.status if research else None,
        last_cycle_at=research.created_at if research else None,
        cycle_id=research.cycle_id if research else None,
    )
    components["ml_shadow"] = _component(
        HealthState.DEGRADED if ml and ml.status == "DEGRADED" else HealthState.HEALTHY,
        mode=settings.ml_mode,
        changes_radar=settings.allow_ml_to_change_radar,
        auto_promotion=settings.auto_promotion,
        last_success_at=ml.last_success_at if ml else None,
        last_failure_at=ml.last_failure_at if ml else None,
    )
    return _finish(components)


def _finish(components: dict[str, dict[str, object]]) -> dict[str, object]:
    states = [HealthState(str(item["status"])) for item in components.values()]
    overall = max(states, key=lambda value: _SEVERITY[value])
    usage = shutil.disk_usage(".")
    return {
        "overall_status": overall.value,
        "subsystems": components,
        "disk_free_percent": round(usage.free / usage.total * 100, 2),
        "generated_at": datetime.now(UTC),
    }
