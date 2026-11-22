from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.auth.permissions import Role
from app.core.config import settings
from app.core.container import ApplicationContainer
from app.core.exceptions import ConflictError, EntityNotFoundError
from app.crud.crud_governance import InMemoryGovernanceStore, SqlGovernanceStore
from app.db.base import Base
from app.domain.common.errors import DomainValidationError
from app.domain.governance import (
    ChangeStatus,
    ExceptionStatus,
    GovernanceApproval,
    GovernanceApprovalDecision,
    RiskLevel,
)
from app.main import create_app
from app.services.governance_service import GovernanceService
from tests.unit.test_governance_foundation import authenticate


def _service():
    store = InMemoryGovernanceStore()
    return GovernanceService(store), store


def _profile(service, organization_id, actor_id):
    return service.create_risk_profile(
        organization_id,
        actor_id,
        key="default-release-risk",
        thresholds={"LOW": 0, "MEDIUM": 25, "HIGH": 50, "CRITICAL": 75},
        weights={
            "change_impact": 20,
            "production": 15,
            "critical_finding": 30,
            "high_finding": 10,
            "tests_failed": 30,
            "rollback_missing": 25,
        },
        required_evidence=[
            "security_findings",
            "tests_passed",
            "rollback_ready",
            "change_impact",
            "environment",
        ],
    )


def _assessment(service, organization_id, actor_id, project_id, profile_id, **extra):
    values = {
        "project_id": project_id,
        "subject_type": "release",
        "subject_id": "bundle:1",
        "profile_id": profile_id,
        "environment": "prod",
        "change_impact": "MEDIUM",
        "security_findings": {"critical": 0, "high": 0},
        "tests_passed": True,
        "rollback_ready": True,
        "evidence_references": ["run:verified-1"],
    }
    values.update(extra)
    return service.assess_risk(organization_id, actor_id, **values)


def _change(service, organization_id, actor_id, project_id, **extra):
    values = {
        "project_id": project_id,
        "change_type": "application_release",
        "reason": "Release verified immutable bundle",
        "component_ids": [uuid4()],
        "environments": ["dev", "prod"],
        "release_bundle_id": uuid4(),
        "rollback_plan": "Restore the previous healthy immutable digest",
        "required_quorum": 2,
        "approval_expires_at": datetime.now(UTC) + timedelta(hours=1),
    }
    values.update(extra)
    return service.create_change(organization_id, actor_id, **values)


def test_change_filters_apply_before_pagination_and_total_count():
    service, _ = _service()
    organization_id, actor_id, project_id = uuid4(), uuid4(), uuid4()
    first = _change(
        service, organization_id, actor_id, project_id, environments=["dev"]
    )
    second = _change(
        service, organization_id, actor_id, project_id, environments=["dev"]
    )
    _change(service, organization_id, actor_id, project_id, environments=["qa"])
    _change(service, organization_id, actor_id, uuid4(), environments=["dev"])
    _change(service, uuid4(), actor_id, project_id, environments=["dev"])

    rows, total = service.list_changes(
        organization_id, 1, 1, project_id, "dev"
    )

    assert total == 2
    assert len(rows) == 1
    assert rows[0].id in {first.id, second.id}


def test_risk_is_deterministic_and_missing_evidence_is_unavailable():
    service, _ = _service()
    organization_id, actor_id, project_id = uuid4(), uuid4(), uuid4()
    profile = _profile(service, organization_id, actor_id)
    first = _assessment(service, organization_id, actor_id, project_id, profile.id)
    second = _assessment(service, organization_id, actor_id, project_id, profile.id)
    assert (first.level, first.score, first.evidence_snapshot_hash) == (
        second.level,
        second.score,
        second.evidence_snapshot_hash,
    )
    unavailable = _assessment(
        service,
        organization_id,
        actor_id,
        project_id,
        profile.id,
        security_findings=None,
    )
    assert unavailable.level is RiskLevel.UNAVAILABLE
    assert unavailable.score is None


