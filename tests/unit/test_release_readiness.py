from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, delete
from sqlalchemy.orm import sessionmaker

from app.auth.permissions import Role
from app.core.config import settings
from app.core.container import ApplicationContainer
from app.core.exceptions import EntityNotFoundError
from app.crud.crud_governance import InMemoryGovernanceStore, SqlGovernanceStore
from app.db.base import Base
from app.domain.governance import (
    ChangeStatus,
    GovernanceApprovalDecision,
    PolicyDecision,
    PolicyScope,
)
from app.domain.project_delivery import (
    ApprovalDecision,
    BundleItem,
    DeliveryEnvironment,
    DeploymentApproval,
    ProjectReleaseBundle,
)
from app.domain.releases import Release, ReleaseArtifact, ReleaseArtifactKind
from app.main import create_app
from app.models.governance import GovernanceOperationalEvidenceModel
from app.services.governance_service import GovernanceService
from tests.unit.test_governance_foundation import authenticate


class Delivery:
    def __init__(self, bundle, environment, component_ids):
        self.bundle = bundle
        self.configuration = SimpleNamespace(
            environments=(SimpleNamespace(value=environment),),
            bindings=tuple(
                {"environment": environment, "component_id": str(component_id)}
                for component_id in component_ids
            )
        )
        self.deployments = [
            SimpleNamespace(
                id=uuid4(),
                bundle_id=bundle.id,
                environment=SimpleNamespace(value=environment),
                component_records=tuple(
                    {"component_id": str(component_id), "health": "HEALTHY"}
                    for component_id in component_ids
                ),
            )
        ]
        self.approvals = {}

    def list_bundles(self, organization_id, project_id):
        return (self.bundle,)

    def list_configurations(self, organization_id, project_id):
        return (self.configuration,)

    def list_deployments(self, organization_id, project_id):
        return tuple(self.deployments)

    def list_approvals(self, organization_id, project_id, deployment_id):
        return tuple(self.approvals.get(deployment_id, ()))


class Releases:
    def __init__(self, items):
        self.items = {item.id: item for item in items}

    def get(self, organization_id, release_id):
        return self.items[release_id]


class Security:
    @staticmethod
    def _snapshot():
        return {
            "scans_total": 1,
            "scans": [
                SimpleNamespace(id=uuid4(), scanner="Semgrep", status="PASSED")
            ],
            "findings": [],
        }

    def snapshot(self, organization_id, project_id, offset, limit):
        return self._snapshot()

    def snapshot_for_runs(self, organization_id, project_id, run_ids):
        return self._snapshot()


class OverflowSecurity:
    def snapshot_for_runs(self, organization_id, project_id, run_ids):
        return {
            "scans_total": len(run_ids),
            "scans": tuple(
                SimpleNamespace(
                    id=uuid4(), scanner="Semgrep", status="PASSED", run_id=run_id
                )
                for run_id in run_ids
            ),
            "findings": tuple(
                SimpleNamespace(
                    id=uuid4(),
                    scanner="Semgrep",
                    severity="LOW",
                    status="OPEN",
                    exception_expires_at=None,
                )
                for _ in range(481)
            ),
        }


class ExactRunSecurity:
    def __init__(self, organization_id, project_id, run_id):
        self.organization_id = organization_id
        self.project_id = project_id
        self.run_id = run_id

    def snapshot_for_runs(self, organization_id, project_id, run_ids):
        assert organization_id == self.organization_id
        assert project_id == self.project_id
        assert run_ids == (self.run_id,)
        scan = SimpleNamespace(
            id=uuid4(),
            run_id=self.run_id,
            scanner="Semgrep",
            status="FAILED",
        )
        finding = SimpleNamespace(
            scanner="Semgrep",
            severity="CRITICAL",
            status="OPEN",
            exception_expires_at=None,
        )
        return {
            "scans_total": 1,
            "scans": (scan,),
            "findings": (finding,),
        }


class Performance:
    def promotion_blocker(self, organization_id, project_id):
        return None


class ExactReleasePerformance:
    def __init__(self, organization_id, project_id, bundle_id, environment, components):
        self.expected = (
            organization_id,
            project_id,
            bundle_id,
            environment,
            components,
        )

    def readiness_for_release(
        self, organization_id, project_id, bundle_id, environment, components
    ):
        assert (
            organization_id,
            project_id,
            bundle_id,
            environment,
            components,
        ) == self.expected
        return (
            PolicyDecision.PASS,
            "GOV_READINESS_PERFORMANCE_READY",
            ("performance-execution:exact",),
        )


