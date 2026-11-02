"""Backfill honest scanner outcomes from persisted historical step runs."""

from collections.abc import Sequence

from alembic import op

revision: str = "c3c7f901b524"
down_revision: str | None = "c2b6e8f0a413"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SCANNERS = (
    "'gitleaks','semgrep','bandit','pip_audit','npm_audit',"
    "'trivy_repository','trivy_built_image'"
)


def upgrade() -> None:
    op.execute(
        """
        INSERT INTO oltp.security_policy_versions
            (id, pipeline_id, version, definition, created_at)
        SELECT gen_random_uuid()::text, r.pipeline_id, cv.version,
               json_build_object('config_version_id', cv.id,
                                 'content_hash', cv.content_hash,
                                 'schema_version', cv.schema_version,
                                 'historical_backfill', true),
               MIN(r.created_at)
        FROM oltp.pipeline_runs r
        JOIN oltp.pipeline_config_versions cv ON cv.id = r.config_version_id
        GROUP BY r.pipeline_id, cv.id, cv.version, cv.content_hash, cv.schema_version
        ON CONFLICT (pipeline_id, version) DO NOTHING
        """
    )
    op.execute(
        f"""
        INSERT INTO oltp.security_scan_runs
            (id, run_id, pipeline_id, scanner, step_definition_id, status,
             findings_count, executed_at, duration_seconds)
        SELECT gen_random_uuid()::text, r.id, r.pipeline_id,
               CASE s.step_definition_id
                 WHEN 'gitleaks' THEN 'Gitleaks' WHEN 'semgrep' THEN 'Semgrep'
                 WHEN 'bandit' THEN 'Bandit' WHEN 'pip_audit' THEN 'pip-audit'
                 WHEN 'npm_audit' THEN 'npm-audit' ELSE 'Trivy' END,
               s.step_definition_id, s.status, 0,
               COALESCE(s.finished_at, s.started_at, r.finished_at, r.created_at),
               GREATEST(0, EXTRACT(EPOCH FROM
                 (COALESCE(s.finished_at, s.started_at, r.created_at) -
                  COALESCE(s.started_at, s.finished_at, r.created_at))))::integer
        FROM oltp.step_runs s
        JOIN oltp.stage_runs st ON st.id = s.stage_run_id
        JOIN oltp.pipeline_runs r ON r.id = st.pipeline_run_id
        WHERE s.step_definition_id IN ({_SCANNERS})
          AND s.status IN ('PASSED','FAILED')
        ON CONFLICT (run_id, step_definition_id) DO NOTHING
        """
    )
    op.execute(
        """
        INSERT INTO oltp.security_gate_outcomes
            (id, run_id, pipeline_id, policy_version_id, gate, status,
             reason, evaluated_at)
        SELECT gen_random_uuid()::text, sr.run_id, sr.pipeline_id, pv.id,
               sr.step_definition_id, sr.status,
               'Historical outcome backfilled; finding details unavailable.',
               sr.executed_at
        FROM oltp.security_scan_runs sr
        JOIN oltp.pipeline_runs r ON r.id = sr.run_id
        JOIN oltp.pipeline_config_versions cv ON cv.id = r.config_version_id
        JOIN oltp.security_policy_versions pv
          ON pv.pipeline_id = sr.pipeline_id AND pv.version = cv.version
        ON CONFLICT (run_id, gate) DO NOTHING
        """
    )


def downgrade() -> None:
    op.execute(
        "DELETE FROM oltp.security_gate_outcomes WHERE reason = "
        "'Historical outcome backfilled; finding details unavailable.'"
    )
