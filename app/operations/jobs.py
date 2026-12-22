from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import text

from app.database.base import EventRow, SessionLocal, WorkerStateRow


def _start_job(job_name: str, session_factory: Any) -> None:
    with session_factory.begin() as session:
        state = session.get(WorkerStateRow, job_name)
        if state is None:
            state = WorkerStateRow(job_name=job_name, status="RUNNING", detail={})
            session.add(state)
        state.status, state.last_started_at = "RUNNING", datetime.now(UTC)


def _finish_running(job_name: str, session_factory: Any) -> None:
    with session_factory.begin() as session:
        state = session.get(WorkerStateRow, job_name)
        if state is not None and state.status == "RUNNING":
            state.status = "IDLE"


@contextmanager
def job_lock(job_name: str, session_factory: Any = SessionLocal) -> Iterator[bool]:
    """Keep the PostgreSQL advisory lock on one dedicated connection."""
    with session_factory() as session:
        bind = session.bind
        dialect = bind.dialect.name
        if dialect != "postgresql":
            state = session.get(WorkerStateRow, job_name)
            acquired = state is None or state.status != "RUNNING"
    if dialect == "postgresql":
        # Committing an ORM Session may return its connection to the pool.
        # Session-level advisory locks must instead stay on this same connection.
        with bind.connect() as connection:
            acquired = bool(
                connection.scalar(
                    text("SELECT pg_try_advisory_lock(hashtext(:name))"), {"name": job_name}
                )
            )
            connection.commit()
            try:
                if acquired:
                    _start_job(job_name, session_factory)
                yield acquired
            finally:
                if acquired:
                    try:
                        _finish_running(job_name, session_factory)
                    finally:
                        connection.execute(
                            text("SELECT pg_advisory_unlock(hashtext(:name))"), {"name": job_name}
                        )
                        connection.commit()
        return
    if not acquired:
        yield False
        return
    _start_job(job_name, session_factory)
    try:
        yield True
    finally:
        _finish_running(job_name, session_factory)


def mark_job(
    job_name: str,
    success: bool,
    detail: dict[str, object],
    last_bar: datetime | None = None,
    session_factory: Any = SessionLocal,
) -> None:
    now = datetime.now(UTC)
    with session_factory.begin() as session:
        state = session.get(WorkerStateRow, job_name)
        if state is None:
            state = WorkerStateRow(job_name=job_name, status="UNKNOWN", detail={})
            session.add(state)
        state.last_started_at = now
        state.status = "HEALTHY" if success else "DEGRADED"
        state.last_success_at = now if success else state.last_success_at
        state.last_failure_at = now if not success else state.last_failure_at
        state.last_processed_bar = last_bar or state.last_processed_bar
        state.detail = detail
        session.add(
            EventRow(
                event="job_status",
                created_at=now,
                detail={
                    "job_name": job_name,
                    "success": success,
                    "last_bar": last_bar.isoformat() if last_bar else None,
                    "context": detail,
                },
            )
        )