def _release(organization_id, project_id, component_id):
    release_id = uuid4()
    digest = uuid4().hex * 2
    artifacts = tuple(
        ReleaseArtifact(
            release_id=release_id,
            kind=kind,
            reference=f"run:{uuid4()}",
            sanitized_metadata={"status": "PASSED"},
        )
        for kind in (ReleaseArtifactKind.BUILD_RESULT, ReleaseArtifactKind.TEST_RESULT)
    )
    image = ReleaseArtifact(
        release_id=release_id,
        kind=ReleaseArtifactKind.IMAGE,
        reference=f"registry/app@sha256:{digest}",
        digest_algorithm="sha256",
        digest=digest,
    )
    release = Release(
        id=release_id,
        organization_id=organization_id,
        project_id=project_id,
        pipeline_id=uuid4(),
        run_id=uuid4(),
        pipeline_config_version_id=uuid4(),
        repository_id=uuid4(),
        source_commit=uuid4().hex,
        deployment_target_id=uuid4(),
        azure_connection_id=uuid4(),
        registry_resource_id="/subscriptions/test/registries/acr",
        image_reference=f"registry/app@sha256:{digest}",
        image_digest=digest,
        artifacts=(image, *artifacts),
        created_by_user_id=uuid4(),
        idempotency_key_hash=uuid4().hex,
    )
    item = BundleItem(
        component_id=component_id,
        pipeline_id=release.pipeline_id,
        release_id=release.id,
        source_commit=release.source_commit,
        registry_resource_id=release.registry_resource_id,
        image_reference=release.image_reference,
        image_digest=f"sha256:{digest}",
        evidence=tuple(artifact.reference for artifact in release.artifacts),
    )
    return release, item


