"""extraction attempts and rejected fields

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-15 18:43:38.154304

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002"
down_revision: str | Sequence[str] | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "rfq_extractions",
        sa.Column(
            "rejected_fields",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
    )
    op.add_column(
        "rfq_extractions", sa.Column("attempts", sa.Integer(), server_default="1", nullable=False)
    )
    op.create_check_constraint(
        op.f("ck_rfq_extractions_attempts_positive"), "rfq_extractions", "attempts >= 1"
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("ck_rfq_extractions_attempts_positive"), "rfq_extractions", type_="check"
    )
    op.drop_column("rfq_extractions", "attempts")
    op.drop_column("rfq_extractions", "rejected_fields")
