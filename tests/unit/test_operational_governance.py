from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.auth.permissions import Role
from app.core.config import settings
from app.core.container import ApplicationContainer
from app.core.exceptions import ConflictError, EntityNotFoundError
from app.crud.crud_governance import InMemoryGovernanceStore
from app.domain.governance import PolicyDecision, PolicyScope
from app.main import create_app
from app.schemas.governance import OperationalEvidenceWrite
from app.services.governance_service import GovernanceService
from tests.unit.test_governance_foundation import authenticate
from tests.unit.test_release_readiness import _context, _require_readiness_control


def _evidence_values(project_id, kind, payload, **overrides):
    values = {
        "project_id": project_id,
        "environment": "pre_prod",
        "kind": kind,
        "provider": "authorized.provider",
        "external_reference": f"evidence:{kind.casefold()}-1",
        "payload": {"max_age_seconds": 3600, **payload},
        "observed_at": datetime.now(UTC),
    }
    values.update(overrides)
    return values


def _complete_evidence(project_id):
    return (
        _evidence_values(
            project_id,
            "TRACEABILITY",
            {
                "requirement_refs": ["requirement:req-1"],
                "adr_refs": ["adr:adr-1"],
                "commit_refs": ["commit:abc123"],
                "pipeline_run_refs": ["pipeline-run:run-1"],
                "artifact_refs": ["artifact:sbom-1"],
                "image_digest_refs": ["digest:sha256-1"],
                "release_refs": ["release:release-1"],
                "deployment_refs": ["deployment:deployment-1"],
            },
        ),
        _evidence_values(
            project_id,
            "SRE",
            {
                "slo_target_percent": 99.0,
                "sla_target_percent": 99.0,
                "availability_percent": 99.9,
                "monitoring_status": "AVAILABLE",
            },
        ),
        _evidence_values(project_id, "INCIDENT", {"open_incidents": 0}),
        _evidence_values(
            project_id,
            "DR",
            {
                "rpo_target_minutes": 60,
                "rto_target_minutes": 120,
                "actual_rpo_minutes": 30,
                "actual_rto_minutes": 90,
                "recovery_verified": True,
                "recovery_evidence_ref": "recovery:test-1",
            },
        ),
        _evidence_values(
            project_id,
            "FINOPS",
            {
                "budget_amount": 1000,
                "actual_cost": 750,
                "currency": "USD",
                "cost_status": "AVAILABLE",
            },
        ),
    )


def test_missing_evidence_never_passes_and_evaluation_is_shadow_only():
    service = GovernanceService(InMemoryGovernanceStore())
    organization_id, project_id, user_id = uuid4(), uuid4(), uuid4()

    snapshot = service.evaluate_operational_readiness(
        organization_id,
        user_id,
        project_id=project_id,
        environment="pre_prod",
    )

    assert snapshot.decision is PolicyDecision.UNAVAILABLE
    assert snapshot.shadow is True
    assert set(snapshot.blockers) == {
        "traceability",
        "sre",
        "incident",
        "dr",
        "finops",
    }


def test_complete_evidence_passes_with_integrity_and_immutable_ledger():
    store = InMemoryGovernanceStore()
    service = GovernanceService(store)
    organization_id, project_id, user_id = uuid4(), uuid4(), uuid4()
    records = [
        service.record_operational_evidence(organization_id, user_id, **item)
        for item in _complete_evidence(project_id)
    ]

    snapshot = service.evaluate_operational_readiness(
        organization_id,
        user_id,
        project_id=project_id,
        environment="pre_prod",
    )

    assert snapshot.decision is PolicyDecision.PASS
    assert snapshot.shadow is True
    assert snapshot.blockers == ()
    assert all(
        service.verify_operational_evidence(organization_id, item.id)
        for item in records
    )
    assert service.verify_ledger(organization_id)
    assert snapshot.version == 1
    second = service.evaluate_operational_readiness(
        organization_id,
        user_id,
        project_id=project_id,
        environment="pre_prod",
    )
    assert second.version == 2


