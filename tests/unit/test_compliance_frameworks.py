from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.auth.permissions import Role
from app.core.config import settings
from app.core.container import ApplicationContainer
from app.core.exceptions import EntityNotFoundError
from app.crud.crud_governance import InMemoryGovernanceStore
from app.crud.memory import InMemoryProjectRepository
from app.main import create_app
from app.services.governance_service import GovernanceService
from app.services.project_service import ProjectService
from tests.unit.test_governance_foundation import RULE, authenticate


def test_catalog_selection_coverage_and_tenant_isolation(monkeypatch):
    monkeypatch.setattr(settings, "auth_enabled", False)
    organization_id = uuid4()
    service = GovernanceService(InMemoryGovernanceStore())
    app = create_app(ApplicationContainer(governance=service))

    with TestClient(app) as client:
        owner = authenticate(app, organization_id, Role.ORGANIZATION_OWNER)
        catalog = client.get("/api/v1/governance/frameworks/catalog", headers=owner)
        assert catalog.status_code == 200
        assert {item["key"] for item in catalog.json()["items"]} == {
            "HIPAA",
            "SOC2",
            "ISO27001",
            "GDPR",
            "PCIDSS",
            "NISTCSF",
            "DORA",
        }

        definition = client.post(
            "/api/v1/governance/policies",
            headers=owner,
            json={
                "key": "security.baseline",
                "name": "Security baseline",
                "domain": "security",
            },
        ).json()
        version = client.post(
            f"/api/v1/governance/policies/{definition['id']}/versions",
            headers=owner,
            json={"rules": [RULE]},
        ).json()
        client.post(
            f"/api/v1/governance/versions/{version['id']}/validate", headers=owner
        )
        client.post(
            f"/api/v1/governance/versions/{version['id']}/publish",
            headers=owner,
            json={},
        )
        client.post(
            "/api/v1/governance/assignments",
            headers=owner,
            json={
                "definition_id": definition["id"],
                "version_id": version["id"],
                "scope": "ORGANIZATION",
            },
        )

        selected = client.post(
            "/api/v1/governance/frameworks/selections",
            headers=owner,
            json={
                "framework_key": "NISTCSF",
                "scope": "ORGANIZATION",
                "policy_keys": [
                    "security.baseline",
                    "supply-chain.sbom",
                    "supply-chain.license",
                    "architecture.approved",
                    "operations.readiness",
                ],
            },
        )
        assert selected.status_code == 201
        assert selected.json()["enforcement_mode"] == "SHADOW"
        assert (
            client.post(
                "/api/v1/governance/frameworks/selections",
                headers=owner,
                json={
                    "framework_key": "NISTCSF",
                    "scope": "ORGANIZATION",
                    "policy_keys": ["security.baseline"],
                },
            ).status_code
            == 409
        )

        coverage = client.get(
            f"/api/v1/governance/frameworks/selections/{selected.json()['id']}/coverage",
            headers=owner,
        )
        assert coverage.status_code == 200
        assert coverage.json()["coverage_percent"] == 20
        assert coverage.json()["covered_controls"] == 1
        assert any(
            item["status"] == "MISSING" for item in coverage.json()["controls"]
        )
        assert all(
            item["evidence_status"] == "UNAVAILABLE"
            for item in coverage.json()["controls"]
        )
        ledger = client.get("/api/v1/governance/ledger", headers=owner).json()
        assert any(
            item["event_type"] == "FRAMEWORK_SHADOW_CONFIGURED"
            and item["subject_id"] == selected.json()["id"]
            for item in ledger
        )

        foreign = authenticate(app, uuid4(), Role.ORGANIZATION_OWNER)
        assert (
            client.get(
                "/api/v1/governance/frameworks/selections", headers=foreign
            ).json()
            == []
        )
        assert (
            client.get(
                f"/api/v1/governance/frameworks/selections/{selected.json()['id']}/coverage",
                headers=foreign,
            ).status_code
            == 404
        )


