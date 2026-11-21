"""approval guard triggers

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-15 19:26:53.987028

"""

from collections.abc import Sequence

from alembic import op

revision: str = "0003"
down_revision: str | Sequence[str] | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # The application checks these rules too. The triggers make them hold even if
    # a future code path, or someone with database access, skips that check.
    op.execute(
        """
        CREATE FUNCTION require_granted_approval() RETURNS trigger AS $$
        BEGIN
            IF NEW.approval_id IS NOT NULL AND NOT EXISTS (
                SELECT 1 FROM approvals
                WHERE id = NEW.approval_id AND status IN ('approved', 'edited')
            ) THEN
                RAISE EXCEPTION 'approval % has not been granted; the message cannot be recorded',
                    NEW.approval_id
                    USING ERRCODE = 'check_violation',
                          CONSTRAINT = 'outbound_messages_require_granted_approval';
            END IF;
            RETURN NEW;
        END
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        """
        CREATE TRIGGER outbound_messages_require_granted_approval
        BEFORE INSERT OR UPDATE ON outbound_messages
        FOR EACH ROW EXECUTE FUNCTION require_granted_approval()
        """
    )
    op.execute(
        """
        CREATE FUNCTION forbid_changing_decided_approval() RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION 'approval % was already decided and cannot be changed', OLD.id
                USING ERRCODE = 'check_violation',
                      CONSTRAINT = 'approvals_decision_is_final';
        END
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        """
        CREATE TRIGGER approvals_decision_is_final
        BEFORE UPDATE OR DELETE ON approvals
        FOR EACH ROW WHEN (OLD.status <> 'pending')
        EXECUTE FUNCTION forbid_changing_decided_approval()
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER approvals_decision_is_final ON approvals")
    op.execute("DROP FUNCTION forbid_changing_decided_approval()")
    op.execute("DROP TRIGGER outbound_messages_require_granted_approval ON outbound_messages")
    op.execute("DROP FUNCTION require_granted_approval()")