def test_unbundled_change_does_not_inherit_project_wide_security_scans():
    class ProjectSecurity:
        def snapshot(self, *_args):
            raise AssertionError("project-wide scans must not be attached")

    store = InMemoryGovernanceStore()
    service = GovernanceService(store, security=ProjectSecurity())
    organization_id, actor_id, project_id = uuid4(), uuid4(), uuid4()
    profile = _profile(service, organization_id, actor_id)
    change = _change(
        service,
        organization_id,
        actor_id,
        project_id,
        release_bundle_id=None,
    )

    assessment = _assessment(
        service,
        organization_id,
        actor_id,
        project_id,
        profile.id,
        subject_type="change",
        subject_id=str(change.id),
        security_findings=None,
    )

    assert assessment.level is RiskLevel.UNAVAILABLE
    assert not any(
        reference.startswith("security-scan:")
        for reference in assessment.evidence_references
    )


def test_linked_change_uses_only_exact_bundle_component_runs():
    organization_id, actor_id, project_id = uuid4(), uuid4(), uuid4()
    component_id, bundle_id, release_id, run_id, scan_id = (
        uuid4(),
        uuid4(),
        uuid4(),
        uuid4(),
        uuid4(),
    )
    bundle = SimpleNamespace(
        id=bundle_id,
        items=(SimpleNamespace(component_id=component_id, release_id=release_id),),
    )

    class Delivery:
        def list_bundles(self, requested_org, requested_project):
            assert (requested_org, requested_project) == (organization_id, project_id)
            return (bundle,)

    class Releases:
        def get(self, requested_org, requested_release):
            assert (requested_org, requested_release) == (organization_id, release_id)
            return SimpleNamespace(run_id=run_id)

    class ExactSecurity:
        def snapshot_for_runs(self, requested_org, requested_project, run_ids):
            assert (requested_org, requested_project, run_ids) == (
                organization_id,
                project_id,
                (run_id,),
            )
            return {
                "scans_total": 1,
                "scans": (SimpleNamespace(id=scan_id),),
                "findings": (),
            }

    store = InMemoryGovernanceStore()
    service = GovernanceService(store, security=ExactSecurity())
    service.bind_delivery_service(Delivery())
    service.bind_readiness_sources(Releases())
    profile = _profile(service, organization_id, actor_id)
    change = _change(
        service,
        organization_id,
        actor_id,
        project_id,
        component_ids=[component_id],
        release_bundle_id=bundle_id,
    )

    assessment = _assessment(
        service,
        organization_id,
        actor_id,
        project_id,
        profile.id,
        subject_type="change",
        subject_id=str(change.id),
        evidence_references=[],
    )

    assert assessment.evidence_references == (f"security-scan:{scan_id}",)


def test_risk_profile_rejects_unordered_thresholds():
    service, _ = _service()
    with pytest.raises(ValidationError, match="must be ordered"):
        service.create_risk_profile(
            uuid4(),
            uuid4(),
            key="unsafe-thresholds",
            thresholds={"LOW": 0, "MEDIUM": 75, "HIGH": 50, "CRITICAL": 90},
            weights={"change_impact": 20},
            required_evidence=["change_impact"],
        )


def test_risk_read_inventory_is_tenant_scoped_and_project_filterable():
    service, _ = _service()
    organization_id, foreign_org, actor_id = uuid4(), uuid4(), uuid4()
    project_id, other_project_id = uuid4(), uuid4()
    profile = _profile(service, organization_id, actor_id)
    assessment = _assessment(
        service, organization_id, actor_id, project_id, profile.id
    )
    _assessment(service, organization_id, actor_id, other_project_id, profile.id)

    profiles, profile_total = service.list_risk_profiles(organization_id)
    assessments, assessment_total = service.list_risk_assessments(
        organization_id, project_id
    )
    foreign_profiles, foreign_total = service.list_risk_profiles(foreign_org)

    assert profile_total == 1 and profiles == (profile,)
    assert assessment_total == 1 and assessments == (assessment,)
    assert foreign_total == 0 and foreign_profiles == ()


