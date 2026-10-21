"""PostgreSQL-only proof that tenant/resource constraints survive direct writes.

Run only against an isolated restored database after migration 7f6a3c2e9d14:
ORVION_INTEGRITY_TEST_DATABASE_URL=postgresql://... pytest -q this-file
"""

from __future__ import annotations

import os
from uuid import uuid4

import psycopg
import pytest

DATABASE_URL = os.getenv("ORVION_INTEGRITY_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not DATABASE_URL, reason="isolated PostgreSQL URL was not supplied"
)


def _must_reject(cursor: psycopg.Cursor, statement: str, params: tuple) -> None:
    cursor.execute("SAVEPOINT expected_integrity_error")
    try:
        with pytest.raises(psycopg.IntegrityError):
            cursor.execute(statement, params)
    finally:
        cursor.execute("ROLLBACK TO SAVEPOINT expected_integrity_error")
        cursor.execute("RELEASE SAVEPOINT expected_integrity_error")


def test_direct_sql_enforces_tenant_and_resource_chains() -> None:
    assert DATABASE_URL is not None
    with psycopg.connect(DATABASE_URL) as connection:
        cursor = connection.cursor()
        cursor.execute(
            """
            SELECT m.organization_id, m.user_id
              FROM identity.organization_memberships m
             WHERE m.status = 'active'
             ORDER BY m.created_at
             LIMIT 1
            """
        )
        organization_id, user_id = cursor.fetchone()
        cursor.execute(
            """
            SELECT r.id, r.pipeline_id, p.project_id, r.config_version_id,
                   r.repository_id
              FROM oltp.pipeline_runs r
              JOIN oltp.pipelines p ON p.id = r.pipeline_id
             WHERE r.repository_id IS NOT NULL
               AND r.config_version_id IS NOT NULL
             ORDER BY p.project_id, r.created_at
            """
        )
        chains = cursor.fetchall()
        first = chains[0]
        second = next(row for row in chains if row[2] != first[2])
        run_id, pipeline_id, project_id, config_id, repository_id = first
        other_run_id, other_pipeline_id, other_project_id, _, _ = second

        # All setup and assertions are rolled back on exit; no fixture rows persist.
        cursor.execute(
            "UPDATE oltp.projects SET organization_id = %s WHERE id IN (%s, %s)",
            (organization_id, project_id, other_project_id),
        )
        source_commit = "a" * 40
        cursor.execute(
            """
            UPDATE oltp.pipeline_runs
               SET status = 'passed', source_commit = %s
             WHERE id = %s
            """,
            (source_commit, run_id),
        )

        other_organization_id = uuid4()
        cursor.execute(
            """
            INSERT INTO identity.organizations (id, slug, display_name)
            VALUES (%s,%s,%s)
            """,
            (other_organization_id, f"integrity-{other_organization_id.hex}", "Test"),
        )
        azure_id = uuid4()
        cursor.execute(
            """
            INSERT INTO integrations.azure_connections
              (id, organization_id, name, tenant_id, authentication_method,
               status, created_by_user_id)
            VALUES (%s,%s,%s,%s,'azure_cli','connected',%s)
            """,
            (azure_id, organization_id, f"test-{azure_id}", str(uuid4()), user_id),
        )
        target_id = uuid4()
        registry_id = f"/subscriptions/test/registries/{uuid4()}"
        cursor.execute(
            """
            INSERT INTO integrations.deployment_targets
              (id, organization_id, project_id, pipeline_id, azure_connection_id,
               subscription_id, resource_group, acr_resource_id,
               container_app_environment_resource_id, container_app_resource_id,
               environment, created_by_user_id, validated_at)
            VALUES (%s,%s,%s,%s,%s,'subscription','rg',%s,'cae','ca','dev',%s,now())
            """,
            (
                target_id,
                organization_id,
                project_id,
                pipeline_id,
                azure_id,
                registry_id,
                user_id,
            ),
        )

        job_id = uuid4()
        insert_job = """
            INSERT INTO oltp.execution_jobs
              (id, organization_id, project_id, pipeline_id, run_id, status,
               attempt, max_attempts, available_at, created_at, updated_at)
            VALUES (%s,%s,%s,%s,%s,'queued',0,3,now(),now(),now())
        """
        cursor.execute(
            insert_job,
            (job_id, organization_id, project_id, pipeline_id, run_id),
        )
        cursor.execute(
            """
            INSERT INTO oltp.execution_events
              (id, organization_id, job_id, run_id, event_type,
               sanitized_payload, occurred_at)
            VALUES (%s,%s,%s,%s,'queued','{}',now())
            """,
            (uuid4(), organization_id, job_id, run_id),
        )
        _must_reject(
            cursor,
            """
            INSERT INTO oltp.execution_events
              (id, organization_id, job_id, run_id, event_type,
               sanitized_payload, occurred_at)
            VALUES (%s,%s,%s,%s,'queued','{}',now())
            """,
            (uuid4(), other_organization_id, job_id, run_id),
        )
        _must_reject(
            cursor,
            insert_job,
            (uuid4(), other_organization_id, project_id, pipeline_id, other_run_id),
        )
        _must_reject(
            cursor,
            insert_job,
            (uuid4(), organization_id, project_id, other_pipeline_id, other_run_id),
        )
        _must_reject(
            cursor,
            "UPDATE oltp.execution_jobs SET organization_id=%s WHERE id=%s",
            (other_organization_id, job_id),
        )

        release_id = uuid4()
        digest = "b" * 64
        image_reference = f"example.azurecr.io/app@sha256:{digest}"
        insert_release = """
            INSERT INTO oltp.releases
              (id, organization_id, project_id, pipeline_id, run_id,
               pipeline_config_version_id, repository_id, source_commit,
               source_run_status, deployment_target_id, azure_connection_id,
               registry_resource_id, image_reference, image_digest, status,
               created_by_user_id, idempotency_key_hash, created_at)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'passed',%s,%s,%s,%s,%s,
                    'ready',%s,%s,now())
        """
        valid_release = (
            release_id,
            organization_id,
            project_id,
            pipeline_id,
            run_id,
            config_id,
            repository_id,
            source_commit,
            target_id,
            azure_id,
            registry_id,
            image_reference,
            digest,
            user_id,
            "c" * 64,
        )
        cursor.execute(insert_release, valid_release)
        cursor.execute(
            """
            INSERT INTO oltp.release_artifacts
              (id, release_id, kind, reference, digest_algorithm, digest,
               sanitized_metadata, created_at)
            VALUES (%s,%s,'image',%s,'sha256',%s,'{}',now())
            """,
            (uuid4(), release_id, image_reference, digest),
        )
        bad_tenant = list(valid_release)
        bad_tenant[0], bad_tenant[1], bad_tenant[-1] = (
            uuid4(),
            other_organization_id,
            "d" * 64,
        )
        _must_reject(cursor, insert_release, tuple(bad_tenant))
        bad_pipeline = list(valid_release)
        bad_pipeline[0], bad_pipeline[3], bad_pipeline[-1] = (
            uuid4(),
            other_pipeline_id,
            "e" * 64,
        )
        _must_reject(cursor, insert_release, tuple(bad_pipeline))
        bad_run = list(valid_release)
        bad_run[0], bad_run[4], bad_run[-1] = uuid4(), other_run_id, "f" * 64
        _must_reject(cursor, insert_release, tuple(bad_run))
        bad_registry = list(valid_release)
        bad_registry[0], bad_registry[10], bad_registry[-1] = (
            uuid4(),
            f"/subscriptions/test/registries/{uuid4()}",
            "1" * 64,
        )
        _must_reject(cursor, insert_release, tuple(bad_registry))
        _must_reject(
            cursor,
            """
            INSERT INTO oltp.release_artifacts
              (id, release_id, kind, reference, digest_algorithm, digest,
               sanitized_metadata, created_at)
            VALUES (%s,%s,'image',%s,'sha256',%s,'{}',now())
            """,
            (uuid4(), release_id, image_reference, "f" * 64),
        )
        _must_reject(
            cursor,
            "UPDATE oltp.pipeline_runs SET status='failed' WHERE id=%s",
            (run_id,),
        )
        connection.rollback()
