from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.auth.models import ActorType, AuthenticatedPrincipal
from app.auth.permissions import Role
from app.auth.sessions import SessionRecord, digest_csrf_token, digest_session_token
from app.core.config import settings
from app.core.container import ApplicationContainer
from app.core.exceptions import ConflictError, EntityNotFoundError
from app.crud.crud_governance import InMemoryGovernanceStore
from app.domain.governance import PolicyDecision, PolicyLifecycle, PolicyScope
from app.main import create_app
from app.schemas.governance import GovernanceRuleWrite, PolicyEvaluationWrite
from app.services.governance_adapters import (
    CDEvidenceAdapter,
    PerformanceEvidenceAdapter,
    PipelineEvidenceAdapter,
    SecurityEvidenceAdapter,
)
from app.services.governance_service import GovernanceService

RULE = {
    "evidence_key": "security.status",
    "operator": "EQUALS",
    "expected": "PASSED",
    "failure_result": "FAIL",
    "missing_result": "UNAVAILABLE",
    "reason_code": "GOV_SECURITY_GATE_FAILED",
}


def published(service, organization_id, user_id, key):
    definition = service.create_definition(
        organization_id,
        user_id,
        key=key,
        name=key,
        description="",
        domain="security",
    )
    version = service.create_version(organization_id, user_id, definition.id, [RULE])
    service.validate_version(organization_id, version.id)
    version = service.publish_version(organization_id, version.id)
    return definition, version


def test_lifecycle_is_controlled_and_versions_are_immutable():
    service = GovernanceService(InMemoryGovernanceStore())
    organization_id, user_id = uuid4(), uuid4()
    definition, version = published(service, organization_id, user_id, "security.gate")
    assert version.lifecycle is PolicyLifecycle.PUBLISHED
    assert (
        service.list_versions(organization_id, definition.id)[0].rules[0][
            "evidence_key"
        ]
        == "security.status"
    )
    with pytest.raises(ConflictError):
        service.validate_version(organization_id, version.id)
    second = service.create_version(organization_id, user_id, definition.id, [RULE])
    assert second.version == 2
    assert second.id != version.id


def test_policy_lifecycle_and_evaluation_are_recorded_in_immutable_ledger():
    service = GovernanceService(InMemoryGovernanceStore())
    organization_id, user_id = uuid4(), uuid4()
    definition = service.create_definition(
        organization_id,
        user_id,
        key="security.ledgered",
        name="Ledgered security policy",
        description="",
        domain="security",
    )
    version = service.create_version(
        organization_id, user_id, definition.id, [RULE]
    )
    version = service.validate_version(organization_id, version.id, user_id)
    version = service.publish_version(
        organization_id, version.id, user_id=user_id
    )
    assignment = service.create_assignment(
        organization_id,
        user_id,
        definition_id=definition.id,
        version_id=version.id,
        scope=PolicyScope.ORGANIZATION,
        mandatory=True,
    )
    evaluation = service.evaluate(
        organization_id,
        user_id,
        subject_type="release",
        subject_id="release-1",
        evidence={"security.status": "PASSED"},
        evidence_references=["artifact:security-1"],
    )

    events = service.list_ledger(organization_id)
    assert [event.event_type for event in events] == [
        "POLICY_DEFINITION_CREATED",
        "POLICY_VERSION_CREATED",
        "POLICY_VERSION_VALIDATED",
        "POLICY_VERSION_PUBLISHED",
        "POLICY_ASSIGNMENT_CREATED",
        "POLICY_EVALUATED",
    ]
    assert events[-1].subject_id == str(evaluation.id)
    assert events[-1].evidence_references == ("artifact:security-1",)
    assert events[-2].policy_hash == version.content_hash
    assert assignment.enforcement_mode.value == "SHADOW"
    assert service.verify_ledger(organization_id) is True


