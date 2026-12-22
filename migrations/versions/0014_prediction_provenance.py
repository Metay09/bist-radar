"""prediction provenance and leakage-safe as-of fields

Revision ID: 0014
Revises: 0013
"""

import sqlalchemy as sa
from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("ml_predictions", sa.Column("as_of", sa.DateTime(timezone=True)))
    op.add_column(
        "ml_predictions", sa.Column("training_cutoff", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column("ml_predictions", sa.Column("prediction_kind", sa.String(24)))
    # Historical rows cannot prove that they were available before outcomes. Fail
    # closed and classify them as legacy backfills instead of inferring provenance.
    op.execute("UPDATE ml_predictions SET as_of = created_at, prediction_kind = 'LEGACY_BACKFILL'")
    op.alter_column("ml_predictions", "as_of", nullable=False)
    op.alter_column("ml_predictions", "prediction_kind", nullable=False)
    op.create_index("ix_ml_predictions_as_of", "ml_predictions", ["as_of"])
    op.create_index("ix_ml_predictions_training_cutoff", "ml_predictions", ["training_cutoff"])
    op.create_index("ix_ml_predictions_prediction_kind", "ml_predictions", ["prediction_kind"])


def downgrade() -> None:
    op.drop_index("ix_ml_predictions_prediction_kind", table_name="ml_predictions")
    op.drop_index("ix_ml_predictions_training_cutoff", table_name="ml_predictions")
    op.drop_index("ix_ml_predictions_as_of", table_name="ml_predictions")
    op.drop_column("ml_predictions", "prediction_kind")
    op.drop_column("ml_predictions", "training_cutoff")
    op.drop_column("ml_predictions", "as_of")
