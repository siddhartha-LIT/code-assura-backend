from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

from fastapi.testclient import TestClient

from app.auth.permissions import Role
from app.core.config import settings
from app.core.container import ApplicationContainer
from app.crud.crud_governance import InMemoryGovernanceStore
from app.domain.governance import PolicyDecision, PolicyScope
from app.governance.control_catalog import catalog
from app.main import create_app
from app.schemas.governance import GovernanceRuleWrite
from app.services.governance_service import GovernanceService
from app.services.release_service import _coverage_metadata, _coverage_threshold
from tests.unit.test_governance_foundation import authenticate, published
from tests.unit.test_release_readiness import _context


def _metric(result, key):
    return next(item for item in result["metrics"] if item["key"] == key)


def test_domain_catalog_is_shadow_only_typed_and_has_all_architecture_gates():
    result = catalog()

    assert result["version"] == "2026.1"
    assert {item["key"] for item in result["policy_templates"]} == {
        "business.value",
        "architecture.standards",
        "engineering.standards",
        "security.compliance",
        "data.privacy",
        "oss.licensing",
        "change.release",
        "cloud.infrastructure",
        "operations.sre",
    }
    assert len(result["quality_gates"]) == 15
    assert all(item["enforcement_mode"] == "SHADOW" for item in result["quality_gates"])
    assert all(
        item["missing_evidence_result"] == "UNAVAILABLE"
        for item in result["quality_gates"]
    )
    for template in result["policy_templates"]:
        for rule in template["rules"]:
            validated = GovernanceRuleWrite.model_validate(rule)
            assert validated.missing_result == "UNAVAILABLE"


def test_all_domain_templates_fail_closed_and_pass_only_with_complete_evidence():
    result = catalog()
    for template in result["policy_templates"]:
        service = GovernanceService(InMemoryGovernanceStore())
        organization_id, project_id, user_id = uuid4(), uuid4(), uuid4()
        definition = service.create_definition(
            organization_id,
            user_id,
            key=template["key"],
            name=template["name"],
            description=template["description"],
            domain=template["domain"],
        )
        version = service.create_version(
            organization_id, user_id, definition.id, template["rules"]
        )
        service.validate_version(organization_id, version.id, user_id)
        version = service.publish_version(
            organization_id, version.id, user_id=user_id
        )
        service.create_assignment(
            organization_id,
            user_id,
            definition_id=definition.id,
            version_id=version.id,
            scope=PolicyScope.PROJECT,
            project_id=project_id,
            mandatory=True,
        )

        missing = service.evaluate(
            organization_id,
            user_id,
            subject_type="domain_evidence",
            subject_id=f"{template['key']}-missing",
            project_id=project_id,
            evidence={},
        )
        complete = service.evaluate(
            organization_id,
            user_id,
            subject_type="domain_evidence",
            subject_id=f"{template['key']}-complete",
            project_id=project_id,
            evidence={rule["evidence_key"]: True for rule in template["rules"]},
            evidence_references=[f"governance-evidence:{template['key']}"],
        )

        assert missing.decision is PolicyDecision.UNAVAILABLE
        assert complete.decision is PolicyDecision.PASS


