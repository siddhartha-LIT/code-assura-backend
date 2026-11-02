from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

from app.services.dora_metrics_service import DoraMetricsService


def deployment(status: str, created_at: datetime, bundle_id):
    return SimpleNamespace(
        id=uuid4(),
        bundle_id=bundle_id,
        environment=SimpleNamespace(value="dev"),
        status=SimpleNamespace(value=status),
        component_ids=(uuid4(),),
        created_at=created_at,
        updated_at=created_at + timedelta(minutes=10),
    )


def test_dora_metrics_are_derived_from_real_delivery_evidence() -> None:
    organization_id, project_id, bundle_id, release_id = (
        uuid4(), uuid4(), uuid4(), uuid4()
    )
    now = datetime.now(UTC)
    failed = deployment("FAILED", now - timedelta(days=3), bundle_id)
    succeeded = deployment("SUCCEEDED", now - timedelta(days=2), bundle_id)
    simulated = deployment("SIMULATED", now - timedelta(days=1), bundle_id)
    projects, delivery, releases, runs = Mock(), Mock(), Mock(), Mock()
    projects.get_for_organization.return_value = SimpleNamespace(
        id=project_id, name="QAOPS"
    )
    delivery.list_deployments.return_value = (failed, succeeded, simulated)
    delivery.list_bundles.return_value = (
        SimpleNamespace(
            id=bundle_id,
            items=(SimpleNamespace(release_id=release_id, image_digest="a" * 64),),
        ),
    )
    releases.get.return_value = SimpleNamespace(run_id=uuid4())
    runs.get.return_value = SimpleNamespace(
        commit_timestamp=succeeded.updated_at - timedelta(hours=12)
    )

    result = DoraMetricsService(projects, delivery, releases, runs).metrics(
        organization_id, project_id, "dev", 30
    )

    assert result["metrics"]["deployment_frequency"]["sample_size"] == 1
    assert result["metrics"]["lead_time_for_changes"]["value"] == 12
    assert result["metrics"]["change_failure_rate"]["value"] == 50
    assert result["metrics"]["mean_time_to_restore"]["available"] is True
    assert result["evidence"]["simulated_deployments_excluded"] == 1


def test_missing_commit_and_incident_evidence_is_not_fabricated() -> None:
    project_id, bundle_id = uuid4(), uuid4()
    projects, delivery, releases, runs = Mock(), Mock(), Mock(), Mock()
    projects.get_for_organization.return_value = SimpleNamespace(
        id=project_id, name="QAOPS"
    )
    delivery.list_deployments.return_value = (
        deployment("SUCCEEDED", datetime.now(UTC), bundle_id),
    )
    delivery.list_bundles.return_value = ()

    result = DoraMetricsService(projects, delivery, releases, runs).metrics(
        uuid4(), project_id
    )

    assert result["metrics"]["lead_time_for_changes"]["value"] is None
    assert result["metrics"]["mean_time_to_restore"]["value"] is None
