"""approval callback and quotation outcomes

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-16 08:24:53.066975

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | Sequence[str] | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


BEFORE = ("draft", "pending_approval", "approved", "rejected", "sent", "expired")
AFTER = (*BEFORE, "accepted", "declined")


def set_quotation_statuses(statuses: tuple[str, ...]) -> None:
    # Autogenerate does not see changes to enumerated values, which are CHECK constraints.
    values = ", ".join(f"'{status}'" for status in statuses)
    op.drop_constraint(op.f("ck_quotations_status"), "quotations", type_="check")
    op.create_check_constraint(op.f("ck_quotations_status"), "quotations", f"status IN ({values})")


def upgrade() -> None:
    op.add_column("approvals", sa.Column("callback_url", sa.Text(), nullable=True))
    set_quotation_statuses(AFTER)


def downgrade() -> None:
    op.execute("UPDATE quotations SET status = 'sent' WHERE status IN ('accepted', 'declined')")
    set_quotation_statuses(BEFORE)
    op.drop_column("approvals", "callback_url")
