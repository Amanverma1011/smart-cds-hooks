"""Creates the feedback table.

Created On 29 December 2026
"""

import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None


def upgrade() -> None:
    op.create_table(
        "feedback",
        sa.Column("card", sa.String(100), primary_key=True),
        sa.Column("outcome_at", sa.DateTime(timezone=True), primary_key=True),
        sa.Column("service", sa.String(100), nullable=False),
        sa.Column("outcome", sa.String(20), nullable=False),
        sa.Column("override_code", sa.String(100)),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_feedback_service", "feedback", ["service"])


def downgrade() -> None:
    op.drop_table("feedback")