def test_stale_unavailable_and_breached_evidence_fail_closed():
    service = GovernanceService(InMemoryGovernanceStore())
    organization_id, project_id, user_id = uuid4(), uuid4(), uuid4()
    old = datetime.now(UTC) - timedelta(hours=2)
    for values in _complete_evidence(project_id):
        if values["kind"] == "SRE":
            values = {
                **values,
                "observed_at": old,
                "payload": {**values["payload"], "max_age_seconds": 60},
            }
        if values["kind"] == "FINOPS":
            values = {
                **values,
                "payload": {**values["payload"], "actual_cost": 1200},
            }
        service.record_operational_evidence(organization_id, user_id, **values)

    snapshot = service.evaluate_operational_readiness(
        organization_id,
        user_id,
        project_id=project_id,
        environment="pre_prod",
    )

    assert snapshot.decision is PolicyDecision.FAIL
    results = {item["key"]: item for item in snapshot.control_results}
    assert results["sre"]["decision"] == "UNAVAILABLE"
    assert results["finops"]["decision"] == "FAIL"


def test_evidence_is_tenant_isolated_and_tamper_evident():
    store = InMemoryGovernanceStore()
    service = GovernanceService(store)
    organization_id, foreign_org, project_id, user_id = (
        uuid4(),
        uuid4(),
        uuid4(),
        uuid4(),
    )
    record = service.record_operational_evidence(
        organization_id,
        user_id,
        **_complete_evidence(project_id)[0],
    )

    with pytest.raises(EntityNotFoundError):
        service.get_operational_evidence(foreign_org, record.id)
    store.operational_evidence[record.id] = replace(
        record, payload={**record.payload, "requirement_refs": ["changed"]}
    )
    assert not service.verify_operational_evidence(organization_id, record.id)


def test_evidence_rejects_nested_credentials_and_oversized_lists():
    project_id = uuid4()
    values = _complete_evidence(project_id)[0]
    with pytest.raises(ValidationError, match="credentials"):
        OperationalEvidenceWrite.model_validate(
            {**values, "payload": {"nested": {"access_token": "value"}}}
        )


def test_operational_evidence_validates_immutable_subject_scope():
    context = _context(component_count=2)
    component_id = context.bundle.items[0].component_id
    values = _evidence_values(
        context.project_id,
        "TRACEABILITY",
        {"requirement_refs": ["requirement:req-1"]},
        component_id=component_id,
        release_bundle_id=context.bundle.id,
    )

    record = context.service.record_operational_evidence(
        context.organization_id, context.requester, **values
    )
    assert record.component_id == str(component_id)
    assert record.release_bundle_id == str(context.bundle.id)

    with pytest.raises(EntityNotFoundError, match="release bundle"):
        context.service.record_operational_evidence(
            context.organization_id,
            context.requester,
            **{**values, "release_bundle_id": uuid4()},
        )
    with pytest.raises(EntityNotFoundError, match="component"):
        context.service.record_operational_evidence(
            context.organization_id,
            context.requester,
            **{**values, "component_id": uuid4()},
        )


def test_operational_evidence_rejects_unverifiable_and_invalid_providers():
    service = GovernanceService(InMemoryGovernanceStore())
    values = _evidence_values(uuid4(), "SRE", {"monitoring_status": "AVAILABLE"})
    with pytest.raises(ValidationError, match="provider"):
        OperationalEvidenceWrite.model_validate(
            {**values, "provider": "Untrusted Provider"}
        )
    with pytest.raises(ConflictError, match="cannot be verified"):
        service.record_operational_evidence(
            uuid4(), uuid4(), **{**values, "component_id": uuid4()}
        )
    with pytest.raises(ValidationError, match="500"):
        OperationalEvidenceWrite.model_validate(
            {**values, "payload": {"refs": [str(item) for item in range(501)]}}
        )
    with pytest.raises(ValidationError, match="timezone"):
        OperationalEvidenceWrite.model_validate(
            {**values, "observed_at": datetime.now()}
        )


