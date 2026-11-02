"""Enforce append-only security remediation audit records."""

from collections.abc import Sequence

from alembic import op

revision: str = "c2b6e8f0a413"
down_revision: str | None = "c1a5d7e9f302"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE FUNCTION oltp.reject_security_audit_mutation() RETURNS trigger
        LANGUAGE plpgsql AS $$ BEGIN
          RAISE EXCEPTION 'security audit records are append-only';
        END $$;
        CREATE TRIGGER security_audit_append_only
        BEFORE UPDATE OR DELETE ON oltp.security_finding_audit_events
        FOR EACH ROW EXECUTE FUNCTION oltp.reject_security_audit_mutation();
        """
    )


def downgrade() -> None:
    op.execute(
        "DROP TRIGGER IF EXISTS security_audit_append_only "
        "ON oltp.security_finding_audit_events"
    )
    op.execute("DROP FUNCTION IF EXISTS oltp.reject_security_audit_mutation()")