def test_resolution_is_deterministic_and_mandatory_parent_cannot_be_weakened():
    service = GovernanceService(InMemoryGovernanceStore())
    organization_id, user_id, project_id = uuid4(), uuid4(), uuid4()
    definition, version = published(service, organization_id, user_id, "security.gate")
    parent = service.create_assignment(
        organization_id,
        user_id,
        definition_id=definition.id,
        version_id=version.id,
        scope=PolicyScope.ORGANIZATION,
        mandatory=True,
    )
    child = service.create_assignment(
        organization_id,
        user_id,
        definition_id=definition.id,
        version_id=version.id,
        scope=PolicyScope.PROJECT,
        project_id=project_id,
        mandatory=False,
    )
    first = service.resolve(organization_id, project_id=project_id)
    second = service.resolve(organization_id, project_id=project_id)
    assert first.identity_hash == second.identity_hash
    assert {item.id for item in first.assignments} == {parent.id, child.id}


def test_shadow_mode_and_active_missing_evidence_fail_closed():
    service = GovernanceService(InMemoryGovernanceStore())
    organization_id, user_id = uuid4(), uuid4()
    definition, version = published(service, organization_id, user_id, "security.gate")
    assignment = service.create_assignment(
        organization_id,
        user_id,
        definition_id=definition.id,
        version_id=version.id,
        scope=PolicyScope.ORGANIZATION,
        mandatory=True,
    )
    shadow = service.evaluate(
        organization_id,
        user_id,
        subject_type="pipeline_run",
        subject_id="run-1",
        evidence={},
        evidence_references=["pipeline-run:run-1"],
    )
    assert shadow.decision is PolicyDecision.UNAVAILABLE
    assert shadow.enforced_decision is None
    service.activate_assignment(organization_id, assignment.id, user_id)
    active = service.evaluate(
        organization_id,
        user_id,
        subject_type="pipeline_run",
        subject_id="run-2",
        evidence={},
    )
    assert active.enforced_decision is PolicyDecision.UNAVAILABLE
    assert active.decision is not PolicyDecision.PASS


def test_invalid_rule_and_cross_tenant_access_fail_closed():
    with pytest.raises(ValidationError):
        GovernanceRuleWrite.model_validate(
            {**RULE, "evidence_key": "__import__('os').system('x')"}
        )
    service = GovernanceService(InMemoryGovernanceStore())
    definition, _ = published(service, uuid4(), uuid4(), "security.gate")
    with pytest.raises(EntityNotFoundError):
        service.list_versions(uuid4(), definition.id)


def test_typed_evaluation_and_evidence_references_fail_closed():
    numeric_rule = {**RULE, "expected": 1}
    assert (
        GovernanceService._evaluate_rule(numeric_rule, {"security.status": True})
        is PolicyDecision.UNAVAILABLE
    )
    with pytest.raises(ValidationError):
        PolicyEvaluationWrite.model_validate(
            {
                "subject_type": "pipeline_run",
                "subject_id": "run-1",
                "evidence_references": ["https://host/report?token=secret"],
            }
        )


def test_native_evidence_adapters_reference_existing_records_only():
    assert SecurityEvidenceAdapter().collect(
        {"status": "PASSED", "critical_findings": 0, "report_uri": "artifact:1"}
    ).references == ("artifact:1",)
    assert PipelineEvidenceAdapter().collect({"id": "run-1"}).references == (
        "pipeline-run:run-1",
    )
    assert PerformanceEvidenceAdapter().collect({"id": "perf-1"}).references == (
        "performance-execution:perf-1",
    )
    assert CDEvidenceAdapter().collect({"id": "deploy-1"}).references == (
        "deployment:deploy-1",
    )


class SessionStore:
    def __init__(self, record):
        self.record = record

    async def get_by_token_digest(self, token_digest):
        return self.record if token_digest == self.record.token_digest else None