def _context(
    component_count=2,
    environment="pre_prod",
    *,
    store=None,
    seed_evaluation=True,
):
    organization_id, project_id, requester = uuid4(), uuid4(), uuid4()
    pairs = [
        _release(organization_id, project_id, uuid4()) for _ in range(component_count)
    ]
    releases, items = zip(*pairs, strict=True)
    bundle = ProjectReleaseBundle(
        organization_id=organization_id,
        project_id=project_id,
        version=1,
        items=items,
        eligibility="eligible",
        created_by_user_id=requester,
    )
    store = store or InMemoryGovernanceStore()
    service = GovernanceService(store, security=Security())
    delivery = Delivery(bundle, environment, [item.component_id for item in items])
    service.bind_delivery_service(delivery)
    release_source = Releases(releases)
    service.bind_readiness_sources(release_source, Performance())
    definition = service.create_definition(
        organization_id,
        requester,
        key="release-readiness",
        name="Release readiness",
        description="Mandatory readiness evidence",
        domain="release",
    )
    rule = {
        "evidence_key": "readiness.security.required",
        "operator": "EQUALS",
        "expected": True,
        "reason_code": "GOV_READINESS_SECURITY_REQUIRED",
        "waivable": True,
        "readiness_control": "security",
        "readiness_mandatory": True,
    }
    version = service.create_version(organization_id, requester, definition.id, [rule])
    service.validate_version(organization_id, version.id)
    version = service.publish_version(organization_id, version.id)
    service.create_assignment(
        organization_id,
        requester,
        definition_id=definition.id,
        version_id=version.id,
        scope=PolicyScope.PROJECT,
        project_id=project_id,
        mandatory=True,
    )
    if seed_evaluation:
        service.evaluate(
            organization_id,
            requester,
            subject_type="release_bundle",
            subject_id=str(bundle.id),
            project_id=project_id,
            environment=environment,
            evidence={"readiness.security.required": True},
            evidence_references=["security-scan:verified"],
        )
    profile = service.create_risk_profile(
        organization_id,
        requester,
        key="release-risk",
        thresholds={"LOW": 0, "MEDIUM": 25, "HIGH": 50, "CRITICAL": 75},
        weights={"change_impact": 20},
        required_evidence=[
            "security_findings",
            "tests_passed",
            "rollback_ready",
            "change_impact",
            "environment",
        ],
    )
    assessment = service.assess_risk(
        organization_id,
        requester,
        project_id=project_id,
        subject_type="release",
        subject_id=str(bundle.id),
        profile_id=profile.id,
        environment=environment,
        change_impact="MEDIUM",
        security_findings={"critical": 0, "high": 0},
        tests_passed=True,
        rollback_ready=True,
    )
    change = service.create_change(
        organization_id,
        requester,
        project_id=project_id,
        change_type="release",
        reason="Promote verified immutable release",
        component_ids=[item.component_id for item in items],
        environments=[environment],
        release_bundle_id=bundle.id,
        rollback_plan="Restore the previous verified digest",
        required_quorum=1,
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
    service.record_governance_approval(
        organization_id,
        uuid4(),
        change.id,
        actor_roles=["approver"],
        decision=GovernanceApprovalDecision.APPROVE,
        reason="Independent release approval",
    )
    service.record_operational_evidence(
        organization_id,
        requester,
        project_id=project_id,
        environment=environment,
        release_bundle_id=bundle.id,
        kind="DR",
        provider="test.recovery",
        external_reference="recovery:baseline/1",
        payload={
            "max_age_seconds": 3600,
            "rpo_target_minutes": 30,
            "rto_target_minutes": 60,
            "actual_rpo_minutes": 10,
            "actual_rto_minutes": 20,
            "recovery_verified": True,
            "recovery_evidence_ref": "recovery:report/baseline",
        },
        observed_at=datetime.now(UTC),
    )
    return SimpleNamespace(
        service=service,
        store=store,
        organization_id=organization_id,
        project_id=project_id,
        requester=requester,
        bundle=bundle,
        version=version,
        change=change,
        releases=release_source,
        environment=environment,
    )


def _require_readiness_control(context, key, *, enforcing=False):
    definition = context.service.create_definition(
        context.organization_id,
        context.requester,
        key=f"readiness-{key}",
        name=f"Required {key}",
        description="Focused readiness admission control",
        domain="security",
    )
    version = context.service.create_version(
        context.organization_id,
        context.requester,
        definition.id,
        [
            {
                "evidence_key": f"readiness.{key}.required",
                "operator": "EQUALS",
                "expected": True,
                "reason_code": f"GOV_READINESS_{key.upper()}_REQUIRED",
                "readiness_control": key,
                "readiness_mandatory": True,
            }
        ],
    )
    context.service.validate_version(context.organization_id, version.id)
    version = context.service.publish_version(context.organization_id, version.id)
    assignment = context.service.create_assignment(
        context.organization_id,
        context.requester,
        definition_id=definition.id,
        version_id=version.id,
        scope=PolicyScope.PROJECT,
        project_id=context.project_id,
        mandatory=True,
    )
    if enforcing:
        context.service.activate_assignment(
            context.organization_id, assignment.id, context.requester
        )
    context.service.evaluate(
        context.organization_id,
        context.requester,
        subject_type="release_bundle",
        subject_id=str(context.bundle.id),
        project_id=context.project_id,
        environment=context.environment,
        evidence={
            "readiness.security.required": True,
            f"readiness.{key}.required": True,
        },
        evidence_references=["policy-evidence:focused"],
    )


def _supply_artifact(release, name, **metadata):
    artifact_id = uuid4()
    evidence_metadata = {
        "evidence_run_id": str(release.run_id),
        "evidence_commit": release.source_commit,
    }
    if name in {
        "sbom-binding.json",
        "license-compliance.json",
        "signing.json",
    }:
        evidence_metadata["evidence_image_digest"] = release.image_reference
    if name == "provenance.json":
        evidence_metadata.update(
            {
                "provenance_digest": release.image_digest,
                "provenance_commit": release.source_commit,
                "provenance_run_id": str(release.run_id),
            }
        )
    return ReleaseArtifact(
        release_id=release.id,
        kind=ReleaseArtifactKind.SECURITY_RESULT,
        reference=f"run-artifact:{artifact_id}",
        sanitized_metadata={
            "name": name,
            "run_id": str(release.run_id),
            "pipeline_id": str(release.pipeline_id),
            "project_id": str(release.project_id),
            "commit": release.source_commit,
            "image_digest": release.image_reference,
            **evidence_metadata,
            **metadata,
        },
    )


def test_multi_component_dynamic_environment_readiness_is_versioned_and_isolated():
    context = _context(component_count=2, environment="customer_stage")
    snapshot = context.service.evaluate_release_readiness(
        context.organization_id,
        context.requester,
        project_id=context.project_id,
        release_bundle_id=context.bundle.id,
        target_environment=context.environment,
    )
    assert snapshot.decision is PolicyDecision.PASS
    assert snapshot.shadow is True
    assert snapshot.version == 1
    assert len(context.bundle.items) == 2
    assert (
        context.service.get_release_readiness(context.organization_id, snapshot.id).id
        == snapshot.id
    )
    with pytest.raises(EntityNotFoundError):
        context.service.get_release_readiness(uuid4(), snapshot.id)


def test_expired_change_approval_is_not_release_ready():
    context = _context(component_count=1)
    context.store.changes[context.change.id] = replace(
        context.store.changes[context.change.id],
        approval_expires_at=datetime.now(UTC) - timedelta(seconds=1),
    )

    snapshot = context.service.evaluate_release_readiness(
        context.organization_id,
        context.requester,
        project_id=context.project_id,
        release_bundle_id=context.bundle.id,
        target_environment=context.environment,
    )
    approval = next(
        item for item in snapshot.control_results if item["key"] == "approval"
    )

    assert approval["decision"] == "UNAVAILABLE"
    assert approval["reason_code"] == "GOV_READINESS_APPROVAL_INCOMPLETE"


def test_partial_policy_exception_does_not_make_readiness_pass():
    context = _context(component_count=1)
    definition = context.service.create_definition(
        context.organization_id,
        context.requester,
        key="additional-release-controls",
        name="Additional release controls",
        description="Two independently waivable release controls",
        domain="release",
    )
    version = context.service.create_version(
        context.organization_id,
        context.requester,
        definition.id,
        [
            {
                "evidence_key": "release.control_one",
                "operator": "EQUALS",
                "expected": True,
                "reason_code": "GOV_RELEASE_CONTROL_ONE",
                "waivable": True,
            },
            {
                "evidence_key": "release.control_two",
                "operator": "EQUALS",
                "expected": True,
                "reason_code": "GOV_RELEASE_CONTROL_TWO",
                "waivable": True,
            },
        ],
    )
    context.service.validate_version(context.organization_id, version.id)
    version = context.service.publish_version(context.organization_id, version.id)
    context.service.create_assignment(
        context.organization_id,
        context.requester,
        definition_id=definition.id,
        version_id=version.id,
        scope=PolicyScope.PROJECT,
        project_id=context.project_id,
        mandatory=True,
    )
    context.service.evaluate(
        context.organization_id,
        context.requester,
        subject_type="release_bundle",
        subject_id=str(context.bundle.id),
        project_id=context.project_id,
        environment=context.environment,
        evidence={
            "readiness.security.required": True,
            "release.control_one": False,
            "release.control_two": False,
        },
        evidence_references=["release-evidence:partial"],
    )
    exception = context.service.request_exception(
        context.organization_id,
        context.requester,
        change_id=context.change.id,
        policy_version_id=version.id,
        rule_reason_code="GOV_RELEASE_CONTROL_ONE",
        scope={
            "project_id": str(context.project_id),
            "release_bundle_id": str(context.bundle.id),
        },
        justification="Temporary exception for only the first release control",
        compensating_controls=["Independent manual verification"],
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )
    context.service.decide_exception(
        context.organization_id, uuid4(), exception.id, "APPROVE", "Risk accepted"
    )

    snapshot = context.service.evaluate_release_readiness(
        context.organization_id,
        context.requester,
        project_id=context.project_id,
        release_bundle_id=context.bundle.id,
        target_environment=context.environment,
    )
    policy = next(item for item in snapshot.control_results if item["key"] == "policy")

    assert policy["decision"] == "FAIL"
    assert policy["reason_code"] == "GOV_READINESS_EXCEPTION_INCOMPLETE"


def test_missing_test_evidence_and_digest_mismatch_fail_closed():
    context = _context(component_count=1)
    release = next(iter(context.releases.items.values()))
    context.releases.items[release.id] = replace(
        release,
        artifacts=tuple(
            item
            for item in release.artifacts
            if item.kind is not ReleaseArtifactKind.TEST_RESULT
        ),
    )
    missing = context.service.evaluate_release_readiness(
        context.organization_id,
        context.requester,
        project_id=context.project_id,
        release_bundle_id=context.bundle.id,
        target_environment=context.environment,
    )
    assert missing.decision is PolicyDecision.UNAVAILABLE
    original = context.bundle.items[0]
    context.bundle = replace(
        context.bundle,
        items=(replace(original, image_digest="sha256:" + "0" * 64),),
    )
    context.service._delivery.bundle = context.bundle
    mismatch = context.service.evaluate_release_readiness(
        context.organization_id,
        context.requester,
        project_id=context.project_id,
        release_bundle_id=context.bundle.id,
        target_environment=context.environment,
    )
    assert mismatch.decision is PolicyDecision.FAIL
    assert "immutable_image" in mismatch.blockers


@pytest.mark.parametrize(
    ("kind", "key", "reason"),
    (
        (ReleaseArtifactKind.BUILD_RESULT, "ci_build", "GOV_READINESS_BUILD_FAILED"),
        (ReleaseArtifactKind.TEST_RESULT, "ci_test", "GOV_READINESS_TEST_FAILED"),
    ),
)
def test_failed_stage_evidence_is_fail_not_unavailable(kind, key, reason):
    context = _context(component_count=1)
    release_id, release = next(iter(context.releases.items.items()))
    context.releases.items[release_id] = replace(
        release,
        artifacts=tuple(
            replace(
                artifact,
                sanitized_metadata={**artifact.sanitized_metadata, "status": "FAILED"},
            )
            if artifact.kind is kind
            else artifact
            for artifact in release.artifacts
        ),
    )

    snapshot = context.service.evaluate_release_readiness(
        context.organization_id,
        context.requester,
        project_id=context.project_id,
        release_bundle_id=context.bundle.id,
        target_environment=context.environment,
    )
    control = next(item for item in snapshot.control_results if item["key"] == key)

    assert control["decision"] == "FAIL"
    assert control["reason_code"] == reason
    assert all(
        ref.startswith("release-artifact:")
        for ref in control["evidence_references"]
    )


def test_monitoring_evidence_must_match_exact_release_bundle():
    context = _context(component_count=1)
    deployment = context.service._delivery.deployments[0]
    context.service._delivery.deployments[0] = SimpleNamespace(
        id=deployment.id,
        bundle_id=uuid4(),
        environment=deployment.environment,
        component_records=deployment.component_records,
    )

    snapshot = context.service.evaluate_release_readiness(
        context.organization_id,
        context.requester,
        project_id=context.project_id,
        release_bundle_id=context.bundle.id,
        target_environment=context.environment,
    )
    controls = {item["key"]: item for item in snapshot.control_results}

    assert controls["monitoring"]["decision"] == "UNAVAILABLE"
    assert controls["monitoring"]["evidence_references"] == []


def test_monitoring_requires_health_for_every_selected_component():
    context = _context(component_count=2)
    deployment = context.service._delivery.deployments[0]
    context.service._delivery.deployments[0] = SimpleNamespace(
        id=deployment.id,
        bundle_id=deployment.bundle_id,
        environment=deployment.environment,
        component_records=deployment.component_records[:1],
    )

    snapshot = context.service.evaluate_release_readiness(
        context.organization_id,
        context.requester,
        project_id=context.project_id,
        release_bundle_id=context.bundle.id,
        target_environment=context.environment,
    )
    monitoring = next(
        item for item in snapshot.control_results if item["key"] == "monitoring"
    )

    assert monitoring["decision"] == "UNAVAILABLE"


def test_api_regression_and_performance_require_exact_release_evidence():
    context = _context(component_count=1)
    release_id, release = next(iter(context.releases.items.items()))
    api_artifact = ReleaseArtifact(
        release_id=release.id,
        kind=ReleaseArtifactKind.TEST_RESULT,
        reference=f"run:{release.run_id}/stage:api-regression",
        sanitized_metadata={
            "status": "PASSED",
            "definition_id": "api_regression",
        },
    )
    context.releases.items[release_id] = replace(
        release, artifacts=(*release.artifacts, api_artifact)
    )
    components = {context.bundle.items[0].component_id}
    context.service._performance = ExactReleasePerformance(
        context.organization_id,
        context.project_id,
        context.bundle.id,
        context.environment,
        components,
    )

    snapshot = context.service.evaluate_release_readiness(
        context.organization_id,
        context.requester,
        project_id=context.project_id,
        release_bundle_id=context.bundle.id,
        target_environment=context.environment,
    )
    controls = {item["key"]: item for item in snapshot.control_results}

    assert controls["api_regression"]["decision"] == "PASS"
    assert controls["api_regression"]["evidence_references"] == [
        f"release-artifact:{api_artifact.id}"
    ]
    assert controls["performance"]["decision"] == "PASS"
    assert controls["performance"]["evidence_references"] == [
        "performance-execution:exact"
    ]


def test_uat_signoff_requires_authorized_exact_bundle_digests():
    context = _context(component_count=2, environment="pre_prod")
    deployment = SimpleNamespace(
        id=uuid4(),
        bundle_id=context.bundle.id,
        environment=DeliveryEnvironment.UAT,
        component_records=(),
    )
    context.service._delivery.deployments.append(deployment)
    expected = {
        str(item.component_id): item.image_digest for item in context.bundle.items
    }
    approval = DeploymentApproval(
        organization_id=context.organization_id,
        project_id=context.project_id,
        deployment_id=deployment.id,
        environment=DeliveryEnvironment.UAT,
        gate="uat",
        decision=ApprovalDecision.APPROVED,
        digest_map=expected,
        decided_by_user_id=uuid4(),
        reason="Authorized business sign-off",
    )
    context.service._delivery.approvals[deployment.id] = [approval]

    snapshot = context.service.evaluate_release_readiness(
        context.organization_id,
        context.requester,
        project_id=context.project_id,
        release_bundle_id=context.bundle.id,
        target_environment=context.environment,
    )
    uat = next(item for item in snapshot.control_results if item["key"] == "uat")

    assert uat["decision"] == "PASS"
    assert uat["reason_code"] == "GOV_READINESS_UAT_SIGNOFF_APPROVED"
    assert uat["evidence_references"] == [f"deployment-approval:{approval.id}"]

    context.service._delivery.approvals[deployment.id] = [
        replace(approval, id=uuid4(), digest_map={**expected, "extra": "sha256:bad"})
    ]
    mismatch = context.service.evaluate_release_readiness(
        context.organization_id,
        context.requester,
        project_id=context.project_id,
        release_bundle_id=context.bundle.id,
        target_environment=context.environment,
    )
    uat = next(item for item in mismatch.control_results if item["key"] == "uat")
    assert uat["decision"] == "FAIL"
    assert uat["reason_code"] == "GOV_READINESS_UAT_DIGEST_MISMATCH"


def test_release_observability_and_rollback_use_fresh_exact_bundle_evidence():
    context = _context(component_count=2)
    observed = datetime.now(UTC)
    context.service.record_operational_evidence(
        context.organization_id,
        context.requester,
        project_id=context.project_id,
        environment=context.environment,
        release_bundle_id=context.bundle.id,
        kind="SRE",
        provider="test.monitoring",
        external_reference="monitoring:release-observability",
        payload={
            "max_age_seconds": 3600,
            "slo_target_percent": 99.0,
            "sla_target_percent": 99.0,
            "availability_percent": 99.9,
            "monitoring_status": "AVAILABLE",
            "log_refs": ["loki:query/1"],
            "metric_refs": ["prometheus:query/1"],
            "trace_refs": ["tempo:trace/1"],
            "alert_refs": ["alert:rule/1"],
            "slo_refs": ["slo:objective/1"],
        },
        observed_at=observed,
    )
    context.service.record_operational_evidence(
        context.organization_id,
        context.requester,
        project_id=context.project_id,
        environment=context.environment,
        release_bundle_id=context.bundle.id,
        kind="DR",
        provider="test.recovery",
        external_reference="recovery:test/1",
        payload={
            "max_age_seconds": 3600,
            "rpo_target_minutes": 30,
            "rto_target_minutes": 60,
            "actual_rpo_minutes": 10,
            "actual_rto_minutes": 20,
            "recovery_verified": True,
            "recovery_evidence_ref": "recovery:report/1",
        },
        observed_at=observed,
    )

    snapshot = context.service.evaluate_release_readiness(
        context.organization_id,
        context.requester,
        project_id=context.project_id,
        release_bundle_id=context.bundle.id,
        target_environment=context.environment,
    )
    controls = {item["key"]: item for item in snapshot.control_results}

    assert controls["monitoring"]["decision"] == "PASS"
    assert controls["monitoring"]["reason_code"] == "GOV_READINESS_OBSERVABILITY_READY"
    assert controls["rollback"]["decision"] == "PASS"
    assert (
        controls["rollback"]["reason_code"]
        == "GOV_READINESS_ROLLBACK_RECOVERY_VERIFIED"
    )


def test_release_observability_rejects_incomplete_signal_evidence():
    context = _context(component_count=1)
    context.service.record_operational_evidence(
        context.organization_id,
        context.requester,
        project_id=context.project_id,
        environment=context.environment,
        release_bundle_id=context.bundle.id,
        kind="SRE",
        provider="test.monitoring",
        external_reference="monitoring:incomplete",
        payload={
            "max_age_seconds": 3600,
            "slo_target_percent": 99.0,
            "sla_target_percent": 99.0,
            "availability_percent": 99.9,
            "monitoring_status": "AVAILABLE",
            "metric_refs": ["prometheus:query/1"],
        },
        observed_at=datetime.now(UTC),
    )

    snapshot = context.service.evaluate_release_readiness(
        context.organization_id,
        context.requester,
        project_id=context.project_id,
        release_bundle_id=context.bundle.id,
        target_environment=context.environment,
    )
    monitoring = next(
        item for item in snapshot.control_results if item["key"] == "monitoring"
    )
    assert monitoring["decision"] == "UNAVAILABLE"
    assert (
        monitoring["reason_code"]
        == "GOV_READINESS_OBSERVABILITY_SIGNALS_INCOMPLETE"
    )


def test_unscoped_security_provider_cannot_supply_release_evidence():
    context = _context(component_count=1)

    class LegacySecurity:
        def snapshot(self, organization_id, project_id, offset, limit):
            return Security._snapshot()

    context.service._security = LegacySecurity()
    release = next(iter(context.releases.items.values()))
    decision, reason, refs, scanners, severities = (
        context.service._readiness_security(
            context.organization_id, context.project_id, (release.run_id,)
        )
    )

    assert decision is PolicyDecision.UNAVAILABLE
    assert reason == "GOV_READINESS_SECURITY_EXACT_RUN_UNAVAILABLE"
    assert refs == ()
    assert all(item[0] is PolicyDecision.UNAVAILABLE for item in scanners.values())
    assert all(item[0] is PolicyDecision.UNAVAILABLE for item in severities.values())


def test_required_sbom_uses_exact_persisted_run_commit_and_digest_references():
    context = _context(component_count=1)
    release = next(iter(context.releases.items.values()))
    supply = (
        _supply_artifact(release, "trivy-image-sbom.cdx.json"),
        _supply_artifact(
            release,
            "sbom-binding.json",
            status="AVAILABLE",
            sbom_sha256="c" * 64,
            format="CycloneDX",
        ),
    )
    context.releases.items[release.id] = replace(
        release, artifacts=(*release.artifacts, *supply)
    )
    _require_readiness_control(context, "sbom")

    snapshot = context.service.evaluate_release_readiness(
        context.organization_id,
        context.requester,
        project_id=context.project_id,
        release_bundle_id=context.bundle.id,
        target_environment=context.environment,
    )

    sbom = next(item for item in snapshot.control_results if item["key"] == "sbom")
    assert sbom["decision"] == "PASS"
    assert set(sbom["evidence_references"]) == {
        f"release-artifact:{item.id}" for item in supply
    }
    assert snapshot.shadow is True


def test_all_supply_chain_controls_map_real_release_artifacts():
    context = _context(component_count=1)
    release = next(iter(context.releases.items.values()))
    artifacts = (
        _supply_artifact(release, "trivy-image-sbom.cdx.json"),
        _supply_artifact(
            release,
            "sbom-binding.json",
            status="AVAILABLE",
            sbom_sha256="d" * 64,
            format="CycloneDX",
        ),
        _supply_artifact(release, "license-compliance.json", status="PASS"),
        _supply_artifact(release, "signing.json", status="VERIFIED"),
        _supply_artifact(release, "provenance.json", status="AVAILABLE"),
        _supply_artifact(release, "trivy-iac.json", status="PASS"),
        _supply_artifact(release, "architecture-compliance.json", status="PASS"),
    )
    results = context.service._readiness_supply_chain(
        (replace(release, artifacts=(*release.artifacts, *artifacts)),)
    )

    assert set(results) == {
        "sbom",
        "license",
        "signing",
        "provenance",
        "iac",
        "architecture",
    }
    assert all(value[0] is PolicyDecision.PASS for value in results.values())


def test_required_supply_chain_evidence_fails_closed_when_missing_or_tampered():
    context = _context(component_count=1)
    _require_readiness_control(context, "signing")
    missing = context.service.evaluate_release_readiness(
        context.organization_id,
        context.requester,
        project_id=context.project_id,
        release_bundle_id=context.bundle.id,
        target_environment=context.environment,
    )
    assert missing.decision is PolicyDecision.UNAVAILABLE
    assert "signing" in missing.blockers

    release = next(iter(context.releases.items.values()))
    tampered = _supply_artifact(
        release,
        "signing.json",
        status="VERIFIED",
        image_digest="registry/other@sha256:" + "0" * 64,
    )
    context.releases.items[release.id] = replace(
        release, artifacts=(*release.artifacts, tampered)
    )
    denied = context.service.evaluate_release_readiness(
        context.organization_id,
        context.requester,
        project_id=context.project_id,
        release_bundle_id=context.bundle.id,
        target_environment=context.environment,
    )
    assert denied.decision is PolicyDecision.FAIL
    assert "signing" in denied.blockers


def test_enforcing_security_admission_denies_snapshot_without_changing_release():
    context = _context(component_count=1)
    release = next(iter(context.releases.items.values()))
    context.service._security = ExactRunSecurity(
        context.organization_id, context.project_id, release.run_id
    )
    _require_readiness_control(context, "security_semgrep", enforcing=True)
    original_release = context.releases.items[release.id]

    snapshot = context.service.evaluate_release_readiness(
        context.organization_id,
        context.requester,
        project_id=context.project_id,
        release_bundle_id=context.bundle.id,
        target_environment=context.environment,
    )

    assert snapshot.decision is PolicyDecision.FAIL
    assert snapshot.shadow is False
    assert "security_semgrep" in snapshot.blockers
    assert context.releases.items[release.id] == original_release


def test_expired_exception_does_not_clear_failed_policy():
    context = _context(component_count=1)
    context.service.evaluate(
        context.organization_id,
        context.requester,
        subject_type="release_bundle",
        subject_id=str(context.bundle.id),
        project_id=context.project_id,
        environment=context.environment,
        evidence={"readiness.security.required": False},
    )
    exception = context.service.request_exception(
        context.organization_id,
        context.requester,
        change_id=context.change.id,
        policy_version_id=context.version.id,
        rule_reason_code="GOV_READINESS_SECURITY_REQUIRED",
        scope={
            "project_id": str(context.project_id),
            "release_bundle_id": str(context.bundle.id),
        },
        justification="Temporary exception with compensating monitoring",
        compensating_controls=["Manual monitoring"],
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )
    exception = context.service.decide_exception(
        context.organization_id,
        uuid4(),
        exception.id,
        "APPROVE",
        "Independent approval",
    )
    context.store.exceptions[exception.id] = replace(
        exception, expires_at=datetime.now(UTC) - timedelta(seconds=1)
    )
    snapshot = context.service.evaluate_release_readiness(
        context.organization_id,
        context.requester,
        project_id=context.project_id,
        release_bundle_id=context.bundle.id,
        target_environment=context.environment,
    )
    assert snapshot.decision is PolicyDecision.FAIL
    assert "policy" in snapshot.blockers


def test_readiness_api_is_authenticated_and_tenant_isolated(monkeypatch):
    monkeypatch.setattr(settings, "auth_enabled", False)
    context = _context(component_count=1)
    snapshot = context.service.evaluate_release_readiness(
        context.organization_id,
        context.requester,
        project_id=context.project_id,
        release_bundle_id=context.bundle.id,
        target_environment=context.environment,
    )
    app = create_app(ApplicationContainer(governance=context.service))
    with TestClient(app) as client:
        assert (
            client.get(
                "/api/v1/governance/release-readiness",
                params={"project_id": str(context.project_id)},
            ).status_code
            == 401
        )
        foreign = authenticate(app, uuid4(), Role.ORGANIZATION_OWNER)
        assert (
            client.get(
                f"/api/v1/governance/release-readiness/{snapshot.id}",
                headers=foreign,
            ).status_code
            == 404
        )
        authorized = authenticate(
            app, context.organization_id, Role.ORGANIZATION_OWNER
        )
        matching = client.get(
            "/api/v1/governance/release-readiness",
            params={
                "project_id": str(context.project_id),
                "environment": context.environment,
            },
            headers=authorized,
        )
        assert matching.status_code == 200
        assert matching.json()["total"] == 1
        missing = client.get(
            "/api/v1/governance/release-readiness",
            params={"project_id": str(context.project_id), "environment": "qa"},
            headers=authorized,
        )
        assert missing.status_code == 200
        assert missing.json()["total"] == 0


def test_release_bundle_shadow_processing_is_idempotent_and_component_scoped():
    context = _context(component_count=2, environment="pre_prod")
    context.store.evaluations.clear()
    initial_evaluations = len(
        context.store.list_evaluations(context.organization_id, 0, 1000)[0]
    )
    initial_readiness = len(
        context.store.list_readiness(
            context.organization_id, context.project_id, 0, 1000
        )[0]
    )
    initial_operational = len(context.store.operational_readiness)

    first = context.service.process_release_bundle_shadow(
        context.organization_id,
        context.requester,
        context.project_id,
        context.bundle,
    )
    second = context.service.process_release_bundle_shadow(
        context.organization_id,
        context.requester,
        context.project_id,
        context.bundle,
    )

    assert len(first) == 3
    assert [(item[0].id, item[1].id) for item in second] == [
        (item[0].id, item[1].id) for item in first
    ]
    evaluations, _ = context.store.list_evaluations(
        context.organization_id, 0, 1000
    )
    readiness, _ = context.store.list_readiness(
        context.organization_id, context.project_id, 0, 1000
    )
    assert len(evaluations) == initial_evaluations + 3
    assert len(readiness) == initial_readiness + 3
    assert len(context.store.operational_readiness) == initial_operational + 3
    assert all(item.enforced_decision is None for item, _ in first)
    assert all(
        any(ref.startswith("governance-evidence:") for ref in item.evidence_references)
        for item, _ in first
    )
    assert all(
        f"policy-evaluation:{evaluation.id}" in snapshot.evidence_references
        for evaluation, snapshot in first
    )
    assert all(
        any(
            ref.startswith("operational-readiness:")
            for ref in snapshot.evidence_references
        )
        for _, snapshot in first
    )


def test_release_bundle_shadow_bounds_overflow_and_keeps_exact_component_identity():
    context = _context(component_count=2, environment="dev")
    context.store.evaluations.clear()
    context.service._security = OverflowSecurity()

    results = context.service.process_release_bundle_shadow(
        context.organization_id,
        context.requester,
        context.project_id,
        context.bundle,
    )

    release_by_component = {
        str(item.component_id): context.releases.items[item.release_id]
        for item in context.bundle.items
    }
    for evaluation, _ in results:
        references = set(evaluation.evidence_references)
        assert len(evaluation.evidence_references) == 200
        assert any(ref.startswith("governance-evidence:") for ref in references)
        scoped = (
            tuple(release_by_component.values())
            if evaluation.component_id is None
            else (release_by_component[evaluation.component_id],)
        )
        assert {f"release:{item.id}" for item in scoped} <= references
        assert {f"pipeline-run:{item.run_id}" for item in scoped} <= references
        assert {
            f"image-digest:sha256:{item.image_digest}" for item in scoped
        } <= references
        if evaluation.component_id is not None:
            foreign = next(
                item
                for key, item in release_by_component.items()
                if key != evaluation.component_id
            )
            assert f"release:{foreign.id}" not in references
            assert f"pipeline-run:{foreign.run_id}" not in references


def test_release_bundle_shadow_persists_exact_identity_and_audit_in_temp_db(
    tmp_path,
):
    engine = create_engine(
        f"sqlite:///{(tmp_path / 'governance-shadow.db').as_posix()}",
        execution_options={
            "schema_translate_map": {
                "oltp": None,
                "identity": None,
                "integrations": None,
            }
        },
    )
    governance_tables = [
        table
        for table in Base.metadata.tables.values()
        if table.name.startswith("governance_")
    ]
    Base.metadata.create_all(engine, tables=governance_tables)
    store = SqlGovernanceStore(
        sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    )
    context = _context(
        component_count=2,
        environment="dev",
        store=store,
        seed_evaluation=False,
    )
    with engine.begin() as connection:
        connection.execute(delete(GovernanceOperationalEvidenceModel))

    first = context.service.process_release_bundle_shadow(
        context.organization_id,
        context.requester,
        context.project_id,
        context.bundle,
    )
    ledger_after_first = store.list_ledger(context.organization_id)
    second = context.service.process_release_bundle_shadow(
        context.organization_id,
        context.requester,
        context.project_id,
        context.bundle,
    )

    assert len(first) == 3
    assert [(evaluation.id, snapshot.id) for evaluation, snapshot in second] == [
        (evaluation.id, snapshot.id) for evaluation, snapshot in first
    ]
    assert store.list_ledger(context.organization_id) == ledger_after_first
    assert {
        evaluation.component_id for evaluation, _ in first
    } == {None, *(str(item.component_id) for item in context.bundle.items)}
    release_refs = {
        f"release:{item.release_id}" for item in context.bundle.items
    }
    run_refs = {
        f"pipeline-run:{context.releases.items[item.release_id].run_id}"
        for item in context.bundle.items
    }
    for evaluation, snapshot in first:
        assert evaluation.organization_id == context.organization_id
        assert evaluation.project_id == str(context.project_id)
        assert evaluation.subject_id == str(context.bundle.id)
        assert evaluation.environment == "dev"
        assert evaluation.enforced_decision is None
        assert evaluation.resolved_policies[0]["version_id"] == str(
            context.version.id
        )
        if evaluation.component_id is None:
            assert release_refs <= set(evaluation.evidence_references)
            assert run_refs <= set(evaluation.evidence_references)
        else:
            bundle_item = next(
                item
                for item in context.bundle.items
                if str(item.component_id) == evaluation.component_id
            )
            release = context.releases.items[bundle_item.release_id]
            assert f"release:{release.id}" in evaluation.evidence_references
            assert f"pipeline-run:{release.run_id}" in evaluation.evidence_references
            assert not (
                release_refs - {f"release:{release.id}"}
            ) & set(evaluation.evidence_references)
        assert snapshot.release_bundle_id == str(context.bundle.id)
        assert snapshot.component_id == evaluation.component_id
        assert snapshot.policy_hashes == (context.version.content_hash,)
        assert f"policy-evaluation:{evaluation.id}" in snapshot.evidence_references
        immutable = next(
            item
            for item in snapshot.control_results
            if item["key"] == "immutable_image"
        )
        assert immutable["decision"] == "PASS"
    event_types = [item.event_type for item in ledger_after_first]
    assert event_types.count("POLICY_EVALUATED") == 3
    assert event_types.count("READINESS_EVALUATED") == 3
    assert all(item.event_hash for item in ledger_after_first)
    assert all(
        current.previous_hash == previous.event_hash
        for previous, current in zip(
            ledger_after_first, ledger_after_first[1:], strict=False
        )
    )


def test_native_release_traceability_uses_exact_delivery_evidence():
    context = _context(component_count=1, environment="pre_prod")
    result = context.service.governance_traceability(
        context.organization_id, context.project_id, context.environment
    )
    nodes = {item["key"]: item for item in result["nodes"]}
    release = next(iter(context.releases.items.values()))

    assert result["availability"] == "AVAILABLE"
    assert nodes["commit"]["references"] == [f"commit:{release.source_commit}"]
    assert nodes["build"]["references"] == [f"pipeline-run:{release.run_id}"]
    assert f"release:{release.id}" in nodes["release"]["references"]
    assert f"image-digest:sha256:{release.image_digest}" in nodes["artifact"][
        "references"
    ]
    assert nodes["business_objective"]["status"] == "NOT_AVAILABLE"
