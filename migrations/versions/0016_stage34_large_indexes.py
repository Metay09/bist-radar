"""non-blocking indexes for growing production tables

Revision ID: 0016
Revises: 0015
"""

from alembic import op

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


INDEXES = (
    ("ix_ml_prediction_kind_as_of", "ml_predictions", "prediction_kind, as_of"),
    ("ix_market_bars_timeframe_timestamp", "market_bars", "timeframe, timestamp"),
)


def upgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        with op.get_context().autocommit_block():
            for name, table, columns in INDEXES:
                op.execute(f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {name} ON {table} ({columns})")
        return
    for name, table, columns in INDEXES:
        op.create_index(name, table, [value.strip() for value in columns.split(",")])


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        with op.get_context().autocommit_block():
            for name, _, _ in reversed(INDEXES):
                op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")
        return
    for name, table, _ in reversed(INDEXES):
        op.drop_index(name, table_name=table)