def test_framework_coverage_rejects_cross_scope_evidence(monkeypatch):
    monkeypatch.setattr(settings, "auth_enabled", False)
    organization_id = uuid4()
    project_id = uuid4()
    other_project_id = uuid4()
    service = GovernanceService(InMemoryGovernanceStore())
    app = create_app(ApplicationContainer(governance=service))

    with TestClient(app) as client:
        owner = authenticate(app, organization_id, Role.ORGANIZATION_OWNER)
        definition = client.post(
            "/api/v1/governance/policies",
            headers=owner,
            json={
                "key": "security.baseline",
                "name": "Security baseline",
                "domain": "security",
            },
        ).json()
        version = client.post(
            f"/api/v1/governance/policies/{definition['id']}/versions",
            headers=owner,
            json={"rules": [RULE]},
        ).json()
        client.post(
            f"/api/v1/governance/versions/{version['id']}/validate", headers=owner
        )
        client.post(
            f"/api/v1/governance/versions/{version['id']}/publish",
            headers=owner,
            json={},
        )
        client.post(
            "/api/v1/governance/assignments",
            headers=owner,
            json={
                "definition_id": definition["id"],
                "version_id": version["id"],
                "scope": "ORGANIZATION",
            },
        )
        evaluation = client.post(
            "/api/v1/governance/evaluations",
            headers=owner,
            json={
                "subject_type": "pipeline_run",
                "subject_id": "run-other-project",
                "project_id": str(other_project_id),
                "evidence": {"security.status": "PASSED"},
                "evidence_references": ["pipeline-run:run-other-project"],
            },
        )
        assert evaluation.status_code == 201
        selected = client.post(
            "/api/v1/governance/frameworks/selections",
            headers=owner,
            json={
                "framework_key": "NISTCSF",
                "scope": "PROJECT",
                "project_id": str(project_id),
                "policy_keys": ["security.baseline"],
            },
        ).json()

        coverage = client.get(
            f"/api/v1/governance/frameworks/selections/{selected['id']}/coverage",
            headers=owner,
        ).json()
        security = next(
            item
            for item in coverage["controls"]
            if item["policy_key"] == "security.baseline"
        )
        assert security["status"] == "COVERED"
        assert security["evidence_status"] == "UNAVAILABLE"
        assert security["evidence_references"] == []


def test_framework_project_scope_is_tenant_validated():
    organization_id = uuid4()
    foreign_organization_id = uuid4()
    projects = ProjectService(InMemoryProjectRepository())
    project = projects.create_for_organization(organization_id, "owned-project")
    service = GovernanceService(InMemoryGovernanceStore(), projects=projects)

    with pytest.raises(EntityNotFoundError):
        service.create_framework_selection(
            foreign_organization_id,
            uuid4(),
            framework_key="NISTCSF",
            scope="PROJECT",
            project_id=project.id,
            policy_keys=["security.baseline"],
        )


def test_framework_coverage_requires_current_assignment_and_evidence_references():
    organization_id = uuid4()
    user_id = uuid4()
    store = InMemoryGovernanceStore()
    service = GovernanceService(store)
    definition = service.create_definition(
        organization_id,
        user_id,
        key="security.baseline",
        name="Security baseline",
        domain="security",
    )
    version = service.create_version(
        organization_id, user_id, definition.id, [RULE]
    )
    service.validate_version(organization_id, version.id, user_id)
    version = service.publish_version(
        organization_id, version.id, user_id=user_id
    )
    assignment = service.create_assignment(
        organization_id,
        user_id,
        definition_id=definition.id,
        version_id=version.id,
        scope="ORGANIZATION",
    )
    selection = service.create_framework_selection(
        organization_id,
        user_id,
        framework_key="NISTCSF",
        scope="ORGANIZATION",
        policy_keys=["security.baseline"],
    )
    service.evaluate(
        organization_id,
        user_id,
        subject_type="pipeline_run",
        subject_id="run-without-provenance",
        evidence={"security.status": "PASSED"},
    )

    coverage = service.framework_coverage(organization_id, selection.id)
    security = next(
        item
        for item in coverage["controls"]
        if item["policy_key"] == "security.baseline"
    )
    assert security["status"] == "COVERED"
    assert security["published_version_id"] == version.id
    assert security["assignment_ids"] == [assignment.id]
    assert security["evidence_status"] == "UNAVAILABLE"

    service.retire_version(organization_id, version.id, user_id)
    coverage = service.framework_coverage(organization_id, selection.id)
    security = next(
        item
        for item in coverage["controls"]
        if item["policy_key"] == "security.baseline"
    )
    assert security["status"] == "PARTIAL"
    assert security["assignment_ids"] == []
    assert security["evidence_status"] == "UNAVAILABLE"