def test_unintegrated_mandatory_domain_control_is_visible_as_unavailable():
    context = _context(component_count=1)
    template = next(
        item
        for item in catalog()["policy_templates"]
        if item["key"] == "business.value"
    )
    definition = context.service.create_definition(
        context.organization_id,
        context.requester,
        key=template["key"],
        name=template["name"],
        description=template["description"],
        domain=template["domain"],
    )
    version = context.service.create_version(
        context.organization_id,
        context.requester,
        definition.id,
        template["rules"],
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

    snapshot = context.service.evaluate_release_readiness(
        context.organization_id,
        context.requester,
        project_id=context.project_id,
        release_bundle_id=context.bundle.id,
        target_environment=context.environment,
    )
    controls = {item["key"]: item for item in snapshot.control_results}

    assert controls["business_objective"]["decision"] == "UNAVAILABLE"
    assert controls["business_requirements"]["decision"] == "UNAVAILABLE"
    assert snapshot.decision is PolicyDecision.UNAVAILABLE


def test_quality_gate_controls_are_present_without_changing_shadow_outcome():
    context = _context(component_count=1)

    snapshot = context.service.evaluate_release_readiness(
        context.organization_id,
        context.requester,
        project_id=context.project_id,
        release_bundle_id=context.bundle.id,
        target_environment=context.environment,
    )
    controls = {item["key"]: item for item in snapshot.control_results}

    expected = {item["readiness_control"] for item in catalog()["quality_gates"]}
    assert len(catalog()["quality_gates"]) == 15
    assert len(expected) == 15
    assert expected <= set(controls)
    assert controls["unit_test_coverage"]["decision"] == "UNAVAILABLE"
    assert controls["api_regression"]["decision"] == "UNAVAILABLE"
    assert controls["uat"]["decision"] == "UNAVAILABLE"
    assert controls["release_evidence"]["decision"] == "UNAVAILABLE"
    assert (
        controls["release_evidence"]["reason_code"]
        == "GOV_READINESS_EVIDENCE_PACK_INCOMPLETE"
    )
    assert snapshot.shadow is True
    assert snapshot.decision is PolicyDecision.PASS


def test_coverage_report_parsing_distinguishes_valid_and_invalid_evidence():
    valid_xml = _coverage_metadata("coverage.xml", '<coverage line-rate="0.875"/>', 80)
    valid_json = _coverage_metadata(
        "coverage-summary.json", '{"total":{"lines":{"pct":91.5}}}', 90
    )
    invalid = _coverage_metadata("coverage.xml", "<coverage>", 80)

    assert valid_xml["coverage_percent"] == 87.5
    assert valid_xml["coverage_threshold_status"] == "PASSED"
    assert valid_json["coverage_percent"] == 91.5
    assert valid_json["coverage_threshold_status"] == "PASSED"
    assert invalid["coverage_status"] == "INVALID"
    assert invalid["coverage_reason"] == "REPORT_INVALID"


def test_coverage_threshold_uses_resolved_template_setting_and_rejects_zero():
    run = SimpleNamespace(
        resolved_definition=SimpleNamespace(
            stages=(
                SimpleNamespace(
                    steps=(
                        SimpleNamespace(
                            step_id="npm_test_coverage",
                            operation=SimpleNamespace(
                                argv=("npm", "test", "--", "--coverage"),
                                environment=(("ORVION_COVERAGE_THRESHOLD", "82.5"),),
                            ),
                        ),
                    )
                ),
            )
        )
    )

    assert _coverage_threshold(run) == 82.5

    run.resolved_definition.stages[0].steps[0].operation.environment = (
        ("ORVION_COVERAGE_THRESHOLD", "0"),
    )
    assert _coverage_threshold(run) is None


def test_release_readiness_coverage_is_validated_per_component():
    outcomes = (
        ({"coverage_status": "INVALID"}, "UNAVAILABLE", "INVALID"),
        (
            {
                "coverage_status": "VALID",
                "coverage_percent": 75,
                "coverage_threshold": 80,
                "coverage_threshold_status": "FAILED",
            },
            "FAIL",
            "FAILED",
        ),
        (
            {
                "coverage_status": "VALID",
                "coverage_percent": 85,
                "coverage_threshold": 80,
                "coverage_threshold_status": "PASSED",
            },
            "PASS",
            "PASSED",
        ),
    )
    for metadata, decision, reason_suffix in outcomes:
        context = _context(component_count=2)
        for release_id, release in tuple(context.releases.items.items()):
            artifact = next(
                item for item in release.artifacts if item.kind.value == "test_result"
            )
            coverage = replace(
                artifact,
                id=uuid4(),
                reference=f"run-artifact:{uuid4()}",
                sanitized_metadata={"name": "coverage.xml", **metadata},
            )
            context.releases.items[release_id] = replace(
                release, artifacts=(*release.artifacts, coverage)
            )

        snapshot = context.service.evaluate_release_readiness(
            context.organization_id,
            context.requester,
            project_id=context.project_id,
            release_bundle_id=context.bundle.id,
            target_environment=context.environment,
        )
        control = next(
            item
            for item in snapshot.control_results
            if item["key"] == "unit_test_coverage"
        )
        assert control["decision"] == decision
        assert control["reason_code"].endswith(reason_suffix)


def test_release_readiness_applies_resolved_policy_coverage_threshold():
    context = _context(component_count=1)
    release_id, release = next(iter(context.releases.items.items()))
    artifact = next(
        item for item in release.artifacts if item.kind.value == "test_result"
    )
    coverage = replace(
        artifact,
        id=uuid4(),
        reference=f"run-artifact:{uuid4()}",
        sanitized_metadata={
            "name": "coverage.xml",
            "coverage_status": "VALID",
            "coverage_percent": 85,
            "coverage_threshold_status": "NOT_CONFIGURED",
        },
    )
    context.releases.items[release_id] = replace(
        release, artifacts=(*release.artifacts, coverage)
    )
    definition = context.service.create_definition(
        context.organization_id,
        context.requester,
        key="engineering.coverage",
        name="Coverage threshold",
        description="Project-owned coverage requirement",
        domain="engineering",
    )
    version = context.service.create_version(
        context.organization_id,
        context.requester,
        definition.id,
        [
            {
                "evidence_key": "test.coverage.percent",
                "operator": "GTE",
                "expected": 90,
                "failure_result": "FAIL",
                "missing_result": "UNAVAILABLE",
                "reason_code": "GOV_COVERAGE_THRESHOLD_FAILED",
                "waivable": True,
                "readiness_control": "unit_test_coverage",
                "readiness_mandatory": True,
            }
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

    snapshot = context.service.evaluate_release_readiness(
        context.organization_id,
        context.requester,
        project_id=context.project_id,
        release_bundle_id=context.bundle.id,
        target_environment=context.environment,
    )
    control = next(
        item for item in snapshot.control_results if item["key"] == "unit_test_coverage"
    )

    assert control["decision"] == "FAIL"
    assert control["reason_code"] == "GOV_READINESS_COVERAGE_THRESHOLD_FAILED"
    assert f"policy-version:{version.id}" in control["evidence_references"]


def test_traceability_reports_only_real_links_and_staleness():
    service = GovernanceService(InMemoryGovernanceStore())
    organization_id, project_id, user_id = uuid4(), uuid4(), uuid4()

    empty = service.governance_traceability(organization_id, project_id, "pre_prod")
    assert empty["availability"] == "NOT_AVAILABLE"
    assert all(item["status"] == "NOT_AVAILABLE" for item in empty["nodes"])

    observed_at = datetime.now(UTC) - timedelta(hours=2)
    service.record_operational_evidence(
        organization_id,
        user_id,
        project_id=project_id,
        environment="pre_prod",
        kind="TRACEABILITY",
        provider="authorized.provider",
        external_reference="evidence:traceability-1",
        payload={
            "max_age_seconds": 60,
            "requirement_refs": ["requirement:req-1"],
            "adr_refs": ["adr:adr-1"],
            "commit_refs": ["commit:abc123"],
            "pipeline_run_refs": ["pipeline-run:run-1"],
            "artifact_refs": ["artifact:sbom-1"],
            "image_digest_refs": ["digest:sha256-1"],
            "release_refs": ["release:release-1"],
            "deployment_refs": ["deployment:deployment-1"],
            "incident_refs": ["incident:inc-1"],
            "rca_refs": ["rca:rca-1"],
            "corrective_action_refs": ["action:ca-1"],
        },
        observed_at=observed_at,
        expires_at=observed_at + timedelta(minutes=1),
    )

    result = service.governance_traceability(organization_id, project_id, "pre_prod")
    nodes = {item["key"]: item for item in result["nodes"]}
    links = {item["key"]: item for item in result["feedback_links"]}
    assert result["availability"] == "STALE"
    assert len(result["nodes"]) == 14
    assert nodes["requirement"]["status"] == "AVAILABLE"
    assert nodes["business_objective"]["status"] == "NOT_AVAILABLE"
    assert links["incident_rca"]["status"] == "LINKED"
    assert links["security_remediation"]["status"] == "NOT_AVAILABLE"


def test_project_kpis_do_not_mix_other_project_or_tenant_evaluations():
    service = GovernanceService(InMemoryGovernanceStore())
    organization_id, user_id = uuid4(), uuid4()
    project_a, project_b = uuid4(), uuid4()
    definition, version = published(
        service, organization_id, user_id, "engineering.quality"
    )
    service.create_assignment(
        organization_id,
        user_id,
        definition_id=definition.id,
        version_id=version.id,
        scope=PolicyScope.ORGANIZATION,
        mandatory=True,
    )
    service.evaluate(
        organization_id,
        user_id,
        subject_type="pipeline_run",
        subject_id="run-a",
        project_id=project_a,
        evidence={"security.status": "PASSED"},
        evidence_references=["pipeline-run:run-a"],
    )
    service.evaluate(
        organization_id,
        user_id,
        subject_type="pipeline_run",
        subject_id="run-b",
        project_id=project_b,
        evidence={"security.status": "FAILED"},
        evidence_references=["pipeline-run:run-b"],
    )

    result = service.governance_kpis(organization_id, project_a)
    assert _metric(result, "policy_compliance")["value"] == 100.0
    assert _metric(result, "failed_evaluations")["value"] == 0
    assert _metric(result, "audit_findings")["availability"] == "AVAILABLE"
    assert _metric(result, "audit_findings")["value"] == 0
    assert _metric(result, "change_failure_rate")["availability"] == "NOT_AVAILABLE"


def test_stale_operational_evidence_is_unavailable_in_kpis_without_explicit_expiry():
    service = GovernanceService(InMemoryGovernanceStore())
    organization_id, project_id, user_id = uuid4(), uuid4(), uuid4()
    service.record_operational_evidence(
        organization_id,
        user_id,
        project_id=project_id,
        environment="dev",
        kind="SRE",
        provider="authorized.provider",
        external_reference="monitoring:stale-observation",
        payload={
            "max_age_seconds": 60,
            "slo_target_percent": 99.0,
            "sla_target_percent": 99.0,
            "availability_percent": 99.9,
            "monitoring_status": "AVAILABLE",
        },
        observed_at=datetime.now(UTC) - timedelta(hours=2),
    )

    traceability = service.governance_traceability(
        organization_id, project_id, "dev"
    )
    kpis = service.governance_kpis(organization_id, project_id, "dev")

    assert traceability["availability"] == "NOT_AVAILABLE"
    assert _metric(kpis, "slo_availability")["availability"] == "NOT_AVAILABLE"
    assert _metric(kpis, "slo_availability")["value"] is None


def test_traceability_merges_current_authorized_provider_records():
    service = GovernanceService(InMemoryGovernanceStore())
    organization_id, project_id, user_id = uuid4(), uuid4(), uuid4()
    now = datetime.now(UTC)
    shared = {
        "project_id": project_id,
        "environment": "dev",
        "kind": "TRACEABILITY",
        "observed_at": now,
        "expires_at": now + timedelta(hours=1),
    }
    service.record_operational_evidence(
        organization_id,
        user_id,
        provider="product.catalog",
        external_reference="evidence:business-1",
        payload={
            "business_objective_refs": ["objective:obj-1"],
            "requirement_refs": ["requirement:req-1"],
        },
        **shared,
    )
    service.record_operational_evidence(
        organization_id,
        user_id,
        provider="architecture.catalog",
        external_reference="evidence:adr-1",
        payload={"adr_refs": ["adr:adr-1"]},
        **shared,
    )

    result = service.governance_traceability(organization_id, project_id, "dev")
    nodes = {item["key"]: item for item in result["nodes"]}
    assert result["availability"] == "AVAILABLE"
    assert nodes["business_objective"]["references"] == ["objective:obj-1"]
    assert nodes["requirement"]["references"] == ["requirement:req-1"]
    assert nodes["architecture"]["references"] == ["adr:adr-1"]


def test_domain_catalog_traceability_and_kpi_apis_are_authenticated(monkeypatch):
    monkeypatch.setattr(settings, "auth_enabled", False)
    organization_id, project_id = uuid4(), uuid4()
    app = create_app(
        ApplicationContainer(governance=GovernanceService(InMemoryGovernanceStore()))
    )

    with TestClient(app) as client:
        assert client.get("/api/v1/governance/control-catalog").status_code == 401
        headers = authenticate(app, organization_id, Role.ORGANIZATION_OWNER)
        catalog_response = client.get(
            "/api/v1/governance/control-catalog", headers=headers
        )
        assert catalog_response.status_code == 200
        assert len(catalog_response.json()["quality_gates"]) == 15

        traceability = client.get(
            "/api/v1/governance/traceability",
            headers=headers,
            params={"project_id": str(project_id), "environment": "pre_prod"},
        )
        assert traceability.status_code == 200
        assert traceability.json()["availability"] == "NOT_AVAILABLE"

        kpis = client.get(
            "/api/v1/governance/kpis",
            headers=headers,
            params={"project_id": str(project_id)},
        )
        assert kpis.status_code == 200
        assert kpis.json()["project_id"] == str(project_id)
