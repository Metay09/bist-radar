from collections.abc import Iterator, Mapping
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.backtest.repository import jsonable
from app.database.base import (
    MlEvaluationRow,
    MlFeatureSnapshotRow,
    MlModelRow,
    MlOutcomeRow,
    MlPredictionRow,
    SessionLocal,
    SignalAuditRow,
)
from app.intraday.core import IntradaySnapshot
from app.intraday.outcomes import HorizonOutcome, LabelStatus, lifecycle


class IntradayRepository:
    def __init__(self, session_factory: Any = SessionLocal) -> None:
        self.session_factory = session_factory

    def save_signal(
        self,
        snapshot: IntradaySnapshot,
        cooldown_minutes: int,
        upgrade_points: int,
        plan_snapshot: dict[str, object] | None = None,
    ) -> str:
        with self.session_factory() as session:
            if cooldown_minutes < 0 and session.get(MlFeatureSnapshotRow, snapshot.signal_id):
                return "REJECTED_DUPLICATE"
            previous = session.scalar(
                select(MlFeatureSnapshotRow)
                .where(
                    MlFeatureSnapshotRow.symbol == snapshot.symbol,
                    MlFeatureSnapshotRow.timeframe == snapshot.timeframe,
                    MlFeatureSnapshotRow.signal_time
                    >= snapshot.timestamp - timedelta(minutes=cooldown_minutes),
                )
                .order_by(MlFeatureSnapshotRow.signal_time.desc())
                .limit(1)
            )
            if previous is not None:
                old_score = int(previous.features.get("radar_score", 0))
                disposition = (
                    "SIGNAL_UPGRADED"
                    if snapshot.radar_score >= old_score + upgrade_points
                    else "REJECTED_COOLDOWN"
                )
                if disposition == "REJECTED_COOLDOWN":
                    return disposition
            else:
                disposition = "SIGNAL_CREATED"
            try:
                features = snapshot.payload()
                if plan_snapshot is not None:
                    features["trade_plan_snapshot"] = plan_snapshot
                session.add(
                    MlFeatureSnapshotRow(
                        signal_id=snapshot.signal_id,
                        symbol=snapshot.symbol,
                        timeframe=snapshot.timeframe,
                        signal_time=snapshot.timestamp,
                        lifecycle="OUTCOME_PENDING",
                        feature_schema_version=snapshot.feature_schema_version,
                        features=jsonable(features),
                    )
                )
                session.commit()
            except IntegrityError:
                session.rollback()
                return "REJECTED_DUPLICATE"
        return disposition

    def signals(
        self,
        symbol: str | None = None,
        *,
        since: datetime | None = None,
        unfinished_only: bool = False,
    ) -> list[dict[str, object]]:
        with self.session_factory() as session:
            query = select(MlFeatureSnapshotRow)
            if symbol:
                query = query.where(MlFeatureSnapshotRow.symbol == symbol)
            if since is not None:
                query = query.where(MlFeatureSnapshotRow.signal_time >= since)
            if unfinished_only:
                terminal_audit = select(SignalAuditRow.signal_id).where(
                    SignalAuditRow.audit_version == 2,
                    SignalAuditRow.terminal_at.is_not(None),
                )
                query = query.where(
                    (MlFeatureSnapshotRow.lifecycle != "FULLY_LABELED")
                    | MlFeatureSnapshotRow.signal_id.not_in(terminal_audit)
                )
            rows = session.scalars(query.order_by(MlFeatureSnapshotRow.signal_time.desc()))
            return [dict(row.features) | {"lifecycle": row.lifecycle} for row in rows]

    def save_outcomes(self, signal_id: str, outcomes: dict[str, HorizonOutcome]) -> None:
        with self.session_factory.begin() as session:
            signal = session.get(MlFeatureSnapshotRow, signal_id)
            if signal is None:
                raise ValueError("unknown signal")
            existing = {
                row.horizon: row
                for row in session.scalars(
                    select(MlOutcomeRow).where(MlOutcomeRow.signal_id == signal_id)
                )
            }
            effective = dict(outcomes)
            for horizon, item in outcomes.items():
                row = existing.get(horizon)
                if (
                    row is not None
                    and row.status == "LABEL_AVAILABLE"
                    and item.status.value == "LABEL_PENDING"
                ):
                    effective[horizon] = HorizonOutcome(horizon, LabelStatus.LABEL_AVAILABLE)
                    continue
                payload = jsonable(asdict(item))
                if row is None:
                    session.add(
                        MlOutcomeRow(
                            signal_id=signal_id,
                            horizon=horizon,
                            status=item.status.value,
                            outcome=payload,
                        )
                    )
                elif row.status != item.status.value or row.outcome != payload:
                    row.status, row.outcome = item.status.value, payload
            signal.lifecycle = lifecycle(effective)

    def save_audit(self, signal_id: str, audit: Mapping[str, object], now: datetime) -> None:
        with self.session_factory.begin() as session:
            row = session.get(SignalAuditRow, signal_id)
            if row is None:
                session.add(SignalAuditRow(signal_id=signal_id, updated_at=now, **audit))
                return
            if "audit_version" not in audit:
                for field in (
                    "stop_hit_at",
                    "target1_hit_at",
                    "target2_hit_at",
                    "target3_hit_at",
                ):
                    if getattr(row, field) is None and audit.get(field) is not None:
                        setattr(row, field, audit[field])
                if row.ordering == "NONE" and audit.get("ordering") != "NONE":
                    row.ordering = str(audit["ordering"])
                row.result_classification = str(audit["result_classification"])
                row.updated_at = now
                return
            # The state is a deterministic replay of completed bars. Replacing the
            # legacy v1 touch audit is intentional: v1 did not require an entry.
            for field in (
                "audit_version",
                "entry_hit_at",
                "entry_price",
                "stop_hit_at",
                "target1_hit_at",
                "target2_hit_at",
                "target3_hit_at",
                "ordering",
                "result_classification",
                "highest_target",
                "bars_to_entry",
                "bars_after_entry",
                "terminal_at",
            ):
                setattr(row, field, audit[field])
            row.updated_at = now

    def _outcome_rows(
        self, horizon: str | None = None, *, limit: int | None = None, offset: int = 0
    ) -> Iterator[dict[str, object]]:
        # One streaming SQL join instead of one query per outcome row.
        with self.session_factory() as session:
            query = select(
                MlOutcomeRow.signal_id, MlOutcomeRow.outcome, MlFeatureSnapshotRow.features
            ).outerjoin(
                MlFeatureSnapshotRow, MlFeatureSnapshotRow.signal_id == MlOutcomeRow.signal_id
            )
            if horizon is not None:
                query = query.where(MlOutcomeRow.horizon == horizon)
            if limit is not None:
                page = (
                    select(MlFeatureSnapshotRow.signal_id)
                    .where(
                        select(MlOutcomeRow.id)
                        .where(MlOutcomeRow.signal_id == MlFeatureSnapshotRow.signal_id)
                        .exists()
                    )
                    .order_by(
                        MlFeatureSnapshotRow.signal_time.desc(),
                        MlFeatureSnapshotRow.signal_id,
                    )
                    .limit(limit)
                    .offset(offset)
                    .correlate(None)
                )
                query = query.where(MlOutcomeRow.signal_id.in_(page)).order_by(
                    MlFeatureSnapshotRow.signal_time.desc(),
                    MlFeatureSnapshotRow.signal_id,
                    MlOutcomeRow.id,
                )
            else:
                query = query.order_by(MlOutcomeRow.id)
            for signal_id, outcome, features in session.execute(
                query.execution_options(yield_per=1000)
            ):
                yield dict(features or {}) | dict(outcome) | {"signal_id": signal_id}

    def outcomes(self, horizon: str | None = None) -> list[dict[str, object]]:
        return list(self._outcome_rows(horizon))

    def outcome_summaries(
        self, *, limit: int | None = None, offset: int = 0
    ) -> list[dict[str, object]]:
        """Return one user-facing record per signal without collapsing pending horizons."""
        summaries: dict[str, dict[str, object]] = {}
        excluded = {
            "horizon",
            "status",
            "forward_return",
            "maximum_favorable_excursion",
            "maximum_adverse_excursion",
            "hit_plus_1_percent",
            "hit_plus_2_percent",
            "hit_plus_3_percent",
            "hit_plus_5_percent",
            "hit_stop_first",
        }
        for row in self._outcome_rows(limit=limit, offset=offset):
            signal_id = str(row["signal_id"])
            summary = summaries.setdefault(
                signal_id, {key: value for key, value in row.items() if key not in excluded}
            )
            horizon = str(row.get("horizon", "")).lower()
            if row.get("status") == "LABEL_AVAILABLE":
                summary[f"forward_return_{horizon}"] = row.get("forward_return")
                for key in ("maximum_favorable_excursion", "maximum_adverse_excursion"):
                    value = row.get(key)
                    current = summary.get(key)
                    if isinstance(value, (int, float)) and (
                        not isinstance(current, (int, float))
                        or (key == "maximum_favorable_excursion" and value > current)
                        or (key == "maximum_adverse_excursion" and value < current)
                    ):
                        summary[key] = value
        return list(summaries.values())

    def models(self) -> list[dict[str, object]]:
        with self.session_factory() as session:
            return [dict(row.metadata_json) for row in session.scalars(select(MlModelRow)).all()]

    def predictions(self) -> list[dict[str, object]]:
        with self.session_factory() as session:
            return [
                dict(row.predictions) | {"signal_id": row.signal_id, "model_id": row.model_id}
                for row in session.scalars(select(MlPredictionRow)).all()
            ]

    def evaluations(self) -> list[dict[str, object]]:
        with self.session_factory() as session:
            return [
                dict(row.metrics) | {"model_id": row.model_id}
                for row in session.scalars(select(MlEvaluationRow)).all()
            ]

    def status(self) -> dict[str, object]:
        signals = self.signals()
        return {
            "mode": "SHADOW",
            "allow_ml_to_change_radar": False,
            "observations": len(signals),
            "fully_labeled": sum(row["lifecycle"] == "FULLY_LABELED" for row in signals),
            "pending": sum(row["lifecycle"] != "FULLY_LABELED" for row in signals),
            "checked_at": datetime.now(UTC),
        }