def test_risk_read_api_requires_permission_and_isolates_tenants(monkeypatch):
    monkeypatch.setattr(settings, "auth_enabled", False)
    service, _ = _service()
    organization_id, actor_id, project_id = uuid4(), uuid4(), uuid4()
    profile = _profile(service, organization_id, actor_id)
    _assessment(service, organization_id, actor_id, project_id, profile.id)
    app = create_app(ApplicationContainer(governance=service))

    with TestClient(app) as client:
        assert client.get("/api/v1/governance/risk-profiles").status_code == 401
        denied = authenticate(app, organization_id, Role.PLATFORM_ADMIN)
        assert (
            client.get(
                "/api/v1/governance/risk-assessments", headers=denied
            ).status_code
            == 403
        )
        reader = authenticate(app, organization_id, Role.DEVELOPER)
        response = client.get(
            f"/api/v1/governance/risk-assessments?project_id={project_id}",
            headers=reader,
        )
        assert response.status_code == 200
        assert response.json()["total"] == 1
        foreign = authenticate(app, uuid4(), Role.ORGANIZATION_OWNER)
        assert (
            client.get("/api/v1/governance/risk-profiles", headers=foreign).json()[
                "total"
            ]
            == 0
        )


def test_change_lifecycle_sod_quorum_and_digest_bound_subject():
    service, _ = _service()
    organization_id, requester, project_id = uuid4(), uuid4(), uuid4()
    profile = _profile(service, organization_id, requester)
    change = _change(service, organization_id, requester, project_id)
    assessment = _assessment(
        service,
        organization_id,
        requester,
        project_id,
        profile.id,
        subject_id=str(change.release_bundle_id),
    )
    change = service.transition_change(
        organization_id,
        requester,
        change.id,
        status=ChangeStatus.ASSESSED,
        risk_assessment_id=assessment.id,
    )
    change = service.transition_change(
        organization_id,
        requester,
        change.id,
        status=ChangeStatus.PENDING_APPROVAL,
    )
    with pytest.raises(ConflictError, match="self-approval"):
        service.record_governance_approval(
            organization_id,
            requester,
            change.id,
            decision=GovernanceApprovalDecision.APPROVE,
            reason="Requester attempted approval",
            actor_roles=["approver"],
        )
    with pytest.raises(ConflictError, match="not eligible"):
        service.record_governance_approval(
            organization_id,
            uuid4(),
            change.id,
            decision=GovernanceApprovalDecision.APPROVE,
            reason="Developer is not an eligible approver",
            actor_roles=["developer"],
        )
    first = service.record_governance_approval(
        organization_id,
        uuid4(),
        change.id,
        decision=GovernanceApprovalDecision.APPROVE,
        reason="First independent approval",
        actor_roles=["approver"],
    )
    assert (
        service._change(organization_id, change.id).status
        is ChangeStatus.PENDING_APPROVAL
    )
    second = service.record_governance_approval(
        organization_id,
        uuid4(),
        change.id,
        decision=GovernanceApprovalDecision.APPROVE,
        reason="Second independent approval",
        actor_roles=["approver"],
    )
    assert first.subject_hash == second.subject_hash
    assert service._change(organization_id, change.id).status is ChangeStatus.APPROVED


def test_change_rejects_unrelated_risk_assessment():
    service, _ = _service()
    organization_id, requester, project_id = uuid4(), uuid4(), uuid4()
    profile = _profile(service, organization_id, requester)
    assessment = _assessment(
        service,
        organization_id,
        requester,
        project_id,
        profile.id,
        subject_id=str(uuid4()),
    )
    change = _change(service, organization_id, requester, project_id)

    with pytest.raises(DomainValidationError, match="must reference this change"):
        service.transition_change(
            organization_id,
            requester,
            change.id,
            status=ChangeStatus.ASSESSED,
            risk_assessment_id=assessment.id,
        )


def test_change_approval_api_passes_authenticated_roles(monkeypatch):
    monkeypatch.setattr(settings, "auth_enabled", False)
    service, _ = _service()
    organization_id, requester, project_id = uuid4(), uuid4(), uuid4()
    change = _change(
        service,
        organization_id,
        requester,
        project_id,
        required_quorum=1,
    )
    assessment = _assessment(
        service,
        organization_id,
        requester,
        project_id,
        _profile(service, organization_id, requester).id,
        subject_id=str(change.release_bundle_id),
    )
    change = service.transition_change(
        organization_id,
        requester,
        change.id,
        status=ChangeStatus.ASSESSED,
        risk_assessment_id=assessment.id,
    )
    change = service.transition_change(
        organization_id,
        requester,
        change.id,
        status=ChangeStatus.PENDING_APPROVAL,
    )
    app = create_app(ApplicationContainer(governance=service))

    with TestClient(app) as client:
        headers = authenticate(app, organization_id, Role.APPROVER)
        response = client.post(
            f"/api/v1/governance/changes/{change.id}/approvals",
            headers=headers,
            json={"decision": "APPROVE", "reason": "Independent approval"},
        )

    assert response.status_code == 201
    assert service._change(organization_id, change.id).status is ChangeStatus.APPROVED


