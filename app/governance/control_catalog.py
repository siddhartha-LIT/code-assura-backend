"""Versioned DevGovOps domain templates and enterprise quality-gate metadata.

The catalog defines safe policy inputs only. It creates no tenant records and does
not activate enforcement. Runtime decisions continue to use the governance engine.
"""

CATALOG_VERSION = "2026.1"


def _rule(
    evidence_key,
    reason_code,
    readiness_control,
    *,
    operator="EQUALS",
    expected=True,
    waivable=True,
):
    return {
        "evidence_key": evidence_key,
        "operator": operator,
        "expected": expected,
        "failure_result": "FAIL",
        "missing_result": "UNAVAILABLE",
        "reason_code": reason_code,
        "waivable": waivable,
        "readiness_control": readiness_control,
        "readiness_mandatory": True,
    }


POLICY_TEMPLATES = (
    {
        "key": "business.value",
        "name": "Business and Product Governance",
        "domain": "business_product",
        "description": "Requires owned business intent, benefits and KPI alignment.",
        "rules": [
            _rule(
                "business.objective.linked",
                "GOV_BUSINESS_OBJECTIVE_MISSING",
                "business_objective",
            ),
            _rule(
                "business.requirements.linked",
                "GOV_BUSINESS_REQUIREMENTS_MISSING",
                "business_requirements",
            ),
            _rule(
                "business.case.approved",
                "GOV_BUSINESS_CASE_UNAPPROVED",
                "business_case",
            ),
            _rule(
                "business.benefit_owner.assigned",
                "GOV_BENEFIT_OWNER_MISSING",
                "benefit_owner",
            ),
            _rule("business.kpi.aligned", "GOV_BUSINESS_KPI_UNALIGNED", "business_kpi"),
        ],
    },
    {
        "key": "security.compliance",
        "name": "Security and Compliance Governance",
        "domain": "security_compliance",
        "description": (
            "Requires security policy, regulatory, vulnerability and audit evidence."
        ),
        "rules": [
            _rule(
                "security.policy.satisfied",
                "GOV_SECURITY_POLICY_UNSATISFIED",
                "security",
                waivable=False,
            ),
            _rule(
                "security.regulatory_obligations.satisfied",
                "GOV_REGULATORY_OBLIGATION_UNSATISFIED",
                "policy",
                waivable=False,
            ),
            _rule(
                "security.vulnerability_policy.satisfied",
                "GOV_VULNERABILITY_POLICY_UNSATISFIED",
                "security",
            ),
            _rule(
                "security.audit_requirements.satisfied",
                "GOV_AUDIT_REQUIREMENT_UNSATISFIED",
                "release_evidence",
            ),
        ],
    },
    {
        "key": "architecture.standards",
        "name": "Enterprise Architecture Governance",
        "domain": "enterprise_architecture",
        "description": "Requires ADR, pattern, technology and API-standard evidence.",
        "rules": [
            _rule(
                "architecture.adr.approved", "GOV_ADR_UNAPPROVED", "architecture_adr"
            ),
            _rule(
                "architecture.pattern.approved",
                "GOV_ARCHITECTURE_PATTERN_UNAPPROVED",
                "architecture_pattern",
            ),
            _rule(
                "architecture.technology.approved",
                "GOV_TECHNOLOGY_UNAPPROVED",
                "architecture_technology",
            ),
            _rule(
                "architecture.api.compliant",
                "GOV_API_STANDARD_NONCOMPLIANT",
                "architecture_api",
            ),
        ],
    },
    {
        "key": "engineering.standards",
        "name": "Engineering Governance",
        "domain": "engineering",
        "description": "Requires engineering standards, quality and debt evidence.",
        "rules": [
            _rule(
                "engineering.coding_standards.passed",
                "GOV_CODING_STANDARDS_FAILED",
                "code_quality",
            ),
            _rule(
                "engineering.branch_strategy.compliant",
                "GOV_BRANCH_STRATEGY_NONCOMPLIANT",
                "branch_strategy",
            ),
            _rule(
                "engineering.quality_thresholds.passed",
                "GOV_QUALITY_THRESHOLD_FAILED",
                "code_quality",
            ),
            _rule(
                "engineering.technical_debt.acceptable",
                "GOV_TECHNICAL_DEBT_EXCEEDED",
                "technical_debt",
            ),
        ],
    },
    {
        "key": "data.privacy",
        "name": "Data and Privacy Governance",
        "domain": "data_privacy",
        "description": (
            "Requires classification, retention, residency, consent and lineage "
            "evidence."
        ),
        "rules": [
            _rule(
                "data.classification.assigned",
                "GOV_DATA_CLASSIFICATION_MISSING",
                "data_classification",
                waivable=False,
            ),
            _rule(
                "data.retention.approved",
                "GOV_DATA_RETENTION_UNAPPROVED",
                "data_retention",
            ),
            _rule(
                "data.residency.compliant",
                "GOV_DATA_RESIDENCY_NONCOMPLIANT",
                "data_residency",
                waivable=False,
            ),
            _rule(
                "data.consent.satisfied",
                "GOV_CONSENT_REQUIREMENT_UNSATISFIED",
                "data_consent",
                waivable=False,
            ),
            _rule("data.lineage.available", "GOV_DATA_LINEAGE_MISSING", "data_lineage"),
            _rule("privacy.checks.passed", "GOV_PRIVACY_CHECK_FAILED", "privacy"),
        ],
    },
    {
        "key": "oss.licensing",
        "name": "OSS and Licensing Governance",
        "domain": "oss_licensing",
        "description": (
            "Requires approved packages, compatible licenses, freshness and provenance."
        ),
        "rules": [
            _rule(
                "oss.packages.approved",
                "GOV_OSS_PACKAGE_UNAPPROVED",
                "sbom",
            ),
            _rule(
                "oss.licenses.compatible",
                "GOV_OSS_LICENSE_INCOMPATIBLE",
                "license",
                waivable=False,
            ),
            _rule(
                "oss.dependencies.current",
                "GOV_OSS_DEPENDENCY_STALE",
                "sca",
            ),
            _rule(
                "oss.provenance.verified",
                "GOV_OSS_PROVENANCE_UNVERIFIED",
                "provenance",
                waivable=False,
            ),
        ],
    },
    {
        "key": "change.release",
        "name": "Change and Release Governance",
        "domain": "change_release",
        "description": "Requires risk, approval, SoD and rollback evidence.",
        "rules": [
            _rule("change.risk.assessed", "GOV_CHANGE_RISK_MISSING", "risk"),
            _rule(
                "change.approvals.satisfied",
                "GOV_CHANGE_APPROVAL_MISSING",
                "approval",
                waivable=False,
            ),
            _rule(
                "change.sod.satisfied",
                "GOV_CHANGE_SOD_VIOLATION",
                "change",
                waivable=False,
            ),
            _rule(
                "change.rollback.ready",
                "GOV_CHANGE_ROLLBACK_UNAVAILABLE",
                "rollback",
            ),
        ],
    },
    {
        "key": "cloud.infrastructure",
        "name": "Cloud and Infrastructure Governance",
        "domain": "cloud_infrastructure",
        "description": (
            "Requires IaC, configuration, platform standards and resilience evidence."
        ),
        "rules": [
            _rule("cloud.iac.compliant", "GOV_CLOUD_IAC_NONCOMPLIANT", "iac"),
            _rule(
                "cloud.configuration.compliant",
                "GOV_CLOUD_CONFIGURATION_NONCOMPLIANT",
                "cloud_configuration",
            ),
            _rule(
                "cloud.standards.compliant",
                "GOV_CLOUD_STANDARD_NONCOMPLIANT",
                "cloud_standards",
            ),
            _rule(
                "cloud.resilience.ready",
                "GOV_CLOUD_RESILIENCE_UNAVAILABLE",
                "operational",
            ),
        ],
    },
    {
        "key": "operations.sre",
        "name": "Operations and SRE Governance",
        "domain": "operations_sre",
        "description": (
            "Requires SLO, observability, incident, recovery and acceptance evidence."
        ),
        "rules": [
            _rule("operations.slo.met", "GOV_SLO_UNMET", "operational"),
            _rule(
                "operations.observability.ready",
                "GOV_OBSERVABILITY_UNAVAILABLE",
                "monitoring",
            ),
            _rule(
                "operations.incident_response.ready",
                "GOV_INCIDENT_RESPONSE_UNAVAILABLE",
                "operational",
            ),
            _rule(
                "operations.recovery.verified",
                "GOV_RECOVERY_UNVERIFIED",
                "operational",
            ),
            _rule(
                "operations.backup.verified",
                "GOV_BACKUP_UNVERIFIED",
                "operational",
            ),
            _rule(
                "operations.acceptance.approved",
                "GOV_OPERATIONAL_ACCEPTANCE_MISSING",
                "operational",
            ),
        ],
    },
)


