import hashlib
import json
import threading
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from app.core.exceptions import ConflictError, EntityNotFoundError
from app.domain.common.errors import DomainValidationError
from app.domain.governance import (
    ChangeRecord,
    ChangeStatus,
    ComplianceFrameworkSelection,
    EnforcementMode,
    ExceptionStatus,
    GovernanceApproval,
    GovernanceApprovalDecision,
    GovernanceException,
    GovernanceLedgerEvent,
    OperationalEvidenceKind,
    OperationalEvidenceRecord,
    OperationalReadinessSnapshot,
    PolicyAssignment,
    PolicyDecision,
    PolicyDefinition,
    PolicyEvaluation,
    PolicyLifecycle,
    PolicyScope,
    PolicyVersion,
    ReleaseReadinessSnapshot,
    ResolvedPolicy,
    RiskAssessment,
    RiskLevel,
    RiskProfile,
    RuleOperator,
)
from app.governance.control_catalog import catalog as control_catalog
from app.governance.framework_catalog import CATALOG_VERSION, catalog, framework
from app.schemas.governance import (
    ChangeRecordWrite,
    ChangeTransitionWrite,
    ComplianceFrameworkSelectionWrite,
    GovernanceApprovalWrite,
    GovernanceExceptionWrite,
    GovernanceRuleWrite,
    OperationalEvidenceWrite,
    OperationalReadinessWrite,
    PolicyAssignmentWrite,
    PolicyDefinitionWrite,
    PolicyEvaluationWrite,
    PolicyPublishWrite,
    PolicyVersionWrite,
    ReleaseReadinessWrite,
    RiskAssessmentWrite,
    RiskProfileWrite,
)

_SCOPE_RANK = {
    PolicyScope.ORGANIZATION: 0,
    PolicyScope.PROJECT: 1,
    PolicyScope.ENVIRONMENT: 2,
    PolicyScope.COMPONENT: 3,
}
_DECISION_RANK = {
    PolicyDecision.PASS: 0,
    PolicyDecision.UNAVAILABLE: 1,
    PolicyDecision.EXCEPTION_REQUIRED: 2,
    PolicyDecision.FAIL: 3,
}


_NOW_LOCK = threading.Lock()
_LAST_NOW: datetime | None = None


def _now() -> datetime:
    """Return monotonically ordered UTC governance timestamps."""
    global _LAST_NOW
    with _NOW_LOCK:
        current = datetime.now(UTC)
        if _LAST_NOW is not None and current <= _LAST_NOW:
            current = _LAST_NOW + timedelta(microseconds=1)
        _LAST_NOW = current
        return current


def _hash(value: Any) -> str:
    payload = json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(payload.encode()).hexdigest()


