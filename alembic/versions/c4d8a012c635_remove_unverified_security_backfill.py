"""Remove historical scanner outcomes that lack durable report evidence."""

from collections.abc import Sequence

from alembic import op

revision: str = "c4d8a012c635"
down_revision: str | None = "c3c7f901b524"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_REASON = "Historical outcome backfilled; finding details unavailable."


def upgrade() -> None:
    op.execute(
        f"""
        DELETE FROM oltp.security_scan_runs scan
        USING oltp.security_gate_outcomes gate
        WHERE gate.run_id = scan.run_id
          AND gate.gate = scan.step_definition_id
          AND gate.reason = '{_REASON}'
        """
    )
    op.execute(
        f"DELETE FROM oltp.security_gate_outcomes WHERE reason = '{_REASON}'"
    )
    op.execute(
        """
        DELETE FROM oltp.security_policy_versions policy
        WHERE policy.definition ->> 'historical_backfill' = 'true'
          AND NOT EXISTS (
            SELECT 1 FROM oltp.security_gate_outcomes gate
            WHERE gate.policy_version_id = policy.id
          )
        """
    )


def downgrade() -> None:
    pass