def test_concurrent_duplicate_approval_is_rejected_in_process():
    service, _ = _service()
    organization_id, requester, project_id, approver = (
        uuid4(),
        uuid4(),
        uuid4(),
        uuid4(),
    )
    change = _change(service, organization_id, requester, project_id)
    profile = _profile(service, organization_id, requester)
    assessment = _assessment(
        service,
        organization_id,
        requester,
        project_id,
        profile.id,
        subject_id=str(change.release_bundle_id),
    )
    service.transition_change(
        organization_id,
        requester,
        change.id,
        status=ChangeStatus.ASSESSED,
        risk_assessment_id=assessment.id,
    )
    service.transition_change(
        organization_id,
        requester,
        change.id,
        status=ChangeStatus.PENDING_APPROVAL,
    )

    def decide():
        try:
            service.record_governance_approval(
                organization_id,
                approver,
                change.id,
                decision=GovernanceApprovalDecision.APPROVE,
                reason="Concurrent independent approval",
                actor_roles=["approver"],
            )
            return "CREATED"
        except ConflictError:
            return "CONFLICT"

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = tuple(pool.map(lambda _: decide(), range(2)))

    assert sorted(results) == ["CONFLICT", "CREATED"]
    assert len(service.list_governance_approvals(organization_id, change.id)) == 1


def test_sql_store_duplicate_approval_returns_controlled_conflict(tmp_path):
    engine = create_engine(
        f"sqlite:///{(tmp_path / 'governance-approval.db').as_posix()}",
        execution_options={
            "schema_translate_map": {
                "oltp": None,
                "identity": None,
                "integrations": None,
            }
        },
    )
    tables = [
        table
        for table in Base.metadata.tables.values()
        if table.name.startswith("governance_")
    ]
    Base.metadata.create_all(engine, tables=tables)
    store = SqlGovernanceStore(
        sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    )
    organization_id, change_id, actor_id = uuid4(), uuid4(), uuid4()
    approval = GovernanceApproval(
        id=uuid4(),
        organization_id=organization_id,
        project_id=str(uuid4()),
        change_id=change_id,
        subject_hash="a" * 64,
        decision=GovernanceApprovalDecision.APPROVE,
        actor_user_id=actor_id,
        delegated_by_user_id=None,
        reason="First decision",
        created_at=datetime.now(UTC),
    )
    store.add_approval(approval)

    with pytest.raises(ConflictError, match="already decided"):
        store.add_approval(
            replace(approval, id=uuid4(), reason="Concurrent duplicate decision")
        )

    engine.dispose()


def test_concurrent_duplicate_active_exception_is_rejected_in_process():
    service, _ = _service()
    organization_id, requester, project_id = uuid4(), uuid4(), uuid4()
    change = _change(service, organization_id, requester, project_id)
    definition = service.create_definition(
        organization_id,
        requester,
        key="concurrent-exception",
        name="Concurrent exception",
        description="Concurrency guard",
        domain="security",
    )
    version = service.create_version(
        organization_id,
        requester,
        definition.id,
        [
            {
                "evidence_key": "security.high",
                "operator": "LTE",
                "expected": 0,
                "reason_code": "GOV_SECURITY_HIGH_CONCURRENT",
                "waivable": True,
            }
        ],
    )
    service.validate_version(organization_id, version.id)
    service.publish_version(organization_id, version.id)

    def request():
        try:
            service.request_exception(
                organization_id,
                requester,
                change_id=change.id,
                policy_version_id=version.id,
                rule_reason_code="GOV_SECURITY_HIGH_CONCURRENT",
                scope={"project_id": str(project_id)},
                justification="Concurrent time-bound exception request",
                compensating_controls=["Network isolation"],
                expires_at=datetime.now(UTC) + timedelta(days=1),
            )
            return "CREATED"
        except ConflictError:
            return "CONFLICT"

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = tuple(pool.map(lambda _: request(), range(2)))

    assert sorted(results) == ["CONFLICT", "CREATED"]
    assert service.list_exceptions(organization_id, requester)[1] == 1