def authenticate(app, organization_id, role):
    token, csrf = f"session-{uuid4()}", f"csrf-{uuid4()}"
    now = datetime.now(UTC)
    principal = AuthenticatedPrincipal(
        subject=str(uuid4()),
        issuer="https://tests.orvion.invalid",
        actor_type=ActorType.USER,
        user_id=uuid4(),
        organization_id=organization_id,
        roles=frozenset({role.value}),
    )
    app.state.auth_sessions = SessionStore(
        SessionRecord(
            id=uuid4(),
            token_digest=digest_session_token(token),
            principal=principal,
            csrf_digest=digest_csrf_token(csrf),
            created_at=now,
            expires_at=now + timedelta(hours=1),
        )
    )
    return {
        "Cookie": f"{app.state.auth_cookie_name}={token}",
        "X-CSRF-Token": csrf,
    }


def test_governance_api_requires_tenant_permission(monkeypatch):
    monkeypatch.setattr(settings, "auth_enabled", False)
    organization_id = uuid4()
    service = GovernanceService(InMemoryGovernanceStore())
    app = create_app(ApplicationContainer(governance=service))
    with TestClient(app) as client:
        assert client.get("/api/v1/governance/policies").status_code == 401
        denied = authenticate(app, organization_id, Role.DEVELOPER)
        assert (
            client.post(
                "/api/v1/governance/policies",
                headers=denied,
                json={"key": "security.gate", "name": "Gate", "domain": "security"},
            ).status_code
            == 403
        )
        owner = authenticate(app, organization_id, Role.ORGANIZATION_OWNER)
        created = client.post(
            "/api/v1/governance/policies",
            headers=owner,
            json={"key": "security.gate", "name": "Gate", "domain": "security"},
        )
        assert created.status_code == 201
        definition_id = created.json()["id"]
        version = client.post(
            f"/api/v1/governance/policies/{definition_id}/versions",
            headers=owner,
            json={"rules": [RULE]},
        )
        assert version.status_code == 201
        version_id = version.json()["id"]
        assert (
            client.post(
                f"/api/v1/governance/versions/{version_id}/validate", headers=owner
            ).status_code
            == 200
        )
        assert (
            client.post(
                f"/api/v1/governance/versions/{version_id}/publish",
                headers=owner,
                json={},
            ).status_code
            == 200
        )
        assignment = client.post(
            "/api/v1/governance/assignments",
            headers=owner,
            json={
                "definition_id": definition_id,
                "version_id": version_id,
                "scope": "ORGANIZATION",
                "mandatory": True,
            },
        )
        assert assignment.status_code == 201
        assert assignment.json()["enforcement_mode"] == "SHADOW"

        missing_evidence = client.post(
            "/api/v1/governance/evaluations",
            headers=owner,
            json={
                "subject_type": "release",
                "subject_id": "release-without-security-evidence",
                "evidence": {},
                "evidence_references": [],
            },
        )
        assert missing_evidence.status_code == 201
        assert missing_evidence.json()["decision"] == "UNAVAILABLE"

        second = client.post(
            f"/api/v1/governance/policies/{definition_id}/versions",
            headers=owner,
            json={"rules": [RULE]},
        )
        second_id = second.json()["id"]
        assert (
            client.post(
                f"/api/v1/governance/versions/{second_id}/validate", headers=owner
            ).status_code
            == 200
        )

        denied = authenticate(app, organization_id, Role.DEVELOPER)
        assert (
            client.post(
                f"/api/v1/governance/versions/{second_id}/publish",
                headers=denied,
                json={},
            ).status_code
            == 403
        )
        assert (
            client.post(
                f"/api/v1/governance/assignments/{assignment.json()['id']}/activate",
                headers=denied,
            ).status_code
            == 403
        )

        owner = authenticate(app, organization_id, Role.ORGANIZATION_OWNER)
        assert (
            client.post(
                f"/api/v1/governance/assignments/{assignment.json()['id']}/activate",
                headers=owner,
            ).status_code
            == 200
        )
        foreign = authenticate(app, uuid4(), Role.ORGANIZATION_OWNER)
        assert (
            client.get("/api/v1/governance/policies", headers=foreign).json()["total"]
            == 0
        )
        assert (
            client.post(
                f"/api/v1/governance/versions/{second_id}/publish",
                headers=foreign,
                json={},
            ).status_code
            == 404
        )