QUALITY_GATES = (
    (
        "build_success",
        "Build success",
        "100% successful",
        "BLOCK",
        "release build evidence",
        "ci_build",
    ),
    (
        "unit_test_coverage",
        "Unit-test coverage",
        ">= 80-90% critical-code coverage",
        "BLOCK_OR_EXCEPTION",
        "JUnit/coverage artifact",
        "unit_test_coverage",
    ),
    (
        "critical_vulnerabilities",
        "Critical vulnerabilities",
        "0 open",
        "BLOCK",
        "normalized security findings",
        "security_critical",
    ),
    (
        "high_vulnerabilities",
        "High vulnerabilities",
        "0 open or formally risk accepted",
        "BLOCK_OR_EXCEPTION",
        "normalized security findings and exceptions",
        "security_high",
    ),
    (
        "secret_detection",
        "Secret detection",
        "0 detected",
        "BLOCK",
        "Gitleaks evidence",
        "security_gitleaks",
    ),
    (
        "code_quality",
        "Code quality",
        "No blocker/critical issues",
        "BLOCK",
        "Ruff/mypy/ESLint/TypeScript stages",
        "code_quality",
    ),
    (
        "oss_license",
        "OSS license compliance",
        "Approved licenses only",
        "BLOCK",
        "license-compliance artifact",
        "license",
    ),
    (
        "critical_api_regression",
        "Critical API regression",
        "100% passed",
        "BLOCK",
        "authorized API contract evidence",
        "api_regression",
    ),
    (
        "performance_sla",
        "Performance/SLA",
        "Within agreed SLA/SLO threshold",
        "BLOCK_OR_EXCEPTION",
        "performance test evidence",
        "performance",
    ),
    (
        "iac_compliance",
        "IaC compliance",
        "100% mandatory controls",
        "BLOCK",
        "Trivy IaC evidence",
        "iac",
    ),
    (
        "architecture_compliance",
        "Architecture compliance",
        "Approved/conformant",
        "BLOCK_OR_REVIEW",
        "architecture-compliance artifact",
        "architecture",
    ),
    (
        "uat_signoff",
        "UAT sign-off",
        "Business acceptance recorded",
        "BLOCK",
        "authorized UAT evidence",
        "uat",
    ),
    (
        "rollback_readiness",
        "Rollback readiness",
        "Validated and executable",
        "BLOCK",
        "change rollback evidence",
        "rollback",
    ),
    (
        "observability_readiness",
        "Observability readiness",
        "Logs, metrics, traces and alerts ready",
        "BLOCK",
        "deployment/monitoring evidence",
        "monitoring",
    ),
    (
        "complete_release_evidence",
        "Complete release evidence",
        "Complete digital evidence pack",
        "BLOCK",
        "release readiness evidence references",
        "release_evidence",
    ),
)


def catalog():
    return {
        "version": CATALOG_VERSION,
        "policy_templates": [dict(item) for item in POLICY_TEMPLATES],
        "quality_gates": [
            {
                "key": key,
                "name": name,
                "recommended_rule": rule,
                "action": action,
                "evidence_source": source,
                "readiness_control": control,
                "missing_evidence_result": "UNAVAILABLE",
                "enforcement_mode": "SHADOW",
            }
            for key, name, rule, action, source, control in QUALITY_GATES
        ],
    }