def test_exception_exact_rule_nonwaivable_expiry_and_revocation():
    service, store = _service()
    organization_id, requester, approver, project_id = (
        uuid4(),
        uuid4(),
        uuid4(),
        uuid4(),
    )
    change = _change(service, organization_id, requester, project_id)
    definition = service.create_definition(
        organization_id,
        requester,
        key="security-critical",
        name="Critical security policy",
        description="Blocks critical findings",
        domain="security",
    )
    version = service.create_version(
        organization_id,
        requester,
        definition.id,
        [
            {
                "evidence_key": "security.critical",
                "operator": "LTE",
                "expected": 0,
                "reason_code": "GOV_SECURITY_CRITICAL",
                "waivable": False,
            }
        ],
    )
    version = service.validate_version(organization_id, version.id)
    version = service.publish_version(organization_id, version.id)
    with pytest.raises(DomainValidationError, match="non-waivable"):
        service.request_exception(
            organization_id,
            requester,
            change_id=change.id,
            policy_version_id=version.id,
            rule_reason_code="GOV_SECURITY_CRITICAL",
            scope={"project_id": str(project_id)},
            justification="Temporary accepted security exposure",
            compensating_controls=["Network isolation"],
            expires_at=datetime.now(UTC) + timedelta(days=1),
        )
    waivable = service.create_version(
        organization_id,
        requester,
        definition.id,
        [
            {
                "evidence_key": "security.high",
                "operator": "LTE",
                "expected": 0,
                "reason_code": "GOV_SECURITY_HIGH",
                "waivable": True,
            }
        ],
    )
    waivable = service.validate_version(organization_id, waivable.id)
    waivable = service.publish_version(organization_id, waivable.id)
    exception = service.request_exception(
        organization_id,
        requester,
        change_id=change.id,
        policy_version_id=waivable.id,
        rule_reason_code="GOV_SECURITY_HIGH",
        scope={"project_id": str(project_id)},
        justification="Time-bound accepted risk with compensating control",
        compensating_controls=["WAF blocking rule"],
        expires_at=datetime.now(UTC) + timedelta(days=1),
    )
    filtered, filtered_total = service.list_exceptions(
        organization_id, requester, 0, 25, project_id, "dev"
    )
    assert filtered_total == 1
    assert filtered == (exception,)
    assert service.list_exceptions(
        organization_id, requester, 0, 25, project_id, "qa"
    )[1] == 0
    with pytest.raises(ConflictError, match="active exception already exists"):
        service.request_exception(
            organization_id,
            requester,
            change_id=change.id,
            policy_version_id=waivable.id,
            rule_reason_code="GOV_SECURITY_HIGH",
            scope={"project_id": str(project_id)},
            justification="Duplicate request for the same governed subject",
            compensating_controls=["WAF blocking rule"],
            expires_at=datetime.now(UTC) + timedelta(days=1),
        )
    approved = service.decide_exception(
        organization_id, approver, exception.id, "APPROVE"
    )
    assert approved.status is ExceptionStatus.APPROVED
    revoked = service.decide_exception(
        organization_id, approver, exception.id, "REVOKE"
    )
    assert revoked.status is ExceptionStatus.REVOKED
    expiring = replace(
        exception,
        expires_at=datetime.now(UTC) - timedelta(seconds=1),
    )
    store.exceptions[exception.id] = expiring
    expired = service.list_exceptions(organization_id, approver)[0][0]
    assert expired.status is ExceptionStatus.EXPIRED


def test_ledger_integrity_and_cross_tenant_isolation():
    service, store = _service()
    organization_id, actor_id, project_id = uuid4(), uuid4(), uuid4()
    change = _change(service, organization_id, actor_id, project_id)
    assert service.verify_ledger(organization_id) is True
    with pytest.raises(EntityNotFoundError):
        service._change(uuid4(), change.id)
    event = next(iter(store.ledger.values()))
    store.ledger[event.id] = replace(event, decision="TAMPERED")
    assert service.verify_ledger(organization_id) is False