def test_mandatory_parent_operational_control_cannot_be_weakened():
    service = GovernanceService(InMemoryGovernanceStore())
    organization_id, project_id, user_id = uuid4(), uuid4(), uuid4()
    definition = service.create_definition(
        organization_id,
        user_id,
        key="operational-finops",
        name="Operational FinOps",
        description="Budget evidence requirement",
        domain="operations",
    )

    def publish(required):
        version = service.create_version(
            organization_id,
            user_id,
            definition.id,
            [
                {
                    "evidence_key": "operational.finops.required",
                    "operator": "EQUALS",
                    "expected": True,
                    "reason_code": "GOV_OPERATIONAL_FINOPS_REQUIRED",
                    "readiness_control": "finops",
                    "readiness_mandatory": required,
                }
            ],
        )
        service.validate_version(organization_id, version.id)
        return service.publish_version(organization_id, version.id)

    parent, child = publish(True), publish(False)
    service.create_assignment(
        organization_id,
        user_id,
        definition_id=definition.id,
        version_id=parent.id,
        scope=PolicyScope.ORGANIZATION,
        mandatory=True,
    )
    service.create_assignment(
        organization_id,
        user_id,
        definition_id=definition.id,
        version_id=child.id,
        scope=PolicyScope.PROJECT,
        project_id=project_id,
        mandatory=False,
    )

    snapshot = service.evaluate_operational_readiness(
        organization_id,
        user_id,
        project_id=project_id,
        environment="prod",
    )

    finops = next(item for item in snapshot.control_results if item["key"] == "finops")
    assert finops["mandatory"] is True
    assert finops["decision"] == "UNAVAILABLE"


def test_operational_snapshot_integrates_with_release_readiness_in_shadow_mode():
    context = _context(component_count=2, environment="pre_prod")
    for values in _complete_evidence(context.project_id):
        context.service.record_operational_evidence(
            context.organization_id,
            context.requester,
            **{
                **values,
                "release_bundle_id": context.bundle.id,
            },
        )
    operational = context.service.evaluate_operational_readiness(
        context.organization_id,
        context.requester,
        project_id=context.project_id,
        environment=context.environment,
        release_bundle_id=context.bundle.id,
    )
    _require_readiness_control(context, "operational")

    snapshot = context.service.evaluate_release_readiness(
        context.organization_id,
        context.requester,
        project_id=context.project_id,
        release_bundle_id=context.bundle.id,
        target_environment=context.environment,
    )

    result = next(
        item for item in snapshot.control_results if item["key"] == "operational"
    )
    assert operational.decision is PolicyDecision.PASS
    assert result["decision"] == "PASS"
    assert f"operational-readiness:{operational.id}" in result[
        "evidence_references"
    ]
    assert snapshot.shadow is True


def test_operational_api_enforces_manage_permission_and_tenant_isolation(monkeypatch):
    monkeypatch.setattr(settings, "auth_enabled", False)
    organization_id, project_id = uuid4(), uuid4()
    service = GovernanceService(InMemoryGovernanceStore())
    app = create_app(ApplicationContainer(governance=service))
    payload = _complete_evidence(project_id)[0]
    payload = OperationalEvidenceWrite.model_validate(payload).model_dump(mode="json")
    with TestClient(app) as client:
        developer = authenticate(app, organization_id, Role.DEVELOPER)
        assert (
            client.post(
                "/api/v1/governance/operational-evidence",
                headers=developer,
                json=payload,
            ).status_code
            == 403
        )
        owner = authenticate(app, organization_id, Role.ORGANIZATION_OWNER)
        created = client.post(
            "/api/v1/governance/operational-evidence",
            headers=owner,
            json=payload,
        )
        assert created.status_code == 201
        evidence_id = created.json()["id"]
        assert (
            client.get(
                f"/api/v1/governance/operational-evidence/{evidence_id}/integrity",
                headers=owner,
            ).json()["valid"]
            is True
        )
        foreign = authenticate(app, uuid4(), Role.ORGANIZATION_OWNER)
        assert (
            client.get(
                f"/api/v1/governance/operational-evidence/{evidence_id}",
                headers=foreign,
            ).status_code
            == 404
        )