class GovernanceService:
    """Tenant-bound policy authoring and deterministic, typed evaluation."""

    def __init__(self, store, projects=None, security=None) -> None:
        self._store = store
        self._projects = projects
        self._security = security
        # Keep the read-before-write guards atomic inside one process. A database
        # uniqueness constraint is still required for cross-replica integrity.
        self._decision_lock = threading.RLock()
        self._delivery = None
        self._releases = None
        self._performance = None
        self._telemetry = None

    def bind_delivery_service(self, delivery) -> None:
        """Attach existing delivery reads after container construction."""
        self._delivery = delivery

    def bind_readiness_sources(
        self, releases, performance=None, telemetry=None
    ) -> None:
        self._releases = releases
        self._performance = performance
        self._telemetry = telemetry

    def _shadow_release_evidence(self, organization_id, project_id, releases):
        """Resolve evidence only from the releases represented by one scope."""
        run_ids = tuple(item.run_id for item in releases)
        supply = self._readiness_supply_chain(releases)
        security = self._readiness_security(organization_id, project_id, run_ids)
        evidence: dict[str, Any] = {}
        references = {
            *(f"release:{item.id}" for item in releases),
            *(f"pipeline-run:{item.run_id}" for item in releases),
            *(f"image-digest:sha256:{item.image_digest}" for item in releases),
            *security[2],
        }
        if security[0] is PolicyDecision.PASS:
            evidence["security.status"] = "PASSED"
            evidence["security.critical_findings"] = 0
        elif security[0] is PolicyDecision.FAIL:
            evidence["security.status"] = "FAILED"
        for key in ("sbom", "license", "architecture"):
            decision, _, refs = supply[key]
            references.update(refs)
            if decision is PolicyDecision.PASS:
                evidence[f"readiness.{key}.required"] = True
            elif decision in {PolicyDecision.FAIL, PolicyDecision.EXCEPTION_REQUIRED}:
                evidence[f"readiness.{key}.required"] = False
        return evidence, references

    @staticmethod
    def _bounded_shadow_references(references, evidence_identity):
        """Keep exact primary provenance while committing overflow by its full hash."""
        priority = {
            "release": 0,
            "pipeline-run": 1,
            "image-digest": 2,
            "release-artifact": 3,
            "security-scan": 4,
            "operational-readiness": 5,
            "performance-execution": 6,
            "security-finding": 20,
        }
        ordered = sorted(
            set(references),
            key=lambda value: (priority.get(value.partition(":")[0], 10), value),
        )
        identity_reference = f"governance-evidence:{evidence_identity}"
        return tuple((*ordered[:199], identity_reference))

    def process_release_bundle_shadow(
        self, organization_id, user_id, project_id, bundle
    ):
        """Persist idempotent SHADOW evaluations for configured release targets.

        This observer intentionally skips unassigned scopes and never participates in
        the delivery decision. Existing ENFORCING assignments are also ignored here;
        activation remains a separately controlled operation.
        """
        if self._delivery is None or self._releases is None:
            return ()
        configurations = self._delivery.list_configurations(organization_id, project_id)
        if not configurations:
            return ()
        configuration = configurations[0]
        releases = tuple(
            self._releases.get(organization_id, item.release_id)
            for item in bundle.items
        )
        release_by_component = {
            str(item.component_id): release
            for item, release in zip(bundle.items, releases, strict=True)
        }
        results = []
        contexts = [
            (environment.value, None) for environment in configuration.environments
        ]
        contexts.extend(
            (environment.value, item.component_id)
            for environment in configuration.environments
            for item in bundle.items
        )
        for environment, component_id in contexts:
            scoped_releases = (
                releases
                if component_id is None
                else (release_by_component[str(component_id)],)
            )
            context_evidence, context_references = self._shadow_release_evidence(
                organization_id, project_id, scoped_releases
            )
            resolved = self.resolve(
                organization_id,
                project_id=project_id,
                environment=environment,
                component_id=component_id,
            )
            if not resolved.assignments or any(
                item.enforcement_mode is EnforcementMode.ENFORCING
                for item in resolved.assignments
            ):
                continue
            operational = self._store.latest_operational_readiness(
                organization_id,
                project_id,
                environment,
                component_id,
                bundle.id,
            )
            if operational is None:
                operational = self.evaluate_operational_readiness(
                    organization_id,
                    user_id,
                    project_id=project_id,
                    environment=environment,
                    component_id=component_id,
                    release_bundle_id=bundle.id,
                )
            if operational is not None:
                context_references.add(f"operational-readiness:{operational.id}")
                context_references.update(operational.evidence_references)
                if operational.decision is PolicyDecision.PASS:
                    context_evidence["readiness.operational.required"] = True
                elif operational.decision in {
                    PolicyDecision.FAIL,
                    PolicyDecision.EXCEPTION_REQUIRED,
                }:
                    context_evidence["readiness.operational.required"] = False
            evidence_identity = _hash(
                {
                    "evidence": context_evidence,
                    "references": sorted(context_references),
                }
            )
            context_references = self._bounded_shadow_references(
                context_references, evidence_identity
            )
            evaluations, _ = self._store.list_evaluations(organization_id, 0, 1000)
            evaluation = next(
                (
                    item
                    for item in evaluations
                    if item.subject_type == "release_bundle"
                    and item.subject_id == str(bundle.id)
                    and item.project_id == str(project_id)
                    and item.environment == environment
                    and item.component_id
                    == (str(component_id) if component_id else None)
                    and item.resolved_policy_hash == resolved.identity_hash
                ),
                None,
            )
            if evaluation is None:
                evaluation = self.evaluate(
                    organization_id,
                    user_id,
                    subject_type="release_bundle",
                    subject_id=str(bundle.id),
                    project_id=project_id,
                    environment=environment,
                    component_id=component_id,
                    evidence=context_evidence,
                    evidence_references=context_references,
                )
            snapshots, _ = self._store.list_readiness(
                organization_id, project_id, 0, 1000
            )
            readiness = next(
                (
                    item
                    for item in snapshots
                    if item.release_bundle_id == str(bundle.id)
                    and item.target_environment == environment
                    and item.component_id
                    == (str(component_id) if component_id else None)
                    and f"policy-evaluation:{evaluation.id}"
                    in item.evidence_references
                ),
                None,
            )
            if readiness is None:
                readiness = self.evaluate_release_readiness(
                    organization_id,
                    user_id,
                    project_id=project_id,
                    release_bundle_id=bundle.id,
                    target_environment=environment,
                    component_id=component_id,
                )
            results.append((evaluation, readiness))
        return tuple(results)

    def create_definition(self, organization_id, user_id, **values):
        values = PolicyDefinitionWrite.model_validate(values).model_dump()
        if self._store.find_definition_by_key(organization_id, values["key"]):
            raise ConflictError("governance policy key already exists")
        item = self._store.add_definition(
            PolicyDefinition(
                id=uuid4(),
                organization_id=organization_id,
                created_by_user_id=user_id,
                created_at=_now(),
                **values,
            )
        )
        self._append_ledger(
            organization_id,
            user_id,
            "policy_definition",
            str(item.id),
            "POLICY_DEFINITION_CREATED",
            "CREATED",
            evidence_references=(f"policy:{item.key}",),
        )
        return item

    def list_definitions(self, organization_id, offset=0, limit=100):
        return self._store.list_definitions(organization_id, offset, limit)

    def create_version(self, organization_id, user_id, definition_id, rules):
        definition = self._definition(organization_id, definition_id)
        normalized = tuple(
            rule.model_dump(mode="json")
            for rule in PolicyVersionWrite.model_validate({"rules": rules}).rules
        )
        item = self._store.add_version(
            PolicyVersion(
                id=uuid4(),
                organization_id=organization_id,
                definition_id=definition.id,
                version=self._store.next_version(organization_id, definition.id),
                lifecycle=PolicyLifecycle.DRAFT,
                rules=normalized,
                content_hash=_hash(normalized),
                effective_from=None,
                effective_until=None,
                created_by_user_id=user_id,
                created_at=_now(),
            )
        )
        self._append_ledger(
            organization_id,
            user_id,
            "policy_version",
            str(item.id),
            "POLICY_VERSION_CREATED",
            item.lifecycle.value,
            policy_hash=item.content_hash,
            evidence_references=(
                f"policy-definition:{item.definition_id}",
                f"policy-version:{item.id}",
            ),
        )
        return item

    def list_versions(self, organization_id, definition_id):
        self._definition(organization_id, definition_id)
        return self._store.list_versions(organization_id, definition_id)

    def validate_version(self, organization_id, version_id, user_id=None):
        version = self._version(organization_id, version_id)
        if version.lifecycle is not PolicyLifecycle.DRAFT:
            raise ConflictError("only a draft policy version can be validated")
        for rule in version.rules:
            GovernanceRuleWrite.model_validate(rule)
        item = self._transition(version, PolicyLifecycle.VALIDATED)
        self._append_ledger(
            organization_id,
            user_id or version.created_by_user_id,
            "policy_version",
            str(item.id),
            "POLICY_VERSION_VALIDATED",
            item.lifecycle.value,
            policy_hash=item.content_hash,
            evidence_references=(f"policy-version:{item.id}",),
        )
        return item

    def publish_version(
        self,
        organization_id,
        version_id,
        *,
        effective_from=None,
        effective_until=None,
        user_id=None,
    ):
        window = PolicyPublishWrite.model_validate(
            {"effective_from": effective_from, "effective_until": effective_until}
        )
        effective_from = window.effective_from
        effective_until = window.effective_until
        version = self._version(organization_id, version_id)
        if version.lifecycle is not PolicyLifecycle.VALIDATED:
            raise ConflictError("only a validated policy version can be published")
        if effective_from and effective_until and effective_until <= effective_from:
            raise DomainValidationError("invalid policy effective window")
        item = self._store.transition_version(
            organization_id,
            version.id,
            PolicyLifecycle.PUBLISHED,
            effective_from=effective_from,
            effective_until=effective_until,
            published_at=_now(),
            retired_at=None,
        )
        self._append_ledger(
            organization_id,
            user_id or version.created_by_user_id,
            "policy_version",
            str(item.id),
            "POLICY_VERSION_PUBLISHED",
            item.lifecycle.value,
            policy_hash=item.content_hash,
            evidence_references=(f"policy-version:{item.id}",),
        )
        return item

    def retire_version(self, organization_id, version_id, user_id=None):
        version = self._version(organization_id, version_id)
        if version.lifecycle is not PolicyLifecycle.PUBLISHED:
            raise ConflictError("only a published policy version can be retired")
        item = self._store.transition_version(
            organization_id,
            version.id,
            PolicyLifecycle.RETIRED,
            effective_from=version.effective_from,
            effective_until=version.effective_until,
            published_at=version.published_at,
            retired_at=_now(),
        )
        self._append_ledger(
            organization_id,
            user_id or version.created_by_user_id,
            "policy_version",
            str(item.id),
            "POLICY_VERSION_RETIRED",
            item.lifecycle.value,
            policy_hash=item.content_hash,
            evidence_references=(f"policy-version:{item.id}",),
        )
        return item

    def create_assignment(self, organization_id, user_id, **values):
        values = PolicyAssignmentWrite.model_validate(values).model_dump()
        definition = self._definition(organization_id, values["definition_id"])
        version = self._version(organization_id, values["version_id"])
        if (
            version.definition_id != definition.id
            or version.lifecycle is not PolicyLifecycle.PUBLISHED
        ):
            raise DomainValidationError(
                "assignment requires a published version of its definition"
            )
        project_id = str(values.get("project_id")) if values.get("project_id") else None
        component_id = (
            str(values.get("component_id")) if values.get("component_id") else None
        )
        if project_id and self._projects:
            self._projects.get_for_organization(UUID(project_id), organization_id)
        item = PolicyAssignment(
            id=uuid4(),
            organization_id=organization_id,
            definition_id=definition.id,
            version_id=version.id,
            scope=values["scope"],
            project_id=project_id,
            environment=values.get("environment"),
            component_id=component_id,
            mandatory=values.get("mandatory", False),
            enforcement_mode=EnforcementMode.SHADOW,
            created_by_user_id=user_id,
            created_at=_now(),
        )
        if self._store.find_assignment_conflict(item):
            raise ConflictError("a policy assignment already exists at this scope")
        item = self._store.add_assignment(item)
        self._append_ledger(
            organization_id,
            user_id,
            "policy_assignment",
            str(item.id),
            "POLICY_ASSIGNMENT_CREATED",
            item.enforcement_mode.value,
            policy_hash=version.content_hash,
            evidence_references=(
                f"policy-definition:{item.definition_id}",
                f"policy-version:{item.version_id}",
            ),
        )
        return item

    def list_assignments(self, organization_id):
        return self._store.list_assignments(organization_id)

    def list_framework_catalog(self):
        return catalog()

    def governance_control_catalog(self):
        return control_catalog()

    def create_framework_selection(self, organization_id, user_id, **values):
        payload = ComplianceFrameworkSelectionWrite.model_validate(values)
        definition = framework(payload.framework_key)
        if definition is None:
            raise DomainValidationError("unsupported compliance framework")
        unknown = sorted(set(payload.policy_keys) - set(definition["policy_keys"]))
        if unknown:
            raise DomainValidationError(
                "framework policy pack contains unsupported policy keys"
            )
        project_id = str(payload.project_id) if payload.project_id else None
        component_id = str(payload.component_id) if payload.component_id else None
        if project_id and self._projects:
            self._projects.get_for_organization(UUID(project_id), organization_id)
        for current in self._store.list_framework_selections(organization_id):
            if (
                current.framework_key == payload.framework_key
                and current.scope is payload.scope
                and current.project_id == project_id
                and current.environment == payload.environment
                and current.component_id == component_id
            ):
                raise ConflictError("framework selection already exists at this scope")
        item = self._store.add_framework_selection(
            ComplianceFrameworkSelection(
                id=uuid4(),
                organization_id=organization_id,
                framework_key=payload.framework_key,
                catalog_version=CATALOG_VERSION,
                scope=payload.scope,
                project_id=project_id,
                environment=payload.environment,
                component_id=component_id,
                policy_keys=tuple(payload.policy_keys),
                enforcement_mode=EnforcementMode.SHADOW,
                created_by_user_id=user_id,
                created_at=_now(),
            )
        )
        self._append_ledger(
            organization_id,
            user_id,
            "compliance_framework_selection",
            str(item.id),
            "FRAMEWORK_SHADOW_CONFIGURED",
            "SHADOW",
            evidence_references=(
                f"framework:{item.framework_key}@{item.catalog_version}",
            ),
        )
        return item

    def list_framework_selections(self, organization_id):
        return self._store.list_framework_selections(organization_id)

    def delete_framework_selection(self, organization_id, selection_id):
        if not self._store.delete_framework_selection(organization_id, selection_id):
            raise EntityNotFoundError("compliance framework selection", selection_id)
        return None

    def framework_coverage(self, organization_id, selection_id):
        selection = self._store.get_framework_selection(organization_id, selection_id)
        if selection is None:
            raise EntityNotFoundError("compliance framework selection", selection_id)
        definition = framework(selection.framework_key)
        if definition is None:
            raise DomainValidationError("framework catalog entry is unavailable")
        definitions, _ = self._store.list_definitions(organization_id, 0, 1000)
        by_key = {item.key: item for item in definitions}
        assignments = self._store.list_assignments(organization_id)
        evaluations, _ = self._store.list_evaluations(organization_id, 0, 1000)
        controls = []
        covered = 0
        for policy_key in definition["policy_keys"]:
            policy = by_key.get(policy_key)
            versions = (
                self._store.list_versions(organization_id, policy.id) if policy else ()
            )
            published = next(
                (
                    item
                    for item in versions
                    if item.lifecycle is PolicyLifecycle.PUBLISHED
                ),
                None,
            )
            matching_assignments = [
                item
                for item in assignments
                if policy
                and item.definition_id == policy.id
                and item.enforcement_mode is EnforcementMode.SHADOW
                and self._matches(
                    item,
                    selection.project_id,
                    selection.environment,
                    selection.component_id,
                )
            ]
            effective_assignments = []
            for assignment in matching_assignments:
                assigned_version = self._store.get_version(
                    organization_id, assignment.version_id
                )
                if (
                    assigned_version
                    and assigned_version.definition_id == policy.id
                    and self._effective(assigned_version, _now())
                ):
                    effective_assignments.append((assignment, assigned_version))
            selected = policy_key in selection.policy_keys
            if selected and effective_assignments:
                status = "COVERED"
                covered += 1
            elif selected and (policy or published or matching_assignments):
                status = "PARTIAL"
            else:
                status = "MISSING"
            evidence = [
                item
                for item in evaluations
                if policy
                and any(
                    row.get("definition_id") == str(policy.id)
                    for row in item.resolved_policies
                )
                and self._matches(
                    selection,
                    item.project_id,
                    item.environment,
                    item.component_id,
                )
            ]
            current_policy_identities = {
                (str(assignment.id), str(version.id))
                for assignment, version in effective_assignments
            }
            evidence = [
                item
                for item in evidence
                if any(
                    (
                        row.get("assignment_id"),
                        row.get("version_id"),
                    )
                    in current_policy_identities
                    for row in item.resolved_policies
                )
            ]
            references = sorted(
                {ref for item in evidence for ref in item.evidence_references}
            )
            assigned_versions = sorted(
                (version for _, version in effective_assignments),
                key=lambda item: item.version,
                reverse=True,
            )
            controls.append(
                {
                    "policy_key": policy_key,
                    "references": list(definition["references"]),
                    "definition_id": policy.id if policy else None,
                    "published_version_id": (
                        assigned_versions[0].id
                        if assigned_versions
                        else published.id if published else None
                    ),
                    "assignment_ids": [
                        item.id for item, _ in effective_assignments
                    ],
                    "status": status,
                    "evidence_status": "AVAILABLE" if references else "UNAVAILABLE",
                    "evidence_references": references,
                }
            )
        total = len(controls)
        return {
            "selection": selection,
            "framework": definition,
            "coverage_percent": round((covered / total) * 100) if total else 0,
            "covered_controls": covered,
            "total_controls": total,
            "controls": controls,
            "disclaimer": definition["disclaimer"],
        }

    def activate_assignment(self, organization_id, assignment_id, user_id):
        item = self._store.activate_assignment(
            organization_id, assignment_id, user_id, _now()
        )
        if item is None:
            raise EntityNotFoundError("governance policy assignment", assignment_id)
        version = self._version(organization_id, item.version_id)
        self._append_ledger(
            organization_id,
            user_id,
            "policy_assignment",
            str(item.id),
            "POLICY_ASSIGNMENT_ACTIVATED",
            item.enforcement_mode.value,
            policy_hash=version.content_hash,
            evidence_references=(f"policy-version:{item.version_id}",),
        )
        return item

    def resolve(
        self,
        organization_id,
        *,
        project_id=None,
        environment=None,
        component_id=None,
        at=None,
    ):
        at = at or _now()
        project = str(project_id) if project_id else None
        component = str(component_id) if component_id else None
        matches = []
        for assignment in self._store.list_assignments(organization_id):
            if not self._matches(assignment, project, environment, component):
                continue
            version = self._store.get_version(organization_id, assignment.version_id)
            if version and self._effective(version, at):
                matches.append((assignment, version))
        selected = []
        for definition_id in sorted(
            {item[0].definition_id for item in matches}, key=str
        ):
            group = [item for item in matches if item[0].definition_id == definition_id]
            mandatory = [item for item in group if item[0].mandatory]
            optional = [item for item in group if not item[0].mandatory]
            selected.extend(mandatory)
            if optional:
                selected.append(
                    max(
                        optional,
                        key=lambda item: (_SCOPE_RANK[item[0].scope], str(item[0].id)),
                    )
                )
        unique = {(a.id, v.id): (a, v) for a, v in selected}
        ordered = sorted(
            unique.values(),
            key=lambda item: (
                str(item[0].definition_id),
                _SCOPE_RANK[item[0].scope],
                str(item[0].id),
            ),
        )
        identity = [
            {
                "assignment_id": str(a.id),
                "version_id": str(v.id),
                "content_hash": v.content_hash,
                "mode": a.enforcement_mode.value,
                "mandatory": a.mandatory,
            }
            for a, v in ordered
        ]
        return ResolvedPolicy(
            assignments=tuple(a for a, _ in ordered),
            versions=tuple(v for _, v in ordered),
            identity_hash=_hash(identity),
        )

    def evaluate(
        self,
        organization_id,
        user_id,
        *,
        subject_type,
        subject_id,
        evidence,
        evidence_references=(),
        project_id=None,
        environment=None,
        component_id=None,
    ):
        payload = PolicyEvaluationWrite.model_validate(
            {
                "subject_type": subject_type,
                "subject_id": subject_id,
                "project_id": project_id,
                "environment": environment,
                "component_id": component_id,
                "evidence": evidence,
                "evidence_references": list(evidence_references),
            }
        )
        subject_type = payload.subject_type
        subject_id = payload.subject_id
        project_id = payload.project_id
        environment = payload.environment
        component_id = payload.component_id
        evidence = payload.evidence
        evidence_references = payload.evidence_references
        if project_id and self._projects:
            self._projects.get_for_organization(project_id, organization_id)
        resolved = self.resolve(
            organization_id,
            project_id=project_id,
            environment=environment,
            component_id=component_id,
        )
        outcomes = []
        policies = []
        for assignment, version in zip(
            resolved.assignments, resolved.versions, strict=True
        ):
            rule_results = [
                self._evaluate_rule(rule, evidence) for rule in version.rules
            ]
            decision = max(rule_results, key=lambda value: _DECISION_RANK[value])
            outcomes.append((assignment, decision))
            policies.append(
                {
                    "assignment_id": str(assignment.id),
                    "definition_id": str(assignment.definition_id),
                    "version_id": str(version.id),
                    "version": version.version,
                    "content_hash": version.content_hash,
                    "scope": assignment.scope.value,
                    "mandatory": assignment.mandatory,
                    "mode": assignment.enforcement_mode.value,
                    "decision": decision.value,
                }
            )
        if outcomes:
            decision = max(
                (value for _, value in outcomes),
                key=lambda value: _DECISION_RANK[value],
            )
            enforcing = [
                value
                for assignment, value in outcomes
                if assignment.enforcement_mode is EnforcementMode.ENFORCING
            ]
            enforced = (
                max(enforcing, key=lambda value: _DECISION_RANK[value])
                if enforcing
                else None
            )
            reasons = sorted(
                {
                    rule["reason_code"]
                    for version in resolved.versions
                    for rule in version.rules
                    if self._evaluate_rule(rule, evidence) is not PolicyDecision.PASS
                }
            )
        else:
            decision, enforced, reasons = (
                PolicyDecision.UNAVAILABLE,
                None,
                ["GOV_NO_APPLICABLE_POLICY"],
            )
        item = self._store.add_evaluation(
            PolicyEvaluation(
                id=uuid4(),
                organization_id=organization_id,
                subject_type=subject_type,
                subject_id=subject_id,
                project_id=str(project_id) if project_id else None,
                environment=environment,
                component_id=str(component_id) if component_id else None,
                decision=decision,
                enforced_decision=enforced,
                resolved_policy_hash=resolved.identity_hash,
                resolved_policies=tuple(policies),
                reason_codes=tuple(reasons),
                evidence_references=tuple(sorted(set(evidence_references))),
                evaluated_by_user_id=user_id,
                evaluated_at=_now(),
            )
        )
        self._append_ledger(
            organization_id,
            user_id,
            "policy_evaluation",
            str(item.id),
            "POLICY_EVALUATED",
            item.decision.value,
            policy_hash=item.resolved_policy_hash,
            evidence_references=item.evidence_references,
        )
        return item

    def list_evaluations(self, organization_id, offset=0, limit=100):
        return self._store.list_evaluations(organization_id, offset, limit)

    def create_risk_profile(self, organization_id, user_id, **values):
        payload = RiskProfileWrite.model_validate(values)
        configuration = payload.model_dump(mode="json")
        return self._store.add_risk_profile(
            RiskProfile(
                id=uuid4(),
                organization_id=organization_id,
                key=payload.key,
                version=self._store.next_risk_profile_version(
                    organization_id, payload.key
                ),
                configuration=configuration,
                content_hash=_hash(configuration),
                created_by_user_id=user_id,
                created_at=_now(),
            )
        )

    def list_risk_profiles(self, organization_id, offset=0, limit=100):
        return self._store.list_risk_profiles(organization_id, offset, limit)

    def list_risk_assessments(
        self, organization_id, project_id=None, offset=0, limit=100
    ):
        if project_id is not None and self._projects:
            self._projects.get_for_organization(project_id, organization_id)
        return self._store.list_risk_assessments(
            organization_id, project_id, offset, limit
        )

    def _risk_security_snapshot(self, organization_id, payload):
        """Resolve security evidence only from runs bound to the risk subject."""
        if (
            self._security is None
            or not hasattr(self._security, "snapshot_for_runs")
            or self._delivery is None
            or self._releases is None
        ):
            return None

        bundle_id = payload.subject_id if payload.subject_type == "release" else None
        component_ids = None
        if payload.subject_type == "change":
            try:
                change = self._store.get_change(
                    organization_id, UUID(payload.subject_id)
                )
            except ValueError:
                change = None
            if change is None or change.project_id != str(payload.project_id):
                return None
            bundle_id = change.release_bundle_id
            component_ids = set(change.component_ids)
        elif payload.subject_type == "deployment":
            deployment = next(
                (
                    item
                    for item in self._delivery.list_deployments(
                        organization_id, payload.project_id
                    )
                    if str(item.id) == payload.subject_id
                ),
                None,
            )
            if deployment is None:
                return None
            bundle_id = str(deployment.bundle_id)
            component_ids = {str(item) for item in deployment.component_ids}
        if bundle_id is None:
            return None

        bundle = next(
            (
                item
                for item in self._delivery.list_bundles(
                    organization_id, payload.project_id
                )
                if str(item.id) == bundle_id
            ),
            None,
        )
        if bundle is None:
            return None
        items = tuple(
            item
            for item in bundle.items
            if component_ids is None or str(item.component_id) in component_ids
        )
        run_ids = tuple(
            self._releases.get(organization_id, item.release_id).run_id
            for item in items
        )
        if not run_ids:
            return None
        return self._security.snapshot_for_runs(
            organization_id, payload.project_id, run_ids
        )

    def assess_risk(self, organization_id, user_id, **values):
        payload = RiskAssessmentWrite.model_validate(values)
        if self._projects:
            self._projects.get_for_organization(payload.project_id, organization_id)
        profile = self._store.get_risk_profile(organization_id, payload.profile_id)
        if profile is None:
            raise EntityNotFoundError("governance risk profile", payload.profile_id)
        evidence = payload.model_dump(
            mode="json",
            exclude={
                "profile_id",
                "project_id",
                "subject_type",
                "subject_id",
                "evidence_references",
            },
        )
        evidence_references = list(payload.evidence_references)
        snapshot = self._risk_security_snapshot(organization_id, payload)
        if snapshot is not None:
            if snapshot["scans_total"]:
                findings = snapshot["findings"]
                evidence["security_findings"] = {
                    "critical": sum(
                        item.severity.upper() == "CRITICAL" for item in findings
                    ),
                    "high": sum(item.severity.upper() == "HIGH" for item in findings),
                }
                evidence_references.extend(
                    f"security-scan:{item.id}" for item in snapshot["scans"]
                )
            else:
                evidence["security_findings"] = None
        missing = [
            key
            for key in profile.configuration["required_evidence"]
            if evidence.get(key) is None
        ]
        reasons = []
        if missing:
            level, score = RiskLevel.UNAVAILABLE, None
            reasons = [
                f"GOV_RISK_EVIDENCE_MISSING_{key.upper()}" for key in sorted(missing)
            ]
        else:
            weights = profile.configuration["weights"]
            score = 0
            impact = {"LOW": 0, "MEDIUM": 1, "HIGH": 2, "CRITICAL": 3}[
                payload.change_impact
            ]
            score += impact * weights.get("change_impact", 0)
            score += (
                weights.get("production", 0) if payload.environment == "prod" else 0
            )
            findings = evidence["security_findings"] or {}
            score += min(
                100,
                findings.get("critical", 0) * weights.get("critical_finding", 0)
                + findings.get("high", 0) * weights.get("high_finding", 0),
            )
            score += (
                weights.get("tests_failed", 0) if payload.tests_passed is False else 0
            )
            score += (
                weights.get("rollback_missing", 0)
                if payload.rollback_ready is False
                else 0
            )
            score = min(100, score)
            thresholds = profile.configuration["thresholds"]
            level = max(
                (
                    item
                    for item in (
                        RiskLevel.LOW,
                        RiskLevel.MEDIUM,
                        RiskLevel.HIGH,
                        RiskLevel.CRITICAL,
                    )
                    if score >= thresholds[item.value]
                ),
                key=lambda item: thresholds[item.value],
            )
            reasons = ["GOV_RISK_DETERMINISTIC_SCORE"]
        item = self._store.add_risk_assessment(
            RiskAssessment(
                id=uuid4(),
                organization_id=organization_id,
                project_id=str(payload.project_id),
                subject_type=payload.subject_type,
                subject_id=payload.subject_id,
                profile_id=profile.id,
                profile_version=profile.version,
                profile_hash=profile.content_hash,
                level=level,
                score=score,
                reason_codes=tuple(reasons),
                evidence_references=tuple(sorted(set(evidence_references))),
                evidence_snapshot_hash=_hash(evidence),
                evaluated_by_user_id=user_id,
                evaluated_at=_now(),
            )
        )
        self._append_ledger(
            organization_id,
            user_id,
            "risk_assessment",
            str(item.id),
            "RISK_EVALUATED",
            level.value,
            risk_level=level,
            evidence_references=item.evidence_references,
        )
        return item

    def create_change(self, organization_id, user_id, **values):
        payload = ChangeRecordWrite.model_validate(values)
        if self._projects:
            self._projects.get_for_organization(payload.project_id, organization_id)
        if self._delivery is not None and payload.release_bundle_id:
            bundles = self._delivery.list_bundles(organization_id, payload.project_id)
            if not any(item.id == payload.release_bundle_id for item in bundles):
                raise EntityNotFoundError(
                    "project release bundle", payload.release_bundle_id
                )
        if self._delivery is not None and payload.deployment_id:
            deployments = self._delivery.list_deployments(
                organization_id, payload.project_id
            )
            if not any(item.id == payload.deployment_id for item in deployments):
                raise EntityNotFoundError("project deployment", payload.deployment_id)
        now = _now()
        item = self._store.add_change(
            ChangeRecord(
                id=uuid4(),
                organization_id=organization_id,
                project_id=str(payload.project_id),
                change_key=f"CHG-{now:%Y%m%d}-{uuid4().hex[:10].upper()}",
                change_type=payload.change_type,
                requester_user_id=user_id,
                reason=payload.reason,
                component_ids=tuple(str(x) for x in payload.component_ids),
                environments=tuple(payload.environments),
                release_bundle_id=str(payload.release_bundle_id)
                if payload.release_bundle_id
                else None,
                deployment_id=str(payload.deployment_id)
                if payload.deployment_id
                else None,
                risk_assessment_id=None,
                deployment_window_start=payload.deployment_window_start,
                deployment_window_end=payload.deployment_window_end,
                rollback_plan=payload.rollback_plan,
                status=ChangeStatus.DRAFT,
                require_separation=payload.require_separation,
                required_quorum=payload.required_quorum,
                eligible_approver_roles=tuple(payload.eligible_approver_roles),
                allow_delegation=payload.allow_delegation,
                approval_expires_at=payload.approval_expires_at,
                created_at=now,
                updated_at=now,
            )
        )
        self._append_ledger(
            organization_id,
            user_id,
            "change",
            str(item.id),
            "CHANGE_CREATED",
            item.status.value,
        )
        return item

    def transition_change(self, organization_id, user_id, change_id, **values):
        payload = ChangeTransitionWrite.model_validate(values)
        item = self._change(organization_id, change_id)
        allowed = {
            ChangeStatus.DRAFT: {ChangeStatus.ASSESSED, ChangeStatus.CANCELLED},
            ChangeStatus.ASSESSED: {
                ChangeStatus.PENDING_APPROVAL,
                ChangeStatus.CANCELLED,
            },
            ChangeStatus.PENDING_APPROVAL: {
                ChangeStatus.REJECTED,
                ChangeStatus.CANCELLED,
            },
            ChangeStatus.APPROVED: {
                ChangeStatus.SCHEDULED,
                ChangeStatus.COMPLETED,
                ChangeStatus.CANCELLED,
            },
            ChangeStatus.SCHEDULED: {ChangeStatus.COMPLETED, ChangeStatus.CANCELLED},
        }
        if payload.status not in allowed.get(item.status, set()):
            raise ConflictError(
                "invalid change transition "
                f"{item.status.value} -> {payload.status.value}"
            )
        if (
            payload.status is ChangeStatus.ASSESSED
            and payload.risk_assessment_id is None
        ):
            raise DomainValidationError("risk assessment is required")
        if payload.status is ChangeStatus.ASSESSED:
            assessment = self._store.get_risk_assessment(
                organization_id, payload.risk_assessment_id
            )
            if assessment is None or assessment.project_id != item.project_id:
                raise DomainValidationError(
                    "risk assessment must belong to the same tenant and project"
                )
            valid_subjects = {str(item.id)}
            if item.release_bundle_id:
                valid_subjects.add(item.release_bundle_id)
            if item.deployment_id:
                valid_subjects.add(item.deployment_id)
            if assessment.subject_id not in valid_subjects:
                raise DomainValidationError(
                    "risk assessment must reference this change, release, or deployment"
                )
        updated = self._store.update_change(
            replace(
                item,
                status=payload.status,
                risk_assessment_id=payload.risk_assessment_id
                or item.risk_assessment_id,
                updated_at=_now(),
            )
        )
        self._append_ledger(
            organization_id,
            user_id,
            "change",
            str(item.id),
            "CHANGE_TRANSITION",
            payload.status.value,
        )
        return updated

    def list_exceptions(
        self,
        organization_id,
        user_id,
        offset=0,
        limit=100,
        project_id=None,
        environment=None,
    ):
        if project_id is not None and self._projects:
            self._projects.get_for_organization(project_id, organization_id)
        rows, total = self._store.list_exceptions(
            organization_id, offset, limit, project_id, environment
        )
        now = _now()
        resolved = []
        for item in rows:
            if (
                item.status in {ExceptionStatus.REQUESTED, ExceptionStatus.APPROVED}
                and item.expires_at <= now
            ):
                item = self._store.update_exception(
                    replace(
                        item,
                        status=ExceptionStatus.EXPIRED,
                        decided_at=now,
                        decision_reason="Automatic expiry",
                    )
                )
                self._append_ledger(
                    organization_id,
                    user_id,
                    "exception",
                    str(item.id),
                    "EXCEPTION_EXPIRED",
                    ExceptionStatus.EXPIRED.value,
                    policy_version_id=item.policy_version_id,
                    policy_hash=item.policy_content_hash,
                )
            resolved.append(item)
        return tuple(resolved), total

    def list_changes(
        self,
        organization_id,
        offset=0,
        limit=100,
        project_id=None,
        environment=None,
    ):
        if project_id is not None and self._projects:
            self._projects.get_for_organization(project_id, organization_id)
        return self._store.list_changes(
            organization_id, offset, limit, project_id, environment
        )

    def request_exception(self, organization_id, user_id, **values):
        with self._decision_lock:
            return self._request_exception(organization_id, user_id, **values)

    def _request_exception(self, organization_id, user_id, **values):
        payload = GovernanceExceptionWrite.model_validate(values)
        change = self._change(organization_id, payload.change_id)
        if payload.scope["project_id"] != change.project_id:
            raise DomainValidationError("exception scope must match the change project")
        if (
            payload.scope.get("release_bundle_id")
            and payload.scope["release_bundle_id"] != change.release_bundle_id
        ):
            raise DomainValidationError(
                "exception release scope must match the immutable change subject"
            )
        version = self._version(organization_id, payload.policy_version_id)
        rule = next(
            (
                rule
                for rule in version.rules
                if rule["reason_code"] == payload.rule_reason_code
            ),
            None,
        )
        if rule is None:
            raise DomainValidationError(
                "exception rule is not part of the exact policy version"
            )
        if rule.get("waivable", True) is False:
            raise DomainValidationError(
                "mandatory non-waivable policy rules cannot be excepted"
            )
        if payload.expires_at <= _now():
            raise DomainValidationError("exception expiry must be in the future")
        # Expire stale active rows before relying on the database's race-safe
        # partial unique index for the new request.
        existing, _ = self.list_exceptions(organization_id, user_id, 0, 1000)
        if any(
            item.change_id == change.id
            and item.policy_version_id == version.id
            and item.rule_reason_code == payload.rule_reason_code
            and item.scope == payload.scope
            and item.status in {ExceptionStatus.REQUESTED, ExceptionStatus.APPROVED}
            and item.expires_at > _now()
            for item in existing
        ):
            raise ConflictError("an active exception already exists for this subject")
        item = self._store.add_exception(
            GovernanceException(
                id=uuid4(),
                organization_id=organization_id,
                project_id=change.project_id,
                change_id=change.id,
                policy_definition_id=version.definition_id,
                policy_version_id=version.id,
                policy_content_hash=version.content_hash,
                rule_reason_code=payload.rule_reason_code,
                release_bundle_id=change.release_bundle_id,
                scope=payload.scope,
                justification=payload.justification,
                compensating_controls=tuple(payload.compensating_controls),
                requested_by_user_id=user_id,
                decided_by_user_id=None,
                status=ExceptionStatus.REQUESTED,
                expires_at=payload.expires_at,
                created_at=_now(),
            )
        )
        self._append_ledger(
            organization_id,
            user_id,
            "exception",
            str(item.id),
            "EXCEPTION_REQUESTED",
            item.status.value,
            policy_version_id=version.id,
            policy_hash=version.content_hash,
        )
        return item

    def decide_exception(
        self, organization_id, user_id, exception_id, decision, reason=""
    ):
        item = self._exception(organization_id, exception_id)
        now = _now()
        if item.expires_at <= now:
            status = ExceptionStatus.EXPIRED
        elif decision == "APPROVE" and item.status is ExceptionStatus.REQUESTED:
            if user_id == item.requested_by_user_id:
                raise ConflictError("requesters cannot approve their own exception")
            status = ExceptionStatus.APPROVED
        elif decision == "REJECT" and item.status is ExceptionStatus.REQUESTED:
            status = ExceptionStatus.REJECTED
        elif decision == "REVOKE" and item.status is ExceptionStatus.APPROVED:
            status = ExceptionStatus.REVOKED
        else:
            raise ConflictError("invalid exception decision")
        updated = self._store.update_exception(
            replace(
                item,
                status=status,
                decided_by_user_id=user_id,
                decided_at=now,
                revoked_at=now
                if status is ExceptionStatus.REVOKED
                else item.revoked_at,
                decision_reason=reason,
            )
        )
        self._append_ledger(
            organization_id,
            user_id,
            "exception",
            str(item.id),
            "EXCEPTION_DECIDED",
            status.value,
            policy_version_id=item.policy_version_id,
            policy_hash=item.policy_content_hash,
        )
        return updated

    def record_governance_approval(
        self,
        organization_id,
        user_id,
        change_id,
        *,
        actor_roles=(),
        **values,
    ):
        with self._decision_lock:
            return self._record_governance_approval(
                organization_id,
                user_id,
                change_id,
                actor_roles=actor_roles,
                **values,
            )

    def _record_governance_approval(
        self,
        organization_id,
        user_id,
        change_id,
        *,
        actor_roles=(),
        **values,
    ):
        payload = GovernanceApprovalWrite.model_validate(values)
        change = self._change(organization_id, change_id)
        now = _now()
        if change.status is not ChangeStatus.PENDING_APPROVAL:
            raise ConflictError("change is not awaiting approval")
        if change.approval_expires_at and change.approval_expires_at <= now:
            raise ConflictError("change approval window has expired")
        if change.require_separation and user_id == change.requester_user_id:
            raise ConflictError("segregation of duties prevents self-approval")
        if not set(actor_roles).intersection(change.eligible_approver_roles):
            raise ConflictError("actor is not eligible to approve this change")
        if payload.delegated_by_user_id is not None:
            if not change.allow_delegation:
                raise ConflictError(
                    "approval delegation is not configured for this change"
                )
            raise ConflictError("no trusted delegation record authorizes this decision")
        subject_hash = _hash(
            {
                "change_id": str(change.id),
                "bundle_id": change.release_bundle_id,
                "components": change.component_ids,
                "environments": change.environments,
            }
        )
        prior = self._store.list_approvals(organization_id, change.id)
        if any(item.actor_user_id == user_id for item in prior):
            raise ConflictError("approver has already decided this change")
        approval = self._store.add_approval(
            GovernanceApproval(
                uuid4(),
                organization_id,
                change.project_id,
                change.id,
                subject_hash,
                payload.decision,
                user_id,
                None,
                payload.reason,
                now,
            )
        )
        approvals = [
            item
            for item in (*prior, approval)
            if item.decision is GovernanceApprovalDecision.APPROVE
        ]
        status = change.status
        if payload.decision is GovernanceApprovalDecision.REJECT:
            status = ChangeStatus.REJECTED
        elif len({item.actor_user_id for item in approvals}) >= change.required_quorum:
            status = ChangeStatus.APPROVED
        if status is not change.status:
            self._store.update_change(replace(change, status=status, updated_at=now))
        self._append_ledger(
            organization_id,
            user_id,
            "change",
            str(change.id),
            "APPROVAL_DECISION",
            payload.decision.value,
        )
        return approval

    def list_governance_approvals(self, organization_id, change_id):
        self._change(organization_id, change_id)
        return self._store.list_approvals(organization_id, change_id)

    def evaluate_release_readiness(self, organization_id, user_id, **values):
        payload = ReleaseReadinessWrite.model_validate(values)
        if self._projects:
            self._projects.get_for_organization(payload.project_id, organization_id)
        if self._delivery is None or self._releases is None:
            raise ConflictError("release readiness evidence providers are unavailable")
        bundle = next(
            (
                item
                for item in self._delivery.list_bundles(
                    organization_id, payload.project_id
                )
                if item.id == payload.release_bundle_id
            ),
            None,
        )
        if bundle is None:
            raise EntityNotFoundError(
                "project release bundle", payload.release_bundle_id
            )
        items = tuple(
            item
            for item in bundle.items
            if payload.component_id is None or item.component_id == payload.component_id
        )
        if not items:
            raise EntityNotFoundError("release bundle component", payload.component_id)
        resolved = self.resolve(
            organization_id,
            project_id=payload.project_id,
            environment=payload.target_environment,
            component_id=payload.component_id,
        )
        policy_hashes = tuple(sorted({item.content_hash for item in resolved.versions}))
        mandatory_defaults = {
            "immutable_image",
            "ci_build",
            "ci_test",
            "security",
            "policy",
            "risk",
            "change",
            "approval",
            "rollback",
            "deployment",
        }
        mandatory = set(mandatory_defaults)
        policy_control_references = {}
        for version in resolved.versions:
            for rule in version.rules:
                control_key = rule.get("readiness_control")
                required = rule.get("readiness_mandatory")
                if control_key is None:
                    evidence_key = str(rule.get("evidence_key", ""))
                    parts = evidence_key.split(".")
                    control_key = (
                        parts[1]
                        if evidence_key.startswith("readiness.") and len(parts) > 1
                        else None
                    )
                    required = True if control_key else None
                if control_key and required is True:
                    mandatory.add(control_key)
                    policy_control_references.setdefault(control_key, set()).add(
                        f"policy-version:{version.id}"
                    )
                elif control_key and required is False:
                    mandatory.discard(control_key)
        controls = []
        references = set()

        def control(key, decision, reason, refs=()):
            refs = tuple(sorted(set(refs)))
            references.update(refs)
            controls.append(
                {
                    "key": key,
                    "mandatory": key in mandatory,
                    "decision": decision.value,
                    "reason_code": reason,
                    "evidence_references": list(refs),
                }
            )

        releases = []
        digest_ok = True
        build_artifacts = {}
        test_artifacts = {}
        for item in items:
            release = self._releases.get(organization_id, item.release_id)
            releases.append(release)
            digest = item.image_digest.removeprefix("sha256:")
            digest_ok &= release.image_digest == digest
            for artifact in release.artifacts:
                references.add(f"release-artifact:{artifact.id}")
            build = tuple(
                artifact
                for artifact in release.artifacts
                if artifact.kind.value == "build_result"
                and not artifact.sanitized_metadata.get("name")
            )
            tests = tuple(
                artifact
                for artifact in release.artifacts
                if artifact.kind.value == "test_result"
                and not artifact.sanitized_metadata.get("name")
            )
            build_artifacts[release.id] = build
            test_artifacts[release.id] = tests

        def stage_evidence(artifacts_by_release, prefix):
            refs = tuple(
                f"release-artifact:{artifact.id}"
                for artifacts in artifacts_by_release.values()
                for artifact in artifacts
            )
            if any(not artifacts for artifacts in artifacts_by_release.values()):
                return (
                    PolicyDecision.UNAVAILABLE,
                    f"GOV_READINESS_{prefix}_EVIDENCE_MISSING",
                    refs,
                )
            statuses = {
                str(artifact.sanitized_metadata.get("status", "")).upper()
                for artifacts in artifacts_by_release.values()
                for artifact in artifacts
            }
            if statuses & {"FAILED", "FAIL", "ERROR", "CANCELLED"}:
                return (
                    PolicyDecision.FAIL,
                    f"GOV_READINESS_{prefix}_FAILED",
                    refs,
                )
            if statuses == {"PASSED"}:
                return (
                    PolicyDecision.PASS,
                    f"GOV_READINESS_{prefix}_PASSED",
                    refs,
                )
            return (
                PolicyDecision.UNAVAILABLE,
                f"GOV_READINESS_{prefix}_EVIDENCE_UNAVAILABLE",
                refs,
            )

        build_decision, build_reason, build_refs = stage_evidence(
            build_artifacts, "BUILD"
        )
        test_decision, test_reason, test_refs = stage_evidence(test_artifacts, "TEST")
        release_refs = tuple(f"release:{item.id}" for item in releases)
        control(
            "immutable_image",
            PolicyDecision.PASS if digest_ok else PolicyDecision.FAIL,
            "GOV_READINESS_DIGEST_VERIFIED"
            if digest_ok
            else "GOV_READINESS_DIGEST_MISMATCH",
            release_refs,
        )
        control(
            "ci_build",
            build_decision,
            build_reason,
            build_refs,
        )
        control(
            "ci_test",
            test_decision,
            test_reason,
            test_refs,
        )
        for key, (decision_value, reason, refs) in self._readiness_supply_chain(
            releases
        ).items():
            control(key, decision_value, reason, refs)
        (
            security_decision,
            security_reason,
            security_refs,
            scanner_controls,
            severity_controls,
        ) = self._readiness_security(
            organization_id,
            payload.project_id,
            tuple(item.run_id for item in releases),
        )
        control("security", security_decision, security_reason, security_refs)
        for key, (decision_value, reason, refs) in scanner_controls.items():
            control(key, decision_value, reason, refs)
        for key, (decision_value, reason, refs) in severity_controls.items():
            control(key, decision_value, reason, refs)
        quality_artifacts_by_release = {
            release.id: tuple(
                artifact
                for artifact in release.artifacts
                if artifact.kind.value == "test_result"
                and artifact.sanitized_metadata.get("definition_id")
                in {
                    "ruff_lint_format",
                    "mypy_type_check",
                    "eslint",
                    "typescript_type_check",
                }
            )
            for release in releases
        }
        quality_artifacts = tuple(
            artifact
            for artifacts in quality_artifacts_by_release.values()
            for artifact in artifacts
        )
        quality_refs = tuple(
            f"release-artifact:{artifact.id}" for artifact in quality_artifacts
        )
        quality_missing = any(
            not artifacts for artifacts in quality_artifacts_by_release.values()
        )
        quality_failed = any(
            str(artifact.sanitized_metadata.get("status", "")).upper() != "PASSED"
            for artifact in quality_artifacts
        )
        control(
            "code_quality",
            PolicyDecision.FAIL
            if quality_failed
            else PolicyDecision.PASS
            if not quality_missing and quality_artifacts
            else PolicyDecision.UNAVAILABLE,
            "GOV_READINESS_CODE_QUALITY_FAILED"
            if quality_failed
            else "GOV_READINESS_CODE_QUALITY_PASSED"
            if not quality_missing and quality_artifacts
            else "GOV_READINESS_CODE_QUALITY_UNAVAILABLE",
            quality_refs,
        )
        coverage_artifacts = {
            release.id: tuple(
                artifact
                for artifact in release.artifacts
                if artifact.kind.value == "test_result"
                and artifact.sanitized_metadata.get("name")
                in {"coverage.xml", "coverage-summary.json"}
            )
            for release in releases
        }
        coverage_refs = tuple(
            f"release-artifact:{artifact.id}"
            for artifacts in coverage_artifacts.values()
            for artifact in artifacts
        )
        policy_coverage_thresholds = tuple(
            float(rule["expected"])
            for version in resolved.versions
            for rule in version.rules
            if rule.get("readiness_control") == "unit_test_coverage"
            and rule.get("operator") == "GTE"
            and isinstance(rule.get("expected"), (int, float))
            and not isinstance(rule.get("expected"), bool)
            and 0 < float(rule["expected"]) <= 100
        )
        policy_coverage_refs = tuple(
            f"policy-version:{version.id}"
            for version in resolved.versions
            if any(
                rule.get("readiness_control") == "unit_test_coverage"
                and rule.get("operator") == "GTE"
                and isinstance(rule.get("expected"), (int, float))
                and not isinstance(rule.get("expected"), bool)
                and 0 < float(rule["expected"]) <= 100
                for rule in version.rules
            )
        )

        def effective_coverage_threshold(artifact):
            configured = artifact.sanitized_metadata.get("coverage_threshold")
            thresholds = list(policy_coverage_thresholds)
            if (
                isinstance(configured, (int, float))
                and not isinstance(configured, bool)
                and 0 < float(configured) <= 100
            ):
                thresholds.append(float(configured))
            return max(thresholds) if thresholds else None

        coverage_missing = any(
            not artifacts for artifacts in coverage_artifacts.values()
        )
        coverage_invalid = any(
            artifact.sanitized_metadata.get("coverage_status") != "VALID"
            for artifacts in coverage_artifacts.values()
            for artifact in artifacts
        )
        coverage_threshold_missing = any(
            effective_coverage_threshold(artifact) is None
            for artifacts in coverage_artifacts.values()
            for artifact in artifacts
        )
        coverage_failed = any(
            effective_coverage_threshold(artifact) is not None
            and isinstance(
                artifact.sanitized_metadata.get("coverage_percent"), (int, float)
            )
            and float(artifact.sanitized_metadata["coverage_percent"])
            < effective_coverage_threshold(artifact)
            for artifacts in coverage_artifacts.values()
            for artifact in artifacts
        )
        if coverage_missing:
            coverage_decision = PolicyDecision.UNAVAILABLE
            coverage_reason = "GOV_READINESS_COVERAGE_EVIDENCE_MISSING"
        elif coverage_invalid:
            coverage_decision = PolicyDecision.UNAVAILABLE
            coverage_reason = "GOV_READINESS_COVERAGE_EVIDENCE_INVALID"
        elif coverage_threshold_missing:
            coverage_decision = PolicyDecision.UNAVAILABLE
            coverage_reason = "GOV_READINESS_COVERAGE_THRESHOLD_UNAVAILABLE"
        elif coverage_failed:
            coverage_decision = PolicyDecision.FAIL
            coverage_reason = "GOV_READINESS_COVERAGE_THRESHOLD_FAILED"
        else:
            coverage_decision = PolicyDecision.PASS
            coverage_reason = "GOV_READINESS_COVERAGE_THRESHOLD_PASSED"
        control(
            "unit_test_coverage",
            coverage_decision,
            coverage_reason,
            (*coverage_refs, *policy_coverage_refs),
        )
        api_artifacts_by_release = {
            release.id: tuple(
                artifact
                for artifact in release.artifacts
                if artifact.kind.value == "test_result"
                and (
                    artifact.sanitized_metadata.get("definition_id")
                    in {"api_regression", "critical_api_regression", "contract_test"}
                    or artifact.sanitized_metadata.get("name")
                    in {"api-regression.json", "contract-test.xml"}
                )
            )
            for release in releases
        }
        api_decision, api_reason, api_refs = stage_evidence(
            api_artifacts_by_release, "API_REGRESSION"
        )
        control("api_regression", api_decision, api_reason, api_refs)
        uat_decision, uat_reason, uat_refs = self._readiness_uat_signoff(
            organization_id,
            payload.project_id,
            bundle.id,
            items,
        )
        control("uat", uat_decision, uat_reason, uat_refs)
        changes, _ = self._store.list_changes(organization_id, 0, 1000)
        change = next(
            (
                item
                for item in changes
                if item.project_id == str(payload.project_id)
                and item.release_bundle_id == str(bundle.id)
                and payload.target_environment in item.environments
            ),
            None,
        )
        exceptions = self._active_readiness_exceptions(
            organization_id,
            str(bundle.id),
            {item.id for item in resolved.versions},
        )
        evaluations, _ = self._store.list_evaluations(organization_id, 0, 1000)
        policy_evaluation = next(
            (
                item
                for item in evaluations
                if item.subject_type == "release_bundle"
                and item.subject_id == str(bundle.id)
                and item.project_id == str(payload.project_id)
                and item.environment == payload.target_environment
                and item.component_id
                == (str(payload.component_id) if payload.component_id else None)
                and item.resolved_policy_hash == resolved.identity_hash
            ),
            None,
        )
        policy_decision = (
            policy_evaluation.decision
            if policy_evaluation is not None
            else PolicyDecision.UNAVAILABLE
        )
        policy_reason = (
            "GOV_READINESS_POLICY_PASSED"
            if policy_decision is PolicyDecision.PASS
            else "GOV_READINESS_POLICY_EVALUATION_MISSING"
            if policy_evaluation is None
            else "GOV_READINESS_POLICY_BLOCKED"
        )
        blocking_reasons = (
            set(policy_evaluation.reason_codes)
            if policy_evaluation is not None
            else set()
        )
        excepted_reasons = {item.rule_reason_code for item in exceptions}
        exception_covers_decision = (
            bool(blocking_reasons)
            and blocking_reasons.issubset(excepted_reasons)
        )
        if exception_covers_decision and policy_decision in {
            PolicyDecision.FAIL,
            PolicyDecision.EXCEPTION_REQUIRED,
        }:
            policy_decision = PolicyDecision.PASS
            policy_reason = "GOV_READINESS_EXCEPTION_APPLIED"
        elif exceptions and policy_decision in {
            PolicyDecision.FAIL,
            PolicyDecision.EXCEPTION_REQUIRED,
        }:
            policy_reason = "GOV_READINESS_EXCEPTION_INCOMPLETE"
        control(
            "policy",
            policy_decision,
            policy_reason,
            (
                *(f"exception:{item.id}" for item in exceptions),
                *(
                    (f"policy-evaluation:{policy_evaluation.id}",)
                    if policy_evaluation is not None
                    else ()
                ),
            ),
        )
        if change is None:
            control(
                "change",
                PolicyDecision.UNAVAILABLE,
                "GOV_READINESS_CHANGE_MISSING",
            )
            control("risk", PolicyDecision.UNAVAILABLE, "GOV_READINESS_RISK_MISSING")
            control(
                "approval",
                PolicyDecision.UNAVAILABLE,
                "GOV_READINESS_APPROVAL_MISSING",
            )
            control(
                "rollback",
                PolicyDecision.UNAVAILABLE,
                "GOV_READINESS_ROLLBACK_MISSING",
            )
        else:
            expected_components = {str(item.component_id) for item in items}
            change_components_match = expected_components.issubset(
                set(change.component_ids)
            )
            control(
                "change",
                PolicyDecision.PASS if change_components_match else PolicyDecision.FAIL,
                "GOV_READINESS_CHANGE_LINKED"
                if change_components_match
                else "GOV_READINESS_CHANGE_COMPONENT_MISMATCH",
                (f"change:{change.id}",),
            )
            assessment = (
                self._store.get_risk_assessment(
                    organization_id, change.risk_assessment_id
                )
                if change.risk_assessment_id
                else None
            )
            risk_decision = (
                PolicyDecision.PASS
                if assessment
                and assessment.level not in {RiskLevel.UNAVAILABLE, RiskLevel.CRITICAL}
                else PolicyDecision.FAIL
                if assessment and assessment.level is RiskLevel.CRITICAL
                else PolicyDecision.UNAVAILABLE
            )
            control(
                "risk",
                risk_decision,
                "GOV_READINESS_RISK_ACCEPTABLE"
                if risk_decision is PolicyDecision.PASS
                else "GOV_READINESS_RISK_BLOCKED",
                (f"risk-assessment:{assessment.id}",) if assessment else (),
            )
            approvals = self._store.list_approvals(organization_id, change.id)
            expected_subject_hash = _hash(
                {
                    "change_id": str(change.id),
                    "bundle_id": change.release_bundle_id,
                    "components": change.component_ids,
                    "environments": change.environments,
                }
            )
            approval_ok = (
                change.status
                in {
                    ChangeStatus.APPROVED,
                    ChangeStatus.SCHEDULED,
                    ChangeStatus.COMPLETED,
                }
                and (
                    change.approval_expires_at is None
                    or change.approval_expires_at > _now()
                )
                and len(
                    {
                        item.actor_user_id
                        for item in approvals
                        if item.decision is GovernanceApprovalDecision.APPROVE
                    }
                )
                >= change.required_quorum
                and all(
                    item.subject_hash == expected_subject_hash for item in approvals
                )
            )
            control(
                "approval",
                PolicyDecision.PASS if approval_ok else PolicyDecision.UNAVAILABLE,
                "GOV_READINESS_APPROVAL_QUORUM"
                if approval_ok
                else "GOV_READINESS_APPROVAL_INCOMPLETE",
                tuple(f"governance-approval:{item.id}" for item in approvals),
            )
            rollback_decision = PolicyDecision.UNAVAILABLE
            rollback_reason = "GOV_READINESS_ROLLBACK_PLAN_MISSING"
            rollback_refs: tuple[str, ...] = ()
            if change.rollback_plan.strip():
                rollback_decision, rollback_reason, rollback_refs = (
                    self._readiness_operational_gate(
                        organization_id,
                        payload.project_id,
                        payload.target_environment,
                        {item.component_id for item in items},
                        bundle.id,
                        OperationalEvidenceKind.DR,
                    )
                )
            control(
                "rollback",
                rollback_decision,
                rollback_reason,
                (f"change:{change.id}", *rollback_refs),
            )
        performance_decision = PolicyDecision.UNAVAILABLE
        performance_reason = "GOV_READINESS_PERFORMANCE_UNAVAILABLE"
        performance_refs = ()
        if self._performance is not None and hasattr(
            self._performance, "readiness_for_release"
        ):
            performance_decision, performance_reason, performance_refs = (
                self._performance.readiness_for_release(
                    organization_id,
                    payload.project_id,
                    bundle.id,
                    payload.target_environment,
                    {item.component_id for item in items},
                )
            )
        control(
            "performance",
            performance_decision,
            performance_reason,
            performance_refs,
        )
        deployment_decision, health_decision, deployment_refs = (
            self._readiness_delivery(
                organization_id,
                payload.project_id,
                payload.target_environment,
                {item.component_id for item in items},
                bundle.id,
            )
        )
        control(
            "deployment",
            deployment_decision,
            "GOV_READINESS_TARGET_CONFIGURED"
            if deployment_decision is PolicyDecision.PASS
            else "GOV_READINESS_TARGET_UNAVAILABLE",
            deployment_refs,
        )
        observability_decision, observability_reason, observability_refs = (
            self._readiness_operational_gate(
                organization_id,
                payload.project_id,
                payload.target_environment,
                {item.component_id for item in items},
                bundle.id,
                OperationalEvidenceKind.SRE,
                required_reference_groups=(
                    ("log_refs", "logs_refs"),
                    ("metric_refs", "metrics_refs"),
                    ("trace_refs", "traces_refs"),
                    ("alert_refs", "alerts_refs"),
                    ("slo_refs",),
                ),
            )
        )
        if observability_decision is PolicyDecision.FAIL:
            monitoring_decision = PolicyDecision.FAIL
            monitoring_reason = observability_reason
        elif (
            health_decision is PolicyDecision.PASS
            and observability_decision is PolicyDecision.PASS
        ):
            monitoring_decision = PolicyDecision.PASS
            monitoring_reason = "GOV_READINESS_OBSERVABILITY_READY"
        else:
            monitoring_decision = PolicyDecision.UNAVAILABLE
            monitoring_reason = (
                "GOV_READINESS_HEALTH_UNAVAILABLE"
                if health_decision is not PolicyDecision.PASS
                else observability_reason
            )
        control(
            "monitoring",
            monitoring_decision,
            monitoring_reason,
            tuple(dict.fromkeys((*deployment_refs, *observability_refs))),
        )
        operational = self._store.latest_operational_readiness(
            organization_id,
            payload.project_id,
            payload.target_environment,
            payload.component_id,
            bundle.id,
        )
        control(
            "operational",
            operational.decision if operational else PolicyDecision.UNAVAILABLE,
            "GOV_READINESS_OPERATIONAL_READY"
            if operational and operational.decision is PolicyDecision.PASS
            else "GOV_READINESS_OPERATIONAL_BLOCKED"
            if operational
            else "GOV_READINESS_OPERATIONAL_MISSING",
            (
                (
                    f"operational-readiness:{operational.id}",
                    *operational.evidence_references,
                )
                if operational
                else ()
            ),
        )
        evidence_pack_keys = {
            "ci_build",
            "unit_test_coverage",
            "security_critical",
            "security_high",
            "security_gitleaks",
            "code_quality",
            "license",
            "api_regression",
            "performance",
            "iac",
            "architecture",
            "uat",
            "rollback",
            "monitoring",
        }
        evidence_pack = [item for item in controls if item["key"] in evidence_pack_keys]
        if any(item["decision"] == PolicyDecision.FAIL.value for item in evidence_pack):
            evidence_pack_decision = PolicyDecision.FAIL
            evidence_pack_reason = "GOV_READINESS_EVIDENCE_PACK_INVALID"
        elif all(
            item["decision"] == PolicyDecision.PASS.value for item in evidence_pack
        ):
            evidence_pack_decision = PolicyDecision.PASS
            evidence_pack_reason = "GOV_READINESS_EVIDENCE_PACK_COMPLETE"
        else:
            evidence_pack_decision = PolicyDecision.UNAVAILABLE
            evidence_pack_reason = "GOV_READINESS_EVIDENCE_PACK_INCOMPLETE"
        control(
            "release_evidence",
            evidence_pack_decision,
            evidence_pack_reason,
            tuple(sorted(references)),
        )
        represented = {item["key"] for item in controls}
        for key in sorted(mandatory - represented):
            control(
                key,
                PolicyDecision.UNAVAILABLE,
                "GOV_READINESS_EVIDENCE_UNAVAILABLE",
                policy_control_references.get(key, ()),
            )
        rank = {
            PolicyDecision.PASS: 0,
            PolicyDecision.EXCEPTION_REQUIRED: 1,
            PolicyDecision.UNAVAILABLE: 2,
            PolicyDecision.FAIL: 3,
        }
        mandatory_results = [
            PolicyDecision(item["decision"]) for item in controls if item["mandatory"]
        ]
        decision = max(mandatory_results, key=rank.get)
        blockers = tuple(
            item["key"]
            for item in controls
            if item["mandatory"] and item["decision"] != PolicyDecision.PASS.value
        )
        reasons = tuple(
            item["reason_code"]
            for item in controls
            if item["decision"] != PolicyDecision.PASS.value
        )
        version = self._store.next_readiness_version(
            organization_id,
            payload.project_id,
            bundle.id,
            payload.target_environment,
            payload.component_id,
        )
        snapshot = self._store.add_readiness(
            ReleaseReadinessSnapshot(
                uuid4(),
                organization_id,
                str(payload.project_id),
                str(bundle.id),
                payload.target_environment,
                str(payload.component_id) if payload.component_id else None,
                version,
                decision,
                tuple(controls),
                tuple(sorted(references)),
                policy_hashes,
                blockers,
                reasons,
                not any(
                    assignment.enforcement_mode is EnforcementMode.ENFORCING
                    for assignment in resolved.assignments
                ),
                user_id,
                _now(),
            )
        )
        self._append_ledger(
            organization_id,
            user_id,
            "release_readiness",
            str(snapshot.id),
            "READINESS_EVALUATED",
            decision.value,
            evidence_references=snapshot.evidence_references,
        )
        return snapshot

    def list_release_readiness(
        self,
        organization_id,
        project_id,
        offset=0,
        limit=100,
        environment=None,
    ):
        if self._projects:
            self._projects.get_for_organization(project_id, organization_id)
        return self._store.list_readiness(
            organization_id, project_id, offset, limit, environment
        )

    def get_release_readiness(self, organization_id, item_id):
        item = self._store.get_readiness(organization_id, item_id)
        if item is None:
            raise EntityNotFoundError("release readiness snapshot", item_id)
        return item

    def _readiness_security(self, organization_id, project_id, run_ids):
        if self._security is None:
            return (
                PolicyDecision.UNAVAILABLE,
                "GOV_READINESS_SECURITY_UNAVAILABLE",
                (),
                self._missing_scanner_controls(),
                self._missing_severity_controls(),
            )
        if not hasattr(self._security, "snapshot_for_runs"):
            return (
                PolicyDecision.UNAVAILABLE,
                "GOV_READINESS_SECURITY_EXACT_RUN_UNAVAILABLE",
                (),
                self._missing_scanner_controls(),
                self._missing_severity_controls(),
            )
        snapshot = self._security.snapshot_for_runs(
            organization_id, project_id, run_ids
        )
        refs = tuple(
            (
                *(f"security-scan:{item.id}" for item in snapshot["scans"]),
                *(
                    f"security-finding:{item.id}"
                    for item in snapshot["findings"]
                    if getattr(item, "id", None) is not None
                ),
            )
        )
        if not snapshot["scans_total"]:
            return (
                PolicyDecision.UNAVAILABLE,
                "GOV_READINESS_SECURITY_MISSING",
                refs,
                self._missing_scanner_controls(),
                self._missing_severity_controls(),
            )
        now = _now()
        findings = tuple(snapshot["findings"])

        def active_blocker(item):
            return (
                item.severity.upper() in {"CRITICAL", "HIGH"}
                and item.status.upper() != "RESOLVED"
                and not (
                    item.status.upper() == "EXCEPTION"
                    and item.exception_expires_at is not None
                    and item.exception_expires_at > now
                )
            )

        blocking = any(active_blocker(item) for item in findings) or any(
            item.status.upper() == "FAILED" for item in snapshot["scans"]
        )
        scanner_groups = {
            "security_semgrep": {"semgrep"},
            "security_bandit": {"bandit"},
            "security_gitleaks": {"gitleaks"},
            "security_trivy": {"trivy"},
            "security_dependency": {"pip-audit", "npm-audit"},
        }
        scanner_controls = {}
        for key, names in scanner_groups.items():
            scans = tuple(
                item for item in snapshot["scans"] if item.scanner.casefold() in names
            )
            scanner_findings = tuple(
                item for item in findings if item.scanner.casefold() in names
            )
            scanner_refs = tuple(f"security-scan:{item.id}" for item in scans)
            if not scans:
                scanner_controls[key] = (
                    PolicyDecision.UNAVAILABLE,
                    "GOV_READINESS_SCANNER_EVIDENCE_MISSING",
                    scanner_refs,
                )
            elif any(item.status.upper() == "FAILED" for item in scans) or any(
                active_blocker(item) for item in scanner_findings
            ):
                scanner_controls[key] = (
                    PolicyDecision.FAIL,
                    "GOV_READINESS_SCANNER_BLOCKED",
                    scanner_refs,
                )
            else:
                scanner_controls[key] = (
                    PolicyDecision.PASS,
                    "GOV_READINESS_SCANNER_PASSED",
                    scanner_refs,
                )
        severity_controls = {}
        vulnerability_scanners = {
            "semgrep",
            "bandit",
            "trivy",
            "pip-audit",
            "npm-audit",
        }
        vulnerability_scans = tuple(
            item
            for item in snapshot["scans"]
            if item.scanner.casefold() in vulnerability_scanners
        )
        scans_failed = any(
            item.status.upper() == "FAILED" for item in snapshot["scans"]
        )
        for severity, key in (
            ("CRITICAL", "security_critical"),
            ("HIGH", "security_high"),
        ):
            severity_findings = tuple(
                item
                for item in findings
                if item.severity.upper() == severity and active_blocker(item)
            )
            if not vulnerability_scans:
                severity_controls[key] = (
                    PolicyDecision.UNAVAILABLE,
                    f"GOV_READINESS_{severity}_VULNERABILITY_EVIDENCE_MISSING",
                    refs,
                )
            elif severity_findings:
                severity_controls[key] = (
                    PolicyDecision.FAIL,
                    f"GOV_READINESS_{severity}_VULNERABILITIES_OPEN",
                    refs,
                )
            elif scans_failed:
                severity_controls[key] = (
                    PolicyDecision.UNAVAILABLE,
                    f"GOV_READINESS_{severity}_VULNERABILITY_EVIDENCE_UNAVAILABLE",
                    refs,
                )
            else:
                severity_controls[key] = (
                    PolicyDecision.PASS,
                    f"GOV_READINESS_{severity}_VULNERABILITIES_CLEAR",
                    refs,
                )
        return (
            PolicyDecision.FAIL if blocking else PolicyDecision.PASS,
            "GOV_READINESS_SECURITY_BLOCKED"
            if blocking
            else "GOV_READINESS_SECURITY_PASSED",
            refs,
            scanner_controls,
            severity_controls,
        )

    @staticmethod
    def _missing_scanner_controls():
        return {
            key: (
                PolicyDecision.UNAVAILABLE,
                "GOV_READINESS_SCANNER_EVIDENCE_MISSING",
                (),
            )
            for key in (
                "security_semgrep",
                "security_bandit",
                "security_gitleaks",
                "security_trivy",
                "security_dependency",
            )
        }

    @staticmethod
    def _missing_severity_controls():
        return {
            key: (
                PolicyDecision.UNAVAILABLE,
                "GOV_READINESS_VULNERABILITY_EVIDENCE_MISSING",
                (),
            )
            for key in ("security_critical", "security_high")
        }

    @staticmethod
    def _readiness_supply_chain(releases):
        definitions = {
            "sbom": (
                {"trivy-image-sbom.cdx.json", "sbom-binding.json"},
                {"AVAILABLE", ""},
            ),
            "license": ({"license-compliance.json"}, {"PASS"}),
            "signing": ({"signing.json"}, {"VERIFIED"}),
            "provenance": ({"provenance.json"}, {"AVAILABLE"}),
            "iac": ({"trivy-iac.json"}, {"PASS", "NOT_APPLICABLE", ""}),
            "architecture": ({"architecture-compliance.json"}, {"PASS"}),
        }
        results = {}
        for key, (required_names, passing_statuses) in definitions.items():
            refs = []
            missing = invalid = blocked = review = False
            for release in releases:
                artifacts = {
                    str(item.sanitized_metadata.get("name", "")): item
                    for item in release.artifacts
                    if str(item.sanitized_metadata.get("name", "")) in required_names
                }
                if not required_names.issubset(artifacts):
                    missing = True
                    continue
                for artifact in artifacts.values():
                    refs.append(f"release-artifact:{artifact.id}")
                    metadata = artifact.sanitized_metadata
                    artifact_name = str(metadata.get("name", ""))
                    reference_id = artifact.reference.removeprefix("run-artifact:")
                    try:
                        persisted_reference = (
                            artifact.reference.startswith("run-artifact:")
                            and str(UUID(reference_id)) == reference_id
                        )
                    except ValueError:
                        persisted_reference = False
                    identity_ok = (
                        persisted_reference
                        and metadata.get("run_id") == str(release.run_id)
                        and metadata.get("pipeline_id") == str(release.pipeline_id)
                        and metadata.get("project_id") == str(release.project_id)
                        and metadata.get("commit") == release.source_commit
                        and metadata.get("image_digest") == release.image_reference
                    )
                    if not identity_ok:
                        invalid = True
                        continue
                    status = str(metadata.get("status", "")).upper()
                    if artifact_name != "trivy-image-sbom.cdx.json":
                        evidence_run_id = metadata.get("evidence_run_id")
                        evidence_commit = metadata.get("evidence_commit")
                        if evidence_run_id is None or evidence_commit is None:
                            missing = True
                        elif (
                            evidence_run_id != str(release.run_id)
                            or evidence_commit != release.source_commit
                        ):
                            invalid = True
                    if artifact_name in {
                        "sbom-binding.json",
                        "license-compliance.json",
                        "signing.json",
                    }:
                        evidence_digest = metadata.get("evidence_image_digest")
                        if evidence_digest is None:
                            missing = True
                        elif evidence_digest != release.image_reference:
                            invalid = True
                    if artifact_name == "provenance.json":
                        if not all(
                            (
                                metadata.get("provenance_digest"),
                                metadata.get("provenance_commit"),
                                metadata.get("provenance_run_id"),
                            )
                        ):
                            missing = True
                        elif (
                            metadata["provenance_digest"] != release.image_digest
                            or metadata["provenance_commit"] != release.source_commit
                            or metadata["provenance_run_id"] != str(release.run_id)
                        ):
                            invalid = True
                    if key == "sbom" and artifact_name == "sbom-binding.json":
                        if (
                            status != "AVAILABLE"
                            or not metadata.get("sbom_sha256")
                            or metadata.get("format") != "CycloneDX"
                        ):
                            invalid = True
                    if status in {"FAIL", "FAILED", "DENY"}:
                        blocked = True
                    elif status in {"REVIEW", "EXCEPTION_REQUIRED"}:
                        review = True
                    elif status not in passing_statuses:
                        missing = True
            if invalid or blocked:
                decision = PolicyDecision.FAIL
                reason = (
                    "GOV_READINESS_SUPPLY_CHAIN_INVALID"
                    if invalid
                    else "GOV_READINESS_SUPPLY_CHAIN_BLOCKED"
                )
            elif review:
                decision = PolicyDecision.EXCEPTION_REQUIRED
                reason = "GOV_READINESS_SUPPLY_CHAIN_REVIEW"
            elif missing:
                decision = PolicyDecision.UNAVAILABLE
                reason = "GOV_READINESS_SUPPLY_CHAIN_UNAVAILABLE"
            else:
                decision = PolicyDecision.PASS
                reason = "GOV_READINESS_SUPPLY_CHAIN_VERIFIED"
            results[key] = (decision, reason, tuple(refs))
        return results

    def _active_readiness_exceptions(
        self, organization_id, bundle_id, policy_version_ids
    ):
        rows, _ = self._store.list_exceptions(organization_id, 0, 1000)
        now = _now()
        return tuple(
            item
            for item in rows
            if item.release_bundle_id == bundle_id
            and item.policy_version_id in policy_version_ids
            and item.status is ExceptionStatus.APPROVED
            and item.expires_at > now
        )

    def record_operational_evidence(self, organization_id, user_id, **values):
        payload = OperationalEvidenceWrite.model_validate(values)
        if self._projects:
            self._projects.get_for_organization(payload.project_id, organization_id)
        self._validate_operational_subject(organization_id, payload)
        record_values = {
            "organization_id": str(organization_id),
            "project_id": str(payload.project_id),
            "environment": payload.environment,
            "component_id": str(payload.component_id) if payload.component_id else None,
            "release_bundle_id": (
                str(payload.release_bundle_id) if payload.release_bundle_id else None
            ),
            "kind": payload.kind.value,
            "provider": payload.provider,
            "external_reference": payload.external_reference,
            "payload": payload.payload,
            "observed_at": payload.observed_at.isoformat(),
            "expires_at": (
                payload.expires_at.isoformat() if payload.expires_at else None
            ),
        }
        record = self._store.add_operational_evidence(
            OperationalEvidenceRecord(
                uuid4(),
                organization_id,
                str(payload.project_id),
                payload.environment,
                str(payload.component_id) if payload.component_id else None,
                str(payload.release_bundle_id) if payload.release_bundle_id else None,
                payload.kind,
                payload.provider,
                payload.external_reference,
                payload.payload,
                _hash(record_values),
                payload.observed_at,
                payload.expires_at,
                user_id,
                _now(),
            )
        )
        self._append_ledger(
            organization_id,
            user_id,
            "operational_evidence",
            str(record.id),
            "OPERATIONAL_EVIDENCE_RECORDED",
            evidence_references=(
                f"operational-evidence:{record.id}",
                record.external_reference,
            ),
        )
        return record

    def _validate_operational_subject(self, organization_id, payload) -> None:
        """Validate optional immutable subjects against authorized delivery data."""
        if payload.release_bundle_id is None and payload.component_id is None:
            return
        if self._delivery is None:
            raise ConflictError(
                "operational evidence subject cannot be verified without delivery data"
            )
        bundles = self._delivery.list_bundles(
            organization_id, payload.project_id
        )
        bundle = None
        if payload.release_bundle_id is not None:
            bundle = next(
                (
                    item
                    for item in bundles
                    if item.id == payload.release_bundle_id
                ),
                None,
            )
            if bundle is None:
                raise EntityNotFoundError(
                    "release bundle", payload.release_bundle_id
                )
        if payload.component_id is None:
            return
        if bundle is not None:
            component_ids = {item.component_id for item in bundle.items}
        else:
            configurations = self._delivery.list_configurations(
                organization_id, payload.project_id
            )
            component_ids = {
                component_id
                for configuration in configurations
                for component_id in getattr(configuration, "component_ids", ())
            }
            component_ids.update(
                UUID(str(binding["component_id"]))
                for configuration in configurations
                for binding in getattr(configuration, "bindings", ())
                if binding.get("component_id")
            )
        if payload.component_id not in component_ids:
            raise EntityNotFoundError("component", payload.component_id)

    def list_operational_evidence(
        self, organization_id, project_id, environment, offset=0, limit=100
    ):
        if self._projects:
            self._projects.get_for_organization(project_id, organization_id)
        return self._store.list_operational_evidence(
            organization_id, project_id, environment, offset, limit
        )

    def get_operational_evidence(self, organization_id, item_id):
        item = self._store.get_operational_evidence(organization_id, item_id)
        if item is None:
            raise EntityNotFoundError("operational evidence", item_id)
        return item

    def verify_operational_evidence(self, organization_id, item_id):
        item = self.get_operational_evidence(organization_id, item_id)
        values = {
            "organization_id": str(item.organization_id),
            "project_id": item.project_id,
            "environment": item.environment,
            "component_id": item.component_id,
            "release_bundle_id": item.release_bundle_id,
            "kind": item.kind.value,
            "provider": item.provider,
            "external_reference": item.external_reference,
            "payload": item.payload,
            "observed_at": item.observed_at.isoformat(),
            "expires_at": item.expires_at.isoformat() if item.expires_at else None,
        }
        return item.evidence_hash == _hash(values)

    def governance_traceability(
        self, organization_id, project_id, environment, component_id=None
    ):
        if self._projects:
            self._projects.get_for_organization(project_id, organization_id)
        rows, _ = self._store.list_operational_evidence(
            organization_id, project_id, environment, 0, 1000
        )
        component = str(component_id) if component_id else None
        candidates = [
            item
            for item in rows
            if item.kind is OperationalEvidenceKind.TRACEABILITY
            and item.component_id in {None, component}
        ]
        ordered_candidates = sorted(
            candidates,
            key=lambda item: (item.observed_at, item.component_id == component),
        )
        record = ordered_candidates[-1] if ordered_candidates else None
        current_candidates = [
            item
            for item in ordered_candidates
            if self._operational_record_current(item, _now())
        ]
        payload: dict[str, Any] = {}
        for item in current_candidates or ordered_candidates:
            for key, value in item.payload.items():
                if key.endswith("_refs") and self._reference_list(value):
                    payload[key] = sorted(
                        set(payload.get(key, ())).union(value)
                    )
                else:
                    payload[key] = value

        # Bridge existing immutable delivery records directly into the read model.
        # Provider evidence remains additive; no synthetic business/operational links
        # are created when their authoritative source is absent.
        native_observed_at = None
        native_available = False
        if self._delivery is not None and self._releases is not None:
            bundles = tuple(self._delivery.list_bundles(organization_id, project_id))
            deployments = tuple(
                item
                for item in self._delivery.list_deployments(
                    organization_id, project_id
                )
                if getattr(item.environment, "value", item.environment) == environment
                and (component is None or any(
                    str(value) == component for value in item.component_ids
                ))
            )
            relevant_bundle_ids = {item.bundle_id for item in deployments}
            if bundles and not relevant_bundle_ids:
                relevant_bundle_ids.add(bundles[0].id)
            relevant_bundles = tuple(
                item for item in bundles if item.id in relevant_bundle_ids
            )
            releases = []
            for bundle in relevant_bundles:
                native_observed_at = max(
                    filter(None, (native_observed_at, bundle.created_at))
                )
                for entry in bundle.items:
                    if component is not None and str(entry.component_id) != component:
                        continue
                    releases.append(
                        self._releases.get(organization_id, entry.release_id)
                    )
            native = {
                "commit_refs": [f"commit:{item.source_commit}" for item in releases],
                "pipeline_run_refs": [
                    f"pipeline-run:{item.run_id}" for item in releases
                ],
                "release_refs": [
                    *(f"release:{item.id}" for item in releases),
                    *(f"release-bundle:{item.id}" for item in relevant_bundles),
                ],
                "deployment_refs": [
                    f"deployment:{item.id}" for item in deployments
                ],
                "artifact_refs": [
                    f"release-artifact:{artifact.id}"
                    for item in releases
                    for artifact in item.artifacts
                ],
                "test_refs": [
                    f"release-artifact:{artifact.id}"
                    for item in releases
                    for artifact in item.artifacts
                    if artifact.kind.value == "test_result"
                ],
                "sbom_refs": [
                    f"release-artifact:{artifact.id}"
                    for item in releases
                    for artifact in item.artifacts
                    if "sbom"
                    in str(artifact.sanitized_metadata.get("name", "")).lower()
                ],
                "image_digest_refs": [
                    f"image-digest:sha256:{item.image_digest}" for item in releases
                ],
            }
            run_ids = tuple(item.run_id for item in releases)
            if run_ids and self._security is not None:
                snapshot = (
                    self._security.snapshot_for_runs(
                        organization_id, project_id, run_ids
                    )
                    if hasattr(self._security, "snapshot_for_runs")
                    else self._security.snapshot(
                        organization_id, project_id, 0, 1000
                    )
                )
                native["security_scan_refs"] = [
                    f"security-scan:{item.id}" for item in snapshot["scans"]
                ]
            for key, values in native.items():
                if values:
                    native_available = True
                    payload[key] = sorted(
                        set(payload.get(key, ())).union(values)
                    )

        def refs(*keys):
            values = []
            for key in keys:
                value = payload.get(key)
                if self._reference_list(value):
                    values.extend(value)
            return sorted(set(values))

        stages = (
            ("business_objective", "Business objective", ("business_objective_refs",)),
            ("epic", "Epic / initiative", ("epic_refs",)),
            ("feature", "Feature", ("feature_refs",)),
            ("requirement", "Requirement", ("requirement_refs",)),
            ("architecture", "Architecture / ADR", ("adr_refs",)),
            ("commit", "Source commit", ("commit_refs",)),
            ("build", "Build / pipeline run", ("pipeline_run_refs",)),
            ("test", "Test evidence", ("test_refs",)),
            ("security", "Security scan", ("security_scan_refs",)),
            (
                "artifact",
                "Artifact / SBOM",
                ("artifact_refs", "sbom_refs", "image_digest_refs"),
            ),
            ("release", "Release / change", ("release_refs", "change_refs")),
            ("deployment", "Deployment", ("deployment_refs",)),
            (
                "production_outcome",
                "Production KPI / SLO",
                ("production_kpi_refs", "slo_refs"),
            ),
            (
                "feedback",
                "Incident / feedback / improvement",
                ("incident_refs", "feedback_refs", "improvement_action_refs"),
            ),
        )
        nodes = [
            {
                "key": key,
                "label": label,
                "status": "AVAILABLE" if (values := refs(*keys)) else "NOT_AVAILABLE",
                "references": values,
            }
            for key, label, keys in stages
        ]
        feedback = (
            (
                "incident_rca",
                "Incident/RCA to corrective action",
                ("incident_refs", "rca_refs"),
                ("corrective_action_refs",),
            ),
            (
                "security_remediation",
                "Security finding to remediation",
                ("security_finding_refs",),
                ("security_remediation_refs",),
            ),
            (
                "release_corrective_action",
                "Failed release to corrective action",
                ("failed_release_refs",),
                ("release_corrective_action_refs",),
            ),
            (
                "slo_backlog",
                "SLO breach to engineering backlog",
                ("slo_breach_refs",),
                ("backlog_refs",),
            ),
            (
                "governance_remediation",
                "Governance violation to owned remediation",
                ("governance_violation_refs",),
                ("remediation_owner_refs", "governance_remediation_refs"),
            ),
        )
        feedback_links = []
        for key, label, source_keys, action_keys in feedback:
            sources, actions = refs(*source_keys), refs(*action_keys)
            feedback_links.append(
                {
                    "key": key,
                    "label": label,
                    "status": "LINKED" if sources and actions else "NOT_AVAILABLE",
                    "source_references": sources,
                    "action_references": actions,
                }
            )
        availability = (
            "AVAILABLE"
            if current_candidates or native_available
            else "STALE"
            if record
            else "NOT_AVAILABLE"
        )
        return {
            "project_id": str(project_id),
            "environment": environment,
            "component_id": component,
            "availability": availability,
            "evidence_id": record.id if record else None,
            "observed_at": max(
                filter(
                    None,
                    (
                    *(
                        item.observed_at
                        for item in current_candidates or ordered_candidates
                    ),
                    native_observed_at,
                    ),
                ),
                default=None,
            ),
            "nodes": nodes,
            "feedback_links": feedback_links,
        }

    def governance_kpis(self, organization_id, project_id, environment=None):
        if self._projects:
            self._projects.get_for_organization(project_id, organization_id)
        project = str(project_id)
        evaluations, _ = self._store.list_evaluations(organization_id, 0, 1000)
        evaluations = tuple(
            item
            for item in evaluations
            if item.project_id == project
            and (environment is None or item.environment in {None, environment})
        )
        exceptions, _ = self._store.list_exceptions(organization_id, 0, 1000)
        exceptions = tuple(item for item in exceptions if item.project_id == project)
        risks, _ = self._store.list_risk_assessments(
            organization_id, project_id, 0, 1000
        )
        readiness, _ = self._store.list_readiness(organization_id, project_id, 0, 1000)
        readiness = tuple(
            item
            for item in readiness
            if environment is None or item.target_environment == environment
        )
        now = _now()

        def metric(key, label, value, source, unit=None, available=True):
            return {
                "key": key,
                "label": label,
                "value": value if available else None,
                "unit": unit,
                "availability": "AVAILABLE" if available else "NOT_AVAILABLE",
                "source": source,
            }

        evaluation_available = bool(evaluations)
        policy_passes = sum(
            item.decision is PolicyDecision.PASS for item in evaluations
        )
        audit_findings = sum(
            item.decision in {
                PolicyDecision.FAIL,
                PolicyDecision.EXCEPTION_REQUIRED,
            }
            for item in evaluations
        ) + sum(
            len(item.blockers)
            for item in readiness
            if item.decision is not PolicyDecision.PASS
        )
        audit_available = bool(evaluations or readiness)
        metrics = [
            metric(
                "policy_compliance",
                "Policy compliance",
                round(100 * policy_passes / len(evaluations), 1)
                if evaluations
                else None,
                "governance_policy_evaluations",
                "%",
                evaluation_available,
            ),
            metric(
                "failed_evaluations",
                "Failed governance evaluations",
                sum(item.decision is PolicyDecision.FAIL for item in evaluations),
                "governance_policy_evaluations",
                available=evaluation_available,
            ),
            metric(
                "open_exceptions",
                "Open exceptions",
                sum(
                    item.status in {ExceptionStatus.REQUESTED, ExceptionStatus.APPROVED}
                    and item.expires_at > now
                    for item in exceptions
                ),
                "governance_exceptions",
            ),
            metric(
                "architecture_violations",
                "Architecture violations",
                sum(
                    item.decision is not PolicyDecision.PASS
                    and any(
                        "ARCHITECTURE" in reason or "ADR" in reason
                        for reason in item.reason_codes
                    )
                    for item in evaluations
                ),
                "governance_policy_evaluations",
                available=evaluation_available,
            ),
            metric(
                "audit_findings",
                "Audit findings",
                audit_findings,
                "governance_evaluations_and_readiness",
                available=audit_available,
            ),
            metric(
                "release_readiness",
                "Release readiness",
                round(
                    100
                    * sum(item.decision is PolicyDecision.PASS for item in readiness)
                    / len(readiness),
                    1,
                )
                if readiness
                else None,
                "governance_release_readiness_snapshots",
                "%",
                bool(readiness),
            ),
            metric(
                "risk_distribution",
                "Risk distribution",
                {
                    level.value: sum(item.level is level for item in risks)
                    for level in RiskLevel
                },
                "governance_risk_assessments",
                available=bool(risks),
            ),
        ]
        if self._security is not None:
            security = self._security.snapshot(organization_id, project_id, 0, 1000)
            security_available = security["scans_total"] > 0
            active_findings = sum(
                item.status.upper() not in {"RESOLVED", "CLOSED"}
                for item in security["findings"]
            )
        else:
            security_available, active_findings = False, None
        metrics.append(
            metric(
                "security_findings",
                "Active security findings",
                active_findings,
                "normalized_security_findings",
                available=security_available,
            )
        )
        metrics.append(
            metric(
                "change_failure_rate",
                "Change failure rate",
                None,
                "deployment_incident_correlation",
                "%",
                False,
            )
        )
        operational = ()
        if environment is not None:
            operational, _ = self._store.list_operational_evidence(
                organization_id, project_id, environment, 0, 1000
            )
        current_operational = tuple(
            item for item in operational if self._operational_record_current(item, now)
        )
        sre = next(
            (
                item
                for item in current_operational
                if item.kind is OperationalEvidenceKind.SRE
            ),
            None,
        )
        incident = next(
            (
                item
                for item in current_operational
                if item.kind is OperationalEvidenceKind.INCIDENT
            ),
            None,
        )
        metrics.extend(
            (
                metric(
                    "slo_availability",
                    "Observed availability",
                    sre.payload.get("availability_percent") if sre else None,
                    "operational_sre_evidence",
                    "%",
                    bool(sre and sre.payload.get("availability_percent") is not None),
                ),
                metric(
                    "open_incidents",
                    "Open incidents",
                    incident.payload.get("open_incidents") if incident else None,
                    "operational_incident_evidence",
                    available=bool(
                        incident
                        and isinstance(incident.payload.get("open_incidents"), int)
                        and not isinstance(incident.payload.get("open_incidents"), bool)
                    ),
                ),
            )
        )
        return {
            "project_id": project,
            "environment": environment,
            "generated_at": now,
            "metrics": metrics,
        }

    def evaluate_operational_readiness(self, organization_id, user_id, **values):
        payload = OperationalReadinessWrite.model_validate(values)
        if self._projects:
            self._projects.get_for_organization(payload.project_id, organization_id)
        resolved = self.resolve(
            organization_id,
            project_id=payload.project_id,
            environment=payload.environment,
            component_id=payload.component_id,
        )
        mandatory = {"traceability", "sre", "incident", "dr", "finops"}
        locked = set()
        valid_controls = {"traceability", "sre", "incident", "dr", "finops"}
        for assignment, version in zip(
            resolved.assignments, resolved.versions, strict=True
        ):
            for rule in version.rules:
                key = rule.get("readiness_control")
                required = rule.get("readiness_mandatory")
                if key not in valid_controls:
                    continue
                if required is True:
                    mandatory.add(key)
                    if assignment.mandatory:
                        locked.add(key)
                elif required is False and key not in locked:
                    mandatory.discard(key)
        rows, _ = self._store.list_operational_evidence(
            organization_id, payload.project_id, payload.environment, 0, 1000
        )
        component = str(payload.component_id) if payload.component_id else None
        bundle = str(payload.release_bundle_id) if payload.release_bundle_id else None
        applicable = tuple(
            item
            for item in rows
            if item.component_id in {None, component}
            and item.release_bundle_id in {None, bundle}
        )
        latest = {}
        for kind in OperationalEvidenceKind:
            candidates = [item for item in applicable if item.kind is kind]
            if candidates:
                latest[kind] = max(
                    candidates,
                    key=lambda item: (
                        item.component_id == component,
                        item.release_bundle_id == bundle,
                        item.observed_at,
                    ),
                )
        controls = []
        references = set()
        now = _now()
        for kind, key in (
            (OperationalEvidenceKind.TRACEABILITY, "traceability"),
            (OperationalEvidenceKind.SRE, "sre"),
            (OperationalEvidenceKind.INCIDENT, "incident"),
            (OperationalEvidenceKind.DR, "dr"),
            (OperationalEvidenceKind.FINOPS, "finops"),
        ):
            record = latest.get(kind)
            decision, reason = self._evaluate_operational_record(record, now)
            refs = (
                (f"operational-evidence:{record.id}", record.external_reference)
                if record
                else ()
            )
            references.update(refs)
            controls.append(
                {
                    "key": key,
                    "mandatory": key in mandatory,
                    "decision": decision.value,
                    "reason_code": reason,
                    "evidence_references": list(refs),
                }
            )
        rank = {
            PolicyDecision.PASS: 0,
            PolicyDecision.EXCEPTION_REQUIRED: 1,
            PolicyDecision.UNAVAILABLE: 2,
            PolicyDecision.FAIL: 3,
        }
        mandatory_results = [
            PolicyDecision(item["decision"]) for item in controls if item["mandatory"]
        ]
        decision = max(mandatory_results, key=rank.get)
        blockers = tuple(
            item["key"]
            for item in controls
            if item["mandatory"] and item["decision"] != PolicyDecision.PASS.value
        )
        reasons = tuple(
            item["reason_code"]
            for item in controls
            if item["decision"] != PolicyDecision.PASS.value
        )
        version = self._store.next_operational_readiness_version(
            organization_id,
            payload.project_id,
            payload.environment,
            payload.component_id,
            payload.release_bundle_id,
        )
        snapshot = self._store.add_operational_readiness(
            OperationalReadinessSnapshot(
                uuid4(),
                organization_id,
                str(payload.project_id),
                payload.environment,
                component,
                bundle,
                version,
                decision,
                tuple(controls),
                tuple(sorted(references)),
                tuple(sorted({item.content_hash for item in resolved.versions})),
                blockers,
                reasons,
                True,
                user_id,
                now,
            )
        )
        self._append_ledger(
            organization_id,
            user_id,
            "operational_readiness",
            str(snapshot.id),
            "OPERATIONAL_READINESS_EVALUATED",
            snapshot.decision.value,
            evidence_references=snapshot.evidence_references,
        )
        return snapshot

    def list_operational_readiness(
        self, organization_id, project_id, environment, offset=0, limit=100
    ):
        if self._projects:
            self._projects.get_for_organization(project_id, organization_id)
        return self._store.list_operational_readiness(
            organization_id, project_id, environment, offset, limit
        )

    def get_operational_readiness(self, organization_id, item_id):
        item = self._store.get_operational_readiness(organization_id, item_id)
        if item is None:
            raise EntityNotFoundError("operational readiness snapshot", item_id)
        return item

    @staticmethod
    def _operational_record_current(record, now):
        max_age = record.payload.get("max_age_seconds", 86_400)
        if (
            isinstance(max_age, bool)
            or not isinstance(max_age, int)
            or max_age < 60
            or max_age > 31_536_000
        ):
            return False
        return record.observed_at + timedelta(seconds=max_age) >= now and (
            record.expires_at is None or record.expires_at > now
        )

    @staticmethod
    def _evaluate_operational_record(record, now):
        if record is None:
            return PolicyDecision.UNAVAILABLE, "GOV_OPERATIONAL_EVIDENCE_MISSING"
        max_age = record.payload.get("max_age_seconds", 86_400)
        if isinstance(max_age, bool) or not isinstance(max_age, int) or not (
            60 <= max_age <= 31_536_000
        ):
            return PolicyDecision.UNAVAILABLE, "GOV_OPERATIONAL_FRESHNESS_INVALID"
        if not GovernanceService._operational_record_current(record, now):
            return PolicyDecision.UNAVAILABLE, "GOV_OPERATIONAL_EVIDENCE_STALE"
        data = record.payload
        if record.kind is OperationalEvidenceKind.TRACEABILITY:
            required = (
                "requirement_refs",
                "adr_refs",
                "commit_refs",
                "pipeline_run_refs",
                "artifact_refs",
                "image_digest_refs",
                "release_refs",
                "deployment_refs",
            )
            if not all(
                GovernanceService._reference_list(data.get(key)) for key in required
            ):
                return PolicyDecision.UNAVAILABLE, "GOV_TRACEABILITY_INCOMPLETE"
            return PolicyDecision.PASS, "GOV_TRACEABILITY_LINKED"
        if record.kind is OperationalEvidenceKind.SRE:
            values = GovernanceService._numeric_values(
                data, "slo_target_percent", "sla_target_percent", "availability_percent"
            )
            if values is None or data.get("monitoring_status") != "AVAILABLE":
                return PolicyDecision.UNAVAILABLE, "GOV_SRE_EVIDENCE_UNAVAILABLE"
            slo, sla, actual = values
            if not all(0 <= value <= 100 for value in values):
                return PolicyDecision.UNAVAILABLE, "GOV_SRE_EVIDENCE_INVALID"
            return (
                (PolicyDecision.PASS, "GOV_SRE_OBJECTIVES_MET")
                if actual >= max(slo, sla)
                else (PolicyDecision.FAIL, "GOV_SRE_OBJECTIVES_BREACHED")
            )
        if record.kind is OperationalEvidenceKind.INCIDENT:
            count = data.get("open_incidents")
            if isinstance(count, bool) or not isinstance(count, int) or count < 0:
                return PolicyDecision.UNAVAILABLE, "GOV_INCIDENT_EVIDENCE_UNAVAILABLE"
            if count == 0:
                return PolicyDecision.PASS, "GOV_INCIDENTS_CLEAR"
            complete = all(
                GovernanceService._reference_list(data.get(key))
                for key in ("incident_refs", "rca_refs", "corrective_action_refs")
            )
            return (
                (PolicyDecision.FAIL, "GOV_INCIDENTS_OPEN")
                if complete
                else (PolicyDecision.UNAVAILABLE, "GOV_INCIDENT_RESPONSE_INCOMPLETE")
            )
        if record.kind is OperationalEvidenceKind.DR:
            values = GovernanceService._numeric_values(
                data,
                "rpo_target_minutes",
                "rto_target_minutes",
                "actual_rpo_minutes",
                "actual_rto_minutes",
            )
            if (
                values is None
                or data.get("recovery_verified") is not True
                or not isinstance(data.get("recovery_evidence_ref"), str)
                or not data["recovery_evidence_ref"].strip()
                or any(value < 0 for value in values)
            ):
                return PolicyDecision.UNAVAILABLE, "GOV_DR_VALIDATION_UNAVAILABLE"
            rpo, rto, actual_rpo, actual_rto = values
            return (
                (PolicyDecision.PASS, "GOV_DR_TARGETS_MET")
                if actual_rpo <= rpo and actual_rto <= rto
                else (PolicyDecision.FAIL, "GOV_DR_TARGETS_BREACHED")
            )
        values = GovernanceService._numeric_values(data, "budget_amount", "actual_cost")
        if (
            values is None
            or data.get("cost_status") != "AVAILABLE"
            or not isinstance(data.get("currency"), str)
            or not data["currency"].strip()
            or any(value < 0 for value in values)
        ):
            return PolicyDecision.UNAVAILABLE, "GOV_FINOPS_EVIDENCE_UNAVAILABLE"
        budget, actual = values
        return (
            (PolicyDecision.PASS, "GOV_FINOPS_WITHIN_BUDGET")
            if actual <= budget
            else (PolicyDecision.FAIL, "GOV_FINOPS_BUDGET_EXCEEDED")
        )

    @staticmethod
    def _numeric_values(data, *keys):
        values = tuple(data.get(key) for key in keys)
        if any(
            isinstance(value, bool) or not isinstance(value, (int, float))
            for value in values
        ):
            return None
        return values

    @staticmethod
    def _reference_list(value):
        return (
            isinstance(value, list)
            and bool(value)
            and all(isinstance(item, str) and bool(item.strip()) for item in value)
        )

    def _readiness_delivery(
        self, organization_id, project_id, environment, component_ids, bundle_id
    ):
        configurations = self._delivery.list_configurations(organization_id, project_id)
        latest = configurations[0] if configurations else None
        bindings = (
            {
                str(item.get("component_id"))
                for item in latest.bindings
                if str(item.get("environment")) == environment
            }
            if latest
            else set()
        )
        configured = all(str(item) in bindings for item in component_ids)
        deployments = [
            item
            for item in self._delivery.list_deployments(organization_id, project_id)
            if item.environment.value == environment
            and item.bundle_id == bundle_id
        ]
        refs = tuple(f"deployment:{item.id}" for item in deployments[:25])
        healthy_components = {
            str(record.get("component_id"))
            for deployment in deployments
            for record in deployment.component_records
            if str(record.get("health", "")).upper() == "HEALTHY"
        }
        observed = {str(item) for item in component_ids}.issubset(healthy_components)
        return (
            PolicyDecision.PASS if configured else PolicyDecision.UNAVAILABLE,
            PolicyDecision.PASS if observed else PolicyDecision.UNAVAILABLE,
            refs,
        )

    def _readiness_uat_signoff(
        self, organization_id, project_id, bundle_id, bundle_items
    ):
        """Resolve authorized digest-bound UAT approval without inventing sign-off."""
        if self._delivery is None or not hasattr(self._delivery, "list_approvals"):
            return (
                PolicyDecision.UNAVAILABLE,
                "GOV_READINESS_UAT_SIGNOFF_UNAVAILABLE",
                (),
            )
        deployments = tuple(
            item
            for item in self._delivery.list_deployments(organization_id, project_id)
            if item.bundle_id == bundle_id and item.environment.value == "uat"
        )
        expected_digests = {
            str(item.component_id): item.image_digest for item in bundle_items
        }
        approvals = tuple(
            approval
            for deployment in deployments
            for approval in self._delivery.list_approvals(
                organization_id, project_id, deployment.id
            )
            if approval.gate == "uat"
        )
        if not approvals:
            return (
                PolicyDecision.UNAVAILABLE,
                "GOV_READINESS_UAT_SIGNOFF_UNAVAILABLE",
                tuple(f"deployment:{item.id}" for item in deployments),
            )
        exact = tuple(item for item in approvals if item.digest_map == expected_digests)
        if not exact:
            return (
                PolicyDecision.FAIL,
                "GOV_READINESS_UAT_DIGEST_MISMATCH",
                tuple(f"deployment-approval:{item.id}" for item in approvals),
            )
        latest = max(exact, key=lambda item: item.created_at)
        decision = getattr(latest.decision, "value", str(latest.decision)).upper()
        return (
            PolicyDecision.PASS
            if decision == "APPROVED"
            else PolicyDecision.FAIL,
            "GOV_READINESS_UAT_SIGNOFF_APPROVED"
            if decision == "APPROVED"
            else "GOV_READINESS_UAT_SIGNOFF_REJECTED",
            (f"deployment-approval:{latest.id}",),
        )

    def _readiness_operational_gate(
        self,
        organization_id,
        project_id,
        environment,
        component_ids,
        bundle_id,
        kind,
        *,
        required_reference_groups=(),
    ):
        """Evaluate fresh, integrity-checked evidence bound to the exact release."""
        rows, _ = self._store.list_operational_evidence(
            organization_id, project_id, environment, 0, 1000
        )
        candidates = tuple(
            item
            for item in rows
            if item.kind is kind
            and item.release_bundle_id == str(bundle_id)
            and item.component_id
            in {None, *(str(component_id) for component_id in component_ids)}
        )
        bundle_records = tuple(item for item in candidates if item.component_id is None)
        selected = []
        for component_id in component_ids:
            exact = tuple(
                item
                for item in candidates
                if item.component_id == str(component_id)
            )
            options = exact or bundle_records
            if not options:
                return (
                    PolicyDecision.UNAVAILABLE,
                    f"GOV_READINESS_{kind.value}_EVIDENCE_UNAVAILABLE",
                    tuple(
                        f"operational-evidence:{item.id}" for item in candidates
                    ),
                )
            selected.append(max(options, key=lambda item: item.observed_at))
        selected = list({item.id: item for item in selected}.values())
        references = tuple(
            dict.fromkeys(
                reference
                for item in selected
                for reference in (
                    f"operational-evidence:{item.id}",
                    item.external_reference,
                )
            )
        )
        decisions = []
        now = _now()
        for item in selected:
            if not self.verify_operational_evidence(organization_id, item.id):
                return (
                    PolicyDecision.FAIL,
                    f"GOV_READINESS_{kind.value}_EVIDENCE_TAMPERED",
                    references,
                )
            decision, reason = self._evaluate_operational_record(item, now)
            if required_reference_groups and any(
                not any(
                    self._reference_list(item.payload.get(key)) for key in alternatives
                )
                for alternatives in required_reference_groups
            ):
                decision = PolicyDecision.UNAVAILABLE
                reason = "GOV_READINESS_OBSERVABILITY_SIGNALS_INCOMPLETE"
            decisions.append((decision, reason))
        failed = next(
            (item for item in decisions if item[0] is PolicyDecision.FAIL), None
        )
        unavailable = next(
            (item for item in decisions if item[0] is not PolicyDecision.PASS), None
        )
        if failed:
            return failed[0], failed[1], references
        if unavailable:
            return unavailable[0], unavailable[1], references
        return (
            PolicyDecision.PASS,
            "GOV_READINESS_ROLLBACK_RECOVERY_VERIFIED"
            if kind is OperationalEvidenceKind.DR
            else "GOV_READINESS_OBSERVABILITY_READY",
            references,
        )

    def list_ledger(self, organization_id, offset=0, limit=100):
        return self._store.list_ledger(organization_id, offset, limit)

    def verify_ledger(self, organization_id):
        previous = None
        for item in self._store.list_ledger(organization_id):
            expected = self._ledger_hash(
                item.sequence,
                item.actor_user_id,
                item.subject_type,
                item.subject_id,
                item.event_type,
                item.decision,
                item.policy_version_id,
                item.policy_hash,
                item.risk_level,
                item.evidence_references,
                previous,
                item.created_at,
            )
            if item.previous_hash != previous or item.event_hash != expected:
                return False
            previous = item.event_hash
        return True

    def _change(self, organization_id, item_id):
        item = self._store.get_change(organization_id, item_id)
        if item is None:
            raise EntityNotFoundError("governance change", item_id)
        return item

    def _exception(self, organization_id, item_id):
        item = self._store.get_exception(organization_id, item_id)
        if item is None:
            raise EntityNotFoundError("governance exception", item_id)
        return item

    def _append_ledger(
        self,
        organization_id,
        actor,
        subject_type,
        subject_id,
        event_type,
        decision=None,
        *,
        policy_version_id=None,
        policy_hash=None,
        risk_level=None,
        evidence_references=(),
    ):
        existing = self._store.list_ledger(organization_id)
        sequence = len(existing) + 1
        previous = existing[-1].event_hash if existing else None
        created_at = _now()
        event_hash = self._ledger_hash(
            sequence,
            actor,
            subject_type,
            subject_id,
            event_type,
            decision,
            policy_version_id,
            policy_hash,
            risk_level,
            tuple(evidence_references),
            previous,
            created_at,
        )
        return self._store.add_ledger_event(
            GovernanceLedgerEvent(
                uuid4(),
                organization_id,
                sequence,
                actor,
                subject_type,
                subject_id,
                event_type,
                decision,
                policy_version_id,
                policy_hash,
                risk_level,
                tuple(evidence_references),
                previous,
                event_hash,
                created_at,
            )
        )

    @staticmethod
    def _ledger_hash(
        sequence,
        actor,
        subject_type,
        subject_id,
        event_type,
        decision,
        policy_version_id,
        policy_hash,
        risk_level,
        evidence_references,
        previous_hash,
        created_at,
    ):
        return _hash(
            {
                "sequence": sequence,
                "actor": str(actor),
                "subject_type": subject_type,
                "subject_id": subject_id,
                "event_type": event_type,
                "decision": decision,
                "policy_version_id": str(policy_version_id)
                if policy_version_id
                else None,
                "policy_hash": policy_hash,
                "risk_level": risk_level.value if risk_level else None,
                "evidence": list(evidence_references),
                "previous_hash": previous_hash,
                "created_at": created_at.isoformat(),
            }
        )

    @staticmethod
    def _evaluate_rule(rule, evidence):
        model = GovernanceRuleWrite.model_validate(rule)
        present = (
            model.evidence_key in evidence and evidence[model.evidence_key] is not None
        )
        if not present:
            return PolicyDecision(model.missing_result)
        actual, expected = evidence[model.evidence_key], model.expected
        if model.operator is RuleOperator.EXISTS:
            passed = True
        elif model.operator is RuleOperator.EQUALS:
            if not GovernanceService._compatible(actual, expected):
                return PolicyDecision.UNAVAILABLE
            passed = actual == expected
        elif model.operator is RuleOperator.NOT_EQUALS:
            if not GovernanceService._compatible(actual, expected):
                return PolicyDecision.UNAVAILABLE
            passed = actual != expected
        elif model.operator is RuleOperator.IN:
            compatible = [
                candidate
                for candidate in expected
                if GovernanceService._compatible(actual, candidate)
            ]
            if not compatible:
                return PolicyDecision.UNAVAILABLE
            passed = actual in compatible
        elif model.operator in {RuleOperator.GTE, RuleOperator.LTE}:
            if isinstance(actual, bool) or not isinstance(actual, (int, float)):
                return PolicyDecision.UNAVAILABLE
            passed = (
                actual >= expected
                if model.operator is RuleOperator.GTE
                else actual <= expected
            )
        else:  # closed enum, defensive fail-closed
            return PolicyDecision.UNAVAILABLE
        return PolicyDecision.PASS if passed else PolicyDecision(model.failure_result)

    @staticmethod
    def _compatible(actual, expected):
        numeric = (int, float)
        if isinstance(actual, bool) or isinstance(expected, bool):
            return type(actual) is type(expected)
        if isinstance(actual, numeric) and isinstance(expected, numeric):
            return True
        return type(actual) is type(expected)

    @staticmethod
    def _matches(assignment, project, environment, component):
        if assignment.scope is PolicyScope.ORGANIZATION:
            return True
        if assignment.project_id != project:
            return False
        if assignment.scope is PolicyScope.PROJECT:
            return True
        if assignment.scope is PolicyScope.ENVIRONMENT:
            return assignment.environment == environment
        return assignment.component_id == component and (
            assignment.environment is None or assignment.environment == environment
        )

    @staticmethod
    def _effective(version, at):
        return (
            version.lifecycle is PolicyLifecycle.PUBLISHED
            and (version.effective_from is None or version.effective_from <= at)
            and (version.effective_until is None or at < version.effective_until)
        )

    def _definition(self, organization_id, item_id):
        item = self._store.get_definition(organization_id, item_id)
        if item is None:
            raise EntityNotFoundError("governance policy definition", item_id)
        return item

    def _version(self, organization_id, item_id):
        item = self._store.get_version(organization_id, item_id)
        if item is None:
            raise EntityNotFoundError("governance policy version", item_id)
        return item

    def _transition(self, version, lifecycle):
        return self._store.transition_version(
            version.organization_id,
            version.id,
            lifecycle,
            effective_from=version.effective_from,
            effective_until=version.effective_until,
            published_at=version.published_at,
            retired_at=version.retired_at,
        )
