"""stage 3-4 observability, archival readiness and paper provenance

Revision ID: 0015
Revises: 0014
"""

import sqlalchemy as sa
from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def _json() -> sa.types.TypeEngine[object]:
    return sa.JSON()


def upgrade() -> None:
    op.create_table(
        "paper_execution_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("execution_id", sa.String(80), nullable=False),
        sa.Column("signal_id", sa.String(120), nullable=False),
        sa.Column("symbol", sa.String(16), nullable=False),
        sa.Column("source", sa.String(32), nullable=False),
        sa.Column("policy_version", sa.String(48), nullable=False),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("eligible_bar", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(30), nullable=False),
        sa.Column("provenance", _json(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("execution_id"),
    )
    for name, column in (
        ("ix_paper_execution_events_execution_id", "execution_id"),
        ("ix_paper_execution_events_signal_id", "signal_id"),
        ("ix_paper_execution_events_symbol", "symbol"),
        ("ix_paper_execution_events_source", "source"),
        ("ix_paper_execution_events_status", "status"),
        ("ix_paper_execution_events_created_at", "created_at"),
    ):
        op.create_index(name, "paper_execution_events", [column])
    op.create_table(
        "early_detection_events",
        sa.Column("event_id", sa.String(120), primary_key=True),
        sa.Column("symbol", sa.String(16), nullable=False),
        sa.Column("threshold_percent", sa.Float(), nullable=False),
        sa.Column("market_event_timestamp", sa.DateTime(timezone=True), nullable=False),
        sa.Column("bar_close", sa.DateTime(timezone=True), nullable=False),
        sa.Column("provider_available_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("persisted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("first_radar_signal_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("classification", sa.String(32), nullable=False),
        sa.Column("provenance", _json(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_early_detection_events_symbol", "early_detection_events", ["symbol"])
    op.create_index(
        "ix_early_detection_events_market_event_timestamp",
        "early_detection_events",
        ["market_event_timestamp"],
    )
    op.create_index(
        "ix_early_detection_events_classification",
        "early_detection_events",
        ["classification"],
    )
    op.create_table(
        "storage_policy_runs",
        sa.Column("run_id", sa.String(80), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("policy_version", sa.String(40), nullable=False),
        sa.Column("destructive", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("metrics", _json(), nullable=False),
    )
    op.create_index("ix_storage_policy_runs_created_at", "storage_policy_runs", ["created_at"])


def downgrade() -> None:
    op.drop_table("storage_policy_runs")
    op.drop_table("early_detection_events")
    op.drop_table("paper_execution_events")
