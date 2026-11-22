from dataclasses import asdict, replace
from uuid import UUID

from sqlalchemy import String, cast, func, select
from sqlalchemy.exc import IntegrityError

from app.core.exceptions import ConflictError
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
    RiskAssessment,
    RiskLevel,
    RiskProfile,
)
from app.models.governance import (
    GovernanceApprovalModel,
    GovernanceChangeRecordModel,
    GovernanceComplianceFrameworkSelectionModel,
    GovernanceExceptionModel,
    GovernanceLedgerEventModel,
    GovernanceOperationalEvidenceModel,
    GovernanceOperationalReadinessModel,
    GovernancePolicyAssignmentModel,
    GovernancePolicyDefinitionModel,
    GovernancePolicyEvaluationModel,
    GovernancePolicyVersionModel,
    GovernanceReleaseReadinessModel,
    GovernanceRiskAssessmentModel,
    GovernanceRiskProfileModel,
)


def _framework_selection(row):
    return ComplianceFrameworkSelection(
        row.id,
        row.organization_id,
        row.framework_key,
        row.catalog_version,
        PolicyScope(row.scope),
        row.project_id,
        row.environment,
        row.component_id,
        tuple(row.policy_keys),
        EnforcementMode(row.enforcement_mode),
        row.created_by_user_id,
        row.created_at,
    )


def _risk_profile(row):
    return RiskProfile(
        row.id,
        row.organization_id,
        row.key,
        row.version,
        row.configuration,
        row.content_hash,
        row.created_by_user_id,
        row.created_at,
    )


def _risk_assessment(row):
    return RiskAssessment(
        row.id,
        row.organization_id,
        row.project_id,
        row.subject_type,
        row.subject_id,
        row.profile_id,
        row.profile_version,
        row.profile_hash,
        RiskLevel(row.level),
        row.score,
        tuple(row.reason_codes),
        tuple(row.evidence_references),
        row.evidence_snapshot_hash,
        row.evaluated_by_user_id,
        row.evaluated_at,
    )


def _change(row):
    return ChangeRecord(
        row.id,
        row.organization_id,
        row.project_id,
        row.change_key,
        row.change_type,
        row.requester_user_id,
        row.reason,
        tuple(row.component_ids),
        tuple(row.environments),
        row.release_bundle_id,
        row.deployment_id,
        row.risk_assessment_id,
        row.deployment_window_start,
        row.deployment_window_end,
        row.rollback_plan,
        ChangeStatus(row.status),
        row.require_separation,
        row.required_quorum,
        tuple(row.eligible_approver_roles),
        row.allow_delegation,
        row.approval_expires_at,
        row.created_at,
        row.updated_at,
    )


def _exception(row):
    return GovernanceException(
        row.id,
        row.organization_id,
        row.project_id,
        row.change_id,
        row.policy_definition_id,
        row.policy_version_id,
        row.policy_content_hash,
        row.rule_reason_code,
        row.release_bundle_id,
        row.scope,
        row.justification,
        tuple(row.compensating_controls),
        row.requested_by_user_id,
        row.decided_by_user_id,
        ExceptionStatus(row.status),
        row.expires_at,
        row.created_at,
        row.decided_at,
        row.revoked_at,
        row.decision_reason,
    )


def _approval(row):
    return GovernanceApproval(
        row.id,
        row.organization_id,
        row.project_id,
        row.change_id,
        row.subject_hash,
        GovernanceApprovalDecision(row.decision),
        row.actor_user_id,
        row.delegated_by_user_id,
        row.reason,
        row.created_at,
    )


def _ledger(row):
    return GovernanceLedgerEvent(
        row.id,
        row.organization_id,
        row.sequence,
        row.actor_user_id,
        row.subject_type,
        row.subject_id,
        row.event_type,
        row.decision,
        row.policy_version_id,
        row.policy_hash,
        RiskLevel(row.risk_level) if row.risk_level else None,
        tuple(row.evidence_references),
        row.previous_hash,
        row.event_hash,
        row.created_at,
    )


def _readiness(row):
    return ReleaseReadinessSnapshot(
        row.id,
        row.organization_id,
        row.project_id,
        row.release_bundle_id,
        row.target_environment,
        row.component_id,
        row.version,
        PolicyDecision(row.decision),
        tuple(row.control_results),
        tuple(row.evidence_references),
        tuple(row.policy_hashes),
        tuple(row.blockers),
        tuple(row.reason_codes),
        row.shadow,
        row.evaluated_by_user_id,
        row.evaluated_at,
    )


def _operational_evidence(row):
    return OperationalEvidenceRecord(
        row.id,
        row.organization_id,
        row.project_id,
        row.environment,
        row.component_id,
        row.release_bundle_id,
        OperationalEvidenceKind(row.kind),
        row.provider,
        row.external_reference,
        row.payload,
        row.evidence_hash,
        row.observed_at,
        row.expires_at,
        row.created_by_user_id,
        row.created_at,
    )


def _operational_readiness(row):
    return OperationalReadinessSnapshot(
        row.id,
        row.organization_id,
        row.project_id,
        row.environment,
        row.component_id,
        row.release_bundle_id,
        row.version,
        PolicyDecision(row.decision),
        tuple(row.control_results),
        tuple(row.evidence_references),
        tuple(row.policy_hashes),
        tuple(row.blockers),
        tuple(row.reason_codes),
        row.shadow,
        row.evaluated_by_user_id,
        row.evaluated_at,
    )


def _definition(row) -> PolicyDefinition:
    return PolicyDefinition(
        id=row.id,
        organization_id=row.organization_id,
        key=row.key,
        name=row.name,
        description=row.description,
        domain=row.domain,
        created_by_user_id=row.created_by_user_id,
        created_at=row.created_at,
    )


def _version(row) -> PolicyVersion:
    return PolicyVersion(
        id=row.id,
        organization_id=row.organization_id,
        definition_id=row.definition_id,
        version=row.version,
        lifecycle=PolicyLifecycle(row.lifecycle),
        rules=tuple(row.rules),
        content_hash=row.content_hash,
        effective_from=row.effective_from,
        effective_until=row.effective_until,
        created_by_user_id=row.created_by_user_id,
        created_at=row.created_at,
        published_at=row.published_at,
        retired_at=row.retired_at,
    )


def _assignment(row) -> PolicyAssignment:
    return PolicyAssignment(
        id=row.id,
        organization_id=row.organization_id,
        definition_id=row.definition_id,
        version_id=row.version_id,
        scope=PolicyScope(row.scope),
        project_id=row.project_id,
        environment=row.environment,
        component_id=row.component_id,
        mandatory=row.mandatory,
        enforcement_mode=EnforcementMode(row.enforcement_mode),
        created_by_user_id=row.created_by_user_id,
        created_at=row.created_at,
        activated_by_user_id=row.activated_by_user_id,
        activated_at=row.activated_at,
    )


def _evaluation(row) -> PolicyEvaluation:
    return PolicyEvaluation(
        id=row.id,
        organization_id=row.organization_id,
        subject_type=row.subject_type,
        subject_id=row.subject_id,
        project_id=row.project_id,
        environment=row.environment,
        component_id=row.component_id,
        decision=PolicyDecision(row.decision),
        enforced_decision=(
            PolicyDecision(row.enforced_decision) if row.enforced_decision else None
        ),
        resolved_policy_hash=row.resolved_policy_hash,
        resolved_policies=tuple(row.resolved_policies),
        reason_codes=tuple(row.reason_codes),
        evidence_references=tuple(row.evidence_references),
        evaluated_by_user_id=row.evaluated_by_user_id,
        evaluated_at=row.evaluated_at,
    )


class SqlGovernanceStore:
    def __init__(self, session_factory) -> None:
        self._sessions = session_factory

    def add_definition(self, item: PolicyDefinition) -> PolicyDefinition:
        with self._sessions() as session:
            row = GovernancePolicyDefinitionModel(
                id=item.id,
                organization_id=item.organization_id,
                key=item.key,
                name=item.name,
                description=item.description,
                domain=item.domain,
                created_by_user_id=item.created_by_user_id,
                created_at=item.created_at,
            )
            session.add(row)
            session.commit()
            session.refresh(row)
            return _definition(row)

    def get_definition(self, organization_id, definition_id):
        with self._sessions() as session:
            row = session.scalar(
                select(GovernancePolicyDefinitionModel).where(
                    GovernancePolicyDefinitionModel.id == definition_id,
                    GovernancePolicyDefinitionModel.organization_id == organization_id,
                )
            )
            return _definition(row) if row else None

    def find_definition_by_key(self, organization_id, key):
        with self._sessions() as session:
            row = session.scalar(
                select(GovernancePolicyDefinitionModel).where(
                    GovernancePolicyDefinitionModel.organization_id == organization_id,
                    GovernancePolicyDefinitionModel.key == key,
                )
            )
            return _definition(row) if row else None

    def list_definitions(self, organization_id, offset, limit):
        with self._sessions() as session:
            where = GovernancePolicyDefinitionModel.organization_id == organization_id
            total = (
                session.scalar(
                    select(func.count())
                    .select_from(GovernancePolicyDefinitionModel)
                    .where(where)
                )
                or 0
            )
            rows = session.scalars(
                select(GovernancePolicyDefinitionModel)
                .where(where)
                .order_by(GovernancePolicyDefinitionModel.key)
                .offset(offset)
                .limit(limit)
            ).all()
            return tuple(_definition(row) for row in rows), total

    def next_version(self, organization_id, definition_id):
        with self._sessions() as session:
            return (
                session.scalar(
                    select(func.max(GovernancePolicyVersionModel.version)).where(
                        GovernancePolicyVersionModel.organization_id == organization_id,
                        GovernancePolicyVersionModel.definition_id == definition_id,
                    )
                )
                or 0
            ) + 1

    def add_version(self, item: PolicyVersion) -> PolicyVersion:
        with self._sessions() as session:
            row = GovernancePolicyVersionModel(
                id=item.id,
                organization_id=item.organization_id,
                definition_id=item.definition_id,
                version=item.version,
                lifecycle=item.lifecycle.value,
                rules=list(item.rules),
                content_hash=item.content_hash,
                effective_from=item.effective_from,
                effective_until=item.effective_until,
                created_by_user_id=item.created_by_user_id,
                created_at=item.created_at,
                published_at=item.published_at,
                retired_at=item.retired_at,
            )
            session.add(row)
            session.commit()
            session.refresh(row)
            return _version(row)

    def get_version(self, organization_id, version_id):
        with self._sessions() as session:
            row = session.scalar(
                select(GovernancePolicyVersionModel).where(
                    GovernancePolicyVersionModel.id == version_id,
                    GovernancePolicyVersionModel.organization_id == organization_id,
                )
            )
            return _version(row) if row else None

    def list_versions(self, organization_id, definition_id):
        with self._sessions() as session:
            rows = session.scalars(
                select(GovernancePolicyVersionModel)
                .where(
                    GovernancePolicyVersionModel.organization_id == organization_id,
                    GovernancePolicyVersionModel.definition_id == definition_id,
                )
                .order_by(GovernancePolicyVersionModel.version.desc())
            ).all()
            return tuple(_version(row) for row in rows)

    def transition_version(
        self,
        organization_id,
        version_id,
        lifecycle,
        *,
        effective_from=None,
        effective_until=None,
        published_at=None,
        retired_at=None,
    ):
        with self._sessions() as session:
            row = session.scalar(
                select(GovernancePolicyVersionModel).where(
                    GovernancePolicyVersionModel.id == version_id,
                    GovernancePolicyVersionModel.organization_id == organization_id,
                )
            )
            if row is None:
                return None
            row.lifecycle = lifecycle.value
            row.effective_from = effective_from
            row.effective_until = effective_until
            row.published_at = published_at
            row.retired_at = retired_at
            session.commit()
            session.refresh(row)
            return _version(row)

    def find_assignment_conflict(self, item: PolicyAssignment):
        with self._sessions() as session:
            row = session.scalar(
                select(GovernancePolicyAssignmentModel).where(
                    GovernancePolicyAssignmentModel.organization_id
                    == item.organization_id,
                    GovernancePolicyAssignmentModel.definition_id == item.definition_id,
                    GovernancePolicyAssignmentModel.scope == item.scope.value,
                    GovernancePolicyAssignmentModel.project_id == item.project_id,
                    GovernancePolicyAssignmentModel.environment == item.environment,
                    GovernancePolicyAssignmentModel.component_id == item.component_id,
                )
            )
            return _assignment(row) if row else None

    def add_assignment(self, item: PolicyAssignment) -> PolicyAssignment:
        with self._sessions() as session:
            row = GovernancePolicyAssignmentModel(
                id=item.id,
                organization_id=item.organization_id,
                definition_id=item.definition_id,
                version_id=item.version_id,
                scope=item.scope.value,
                project_id=item.project_id,
                environment=item.environment,
                component_id=item.component_id,
                mandatory=item.mandatory,
                enforcement_mode=item.enforcement_mode.value,
                created_by_user_id=item.created_by_user_id,
                created_at=item.created_at,
                activated_by_user_id=item.activated_by_user_id,
                activated_at=item.activated_at,
            )
            session.add(row)
            session.commit()
            session.refresh(row)
            return _assignment(row)

    def get_assignment(self, organization_id, assignment_id):
        with self._sessions() as session:
            row = session.scalar(
                select(GovernancePolicyAssignmentModel).where(
                    GovernancePolicyAssignmentModel.id == assignment_id,
                    GovernancePolicyAssignmentModel.organization_id == organization_id,
                )
            )
            return _assignment(row) if row else None

    def list_assignments(self, organization_id):
        with self._sessions() as session:
            rows = session.scalars(
                select(GovernancePolicyAssignmentModel)
                .where(
                    GovernancePolicyAssignmentModel.organization_id == organization_id
                )
                .order_by(GovernancePolicyAssignmentModel.created_at)
            ).all()
            return tuple(_assignment(row) for row in rows)

    def add_framework_selection(self, item):
        with self._sessions() as session:
            row = GovernanceComplianceFrameworkSelectionModel(
                id=item.id,
                organization_id=item.organization_id,
                framework_key=item.framework_key,
                catalog_version=item.catalog_version,
                scope=item.scope.value,
                project_id=item.project_id,
                environment=item.environment,
                component_id=item.component_id,
                policy_keys=list(item.policy_keys),
                enforcement_mode=item.enforcement_mode.value,
                created_by_user_id=item.created_by_user_id,
                created_at=item.created_at,
            )
            session.add(row)
            session.commit()
            session.refresh(row)
            return _framework_selection(row)

    def list_framework_selections(self, organization_id):
        with self._sessions() as session:
            rows = session.scalars(
                select(GovernanceComplianceFrameworkSelectionModel)
                .where(
                    GovernanceComplianceFrameworkSelectionModel.organization_id
                    == organization_id
                )
                .order_by(
                    GovernanceComplianceFrameworkSelectionModel.framework_key,
                    GovernanceComplianceFrameworkSelectionModel.created_at,
                )
            ).all()
            return tuple(_framework_selection(row) for row in rows)

    def get_framework_selection(self, organization_id, selection_id):
        with self._sessions() as session:
            row = session.scalar(
                select(GovernanceComplianceFrameworkSelectionModel).where(
                    GovernanceComplianceFrameworkSelectionModel.organization_id
                    == organization_id,
                    GovernanceComplianceFrameworkSelectionModel.id == selection_id,
                )
            )
            return _framework_selection(row) if row else None

    def delete_framework_selection(self, organization_id, selection_id):
        with self._sessions() as session:
            row = session.scalar(
                select(GovernanceComplianceFrameworkSelectionModel).where(
                    GovernanceComplianceFrameworkSelectionModel.organization_id
                    == organization_id,
                    GovernanceComplianceFrameworkSelectionModel.id == selection_id,
                )
            )
            if row is None:
                return False
            session.delete(row)
            session.commit()
            return True

    def activate_assignment(
        self, organization_id, assignment_id, user_id, activated_at
    ):
        with self._sessions() as session:
            row = session.scalar(
                select(GovernancePolicyAssignmentModel).where(
                    GovernancePolicyAssignmentModel.id == assignment_id,
                    GovernancePolicyAssignmentModel.organization_id == organization_id,
                )
            )
            if row is None:
                return None
            row.enforcement_mode = EnforcementMode.ENFORCING.value
            row.activated_by_user_id = user_id
            row.activated_at = activated_at
            session.commit()
            session.refresh(row)
            return _assignment(row)

    def add_evaluation(self, item: PolicyEvaluation) -> PolicyEvaluation:
        with self._sessions() as session:
            row = GovernancePolicyEvaluationModel(
                id=item.id,
                organization_id=item.organization_id,
                subject_type=item.subject_type,
                subject_id=item.subject_id,
                project_id=item.project_id,
                environment=item.environment,
                component_id=item.component_id,
                decision=item.decision.value,
                enforced_decision=(
                    item.enforced_decision.value if item.enforced_decision else None
                ),
                resolved_policy_hash=item.resolved_policy_hash,
                resolved_policies=list(item.resolved_policies),
                reason_codes=list(item.reason_codes),
                evidence_references=list(item.evidence_references),
                evaluated_by_user_id=item.evaluated_by_user_id,
                evaluated_at=item.evaluated_at,
            )
            session.add(row)
            session.commit()
            session.refresh(row)
            return _evaluation(row)

    def list_evaluations(self, organization_id, offset, limit):
        with self._sessions() as session:
            where = GovernancePolicyEvaluationModel.organization_id == organization_id
            total = (
                session.scalar(
                    select(func.count())
                    .select_from(GovernancePolicyEvaluationModel)
                    .where(where)
                )
                or 0
            )
            rows = session.scalars(
                select(GovernancePolicyEvaluationModel)
                .where(where)
                .order_by(GovernancePolicyEvaluationModel.evaluated_at.desc())
                .offset(offset)
                .limit(limit)
            ).all()
            return tuple(_evaluation(row) for row in rows), total

    def add_risk_profile(self, item):
        with self._sessions() as session:
            row = GovernanceRiskProfileModel(**asdict(item))
            session.add(row)
            session.commit()
            session.refresh(row)
            return _risk_profile(row)

    def next_risk_profile_version(self, organization_id, key):
        with self._sessions() as session:
            return (
                session.scalar(
                    select(func.max(GovernanceRiskProfileModel.version)).where(
                        GovernanceRiskProfileModel.organization_id == organization_id,
                        GovernanceRiskProfileModel.key == key,
                    )
                )
                or 0
            ) + 1

    def get_risk_profile(self, organization_id, item_id):
        with self._sessions() as session:
            row = session.scalar(
                select(GovernanceRiskProfileModel).where(
                    GovernanceRiskProfileModel.organization_id == organization_id,
                    GovernanceRiskProfileModel.id == item_id,
                )
            )
            return _risk_profile(row) if row else None

    def list_risk_profiles(self, organization_id, offset, limit):
        with self._sessions() as session:
            where = GovernanceRiskProfileModel.organization_id == organization_id
            total = session.scalar(
                select(func.count()).select_from(GovernanceRiskProfileModel).where(where)
            ) or 0
            rows = session.scalars(
                select(GovernanceRiskProfileModel)
                .where(where)
                .order_by(
                    GovernanceRiskProfileModel.created_at.desc(),
                    GovernanceRiskProfileModel.version.desc(),
                )
                .offset(offset)
                .limit(limit)
            ).all()
            return tuple(_risk_profile(row) for row in rows), total

    def add_risk_assessment(self, item):
        with self._sessions() as session:
            values = asdict(item)
            values["level"] = item.level.value
            row = GovernanceRiskAssessmentModel(**values)
            session.add(row)
            session.commit()
            session.refresh(row)
            return _risk_assessment(row)

    def get_risk_assessment(self, organization_id, item_id):
        with self._sessions() as session:
            row = session.scalar(
                select(GovernanceRiskAssessmentModel).where(
                    GovernanceRiskAssessmentModel.organization_id == organization_id,
                    GovernanceRiskAssessmentModel.id == item_id,
                )
            )
            return _risk_assessment(row) if row else None

    def list_risk_assessments(
        self, organization_id, project_id, offset, limit
    ):
        with self._sessions() as session:
            where = [
                GovernanceRiskAssessmentModel.organization_id == organization_id
            ]
            if project_id is not None:
                where.append(
                    GovernanceRiskAssessmentModel.project_id == str(project_id)
                )
            total = session.scalar(
                select(func.count())
                .select_from(GovernanceRiskAssessmentModel)
                .where(*where)
            ) or 0
            rows = session.scalars(
                select(GovernanceRiskAssessmentModel)
                .where(*where)
                .order_by(GovernanceRiskAssessmentModel.evaluated_at.desc())
                .offset(offset)
                .limit(limit)
            ).all()
            return tuple(_risk_assessment(row) for row in rows), total

    def add_change(self, item):
        with self._sessions() as session:
            values = asdict(item)
            values["status"] = item.status.value
            row = GovernanceChangeRecordModel(**values)
            session.add(row)
            session.commit()
            session.refresh(row)
            return _change(row)

    def get_change(self, organization_id, item_id):
        with self._sessions() as session:
            row = session.scalar(
                select(GovernanceChangeRecordModel).where(
                    GovernanceChangeRecordModel.organization_id == organization_id,
                    GovernanceChangeRecordModel.id == item_id,
                )
            )
            return _change(row) if row else None

    def update_change(self, item):
        with self._sessions() as session:
            row = session.scalar(
                select(GovernanceChangeRecordModel).where(
                    GovernanceChangeRecordModel.organization_id == item.organization_id,
                    GovernanceChangeRecordModel.id == item.id,
                )
            )
            if not row:
                return None
            row.status = item.status.value
            row.risk_assessment_id = item.risk_assessment_id
            row.updated_at = item.updated_at
            session.commit()
            session.refresh(row)
            return _change(row)

    def list_changes(
        self, organization_id, offset, limit, project_id=None, environment=None
    ):
        with self._sessions() as session:
            where = [GovernanceChangeRecordModel.organization_id == organization_id]
            if project_id is not None:
                where.append(GovernanceChangeRecordModel.project_id == str(project_id))
            if environment is not None:
                where.append(
                    cast(GovernanceChangeRecordModel.environments, String).like(
                        f'%"{environment}"%'
                    )
                )
            total = (
                session.scalar(
                    select(func.count())
                    .select_from(GovernanceChangeRecordModel)
                    .where(*where)
                )
                or 0
            )
            rows = session.scalars(
                select(GovernanceChangeRecordModel)
                .where(*where)
                .order_by(GovernanceChangeRecordModel.created_at.desc())
                .offset(offset)
                .limit(limit)
            ).all()
            return tuple(_change(row) for row in rows), total

    def add_exception(self, item):
        with self._sessions() as session:
            values = asdict(item)
            values["status"] = item.status.value
            row = GovernanceExceptionModel(**values)
            session.add(row)
            try:
                session.commit()
            except IntegrityError as exc:
                session.rollback()
                raise ConflictError(
                    "an active exception already exists for this subject"
                ) from exc
            session.refresh(row)
            return _exception(row)

    def get_exception(self, organization_id, item_id):
        with self._sessions() as session:
            row = session.scalar(
                select(GovernanceExceptionModel).where(
                    GovernanceExceptionModel.organization_id == organization_id,
                    GovernanceExceptionModel.id == item_id,
                )
            )
            return _exception(row) if row else None

    def update_exception(self, item):
        with self._sessions() as session:
            row = session.scalar(
                select(GovernanceExceptionModel).where(
                    GovernanceExceptionModel.organization_id == item.organization_id,
                    GovernanceExceptionModel.id == item.id,
                )
            )
            if not row:
                return None
            row.status = item.status.value
            row.decided_by_user_id = item.decided_by_user_id
            row.decided_at = item.decided_at
            row.revoked_at = item.revoked_at
            row.decision_reason = item.decision_reason
            session.commit()
            session.refresh(row)
            return _exception(row)

    def list_exceptions(
        self, organization_id, offset, limit, project_id=None, environment=None
    ):
        with self._sessions() as session:
            where = [GovernanceExceptionModel.organization_id == organization_id]
            if project_id is not None:
                where.append(GovernanceExceptionModel.project_id == str(project_id))
            query = select(GovernanceExceptionModel)
            count_query = select(func.count()).select_from(GovernanceExceptionModel)
            if environment is not None:
                join_on = (
                    GovernanceChangeRecordModel.organization_id
                    == GovernanceExceptionModel.organization_id
                ) & (
                    GovernanceChangeRecordModel.id == GovernanceExceptionModel.change_id
                )
                query = query.join(GovernanceChangeRecordModel, join_on)
                count_query = count_query.join(GovernanceChangeRecordModel, join_on)
                where.append(
                    cast(GovernanceChangeRecordModel.environments, String).like(
                        f'%"{environment}"%'
                    )
                )
            total = (
                session.scalar(count_query.where(*where))
                or 0
            )
            rows = session.scalars(
                query.where(*where)
                .order_by(GovernanceExceptionModel.created_at.desc())
                .offset(offset)
                .limit(limit)
            ).all()
            return tuple(_exception(row) for row in rows), total

    def add_approval(self, item):
        with self._sessions() as session:
            values = asdict(item)
            values["decision"] = item.decision.value
            row = GovernanceApprovalModel(**values)
            session.add(row)
            try:
                session.commit()
            except IntegrityError as exc:
                session.rollback()
                raise ConflictError(
                    "approver has already decided this change"
                ) from exc
            session.refresh(row)
            return _approval(row)

    def list_approvals(self, organization_id, change_id):
        with self._sessions() as session:
            rows = session.scalars(
                select(GovernanceApprovalModel)
                .where(
                    GovernanceApprovalModel.organization_id == organization_id,
                    GovernanceApprovalModel.change_id == change_id,
                )
                .order_by(GovernanceApprovalModel.created_at)
            ).all()
            return tuple(_approval(row) for row in rows)

    def add_ledger_event(self, item):
        with self._sessions() as session:
            values = asdict(item)
            values["risk_level"] = item.risk_level.value if item.risk_level else None
            row = GovernanceLedgerEventModel(**values)
            session.add(row)
            session.commit()
            session.refresh(row)
            return _ledger(row)

    def list_ledger(self, organization_id, offset=0, limit=1000):
        with self._sessions() as session:
            rows = session.scalars(
                select(GovernanceLedgerEventModel)
                .where(GovernanceLedgerEventModel.organization_id == organization_id)
                .order_by(GovernanceLedgerEventModel.sequence)
                .offset(offset)
                .limit(limit)
            ).all()
            return tuple(_ledger(row) for row in rows)

    def next_readiness_version(
        self, organization_id, project_id, bundle_id, environment, component_id
    ):
        with self._sessions() as session:
            return (
                session.scalar(
                    select(func.max(GovernanceReleaseReadinessModel.version)).where(
                        GovernanceReleaseReadinessModel.organization_id
                        == organization_id,
                        GovernanceReleaseReadinessModel.project_id == str(project_id),
                        GovernanceReleaseReadinessModel.release_bundle_id
                        == str(bundle_id),
                        GovernanceReleaseReadinessModel.target_environment
                        == environment,
                        GovernanceReleaseReadinessModel.component_id
                        == (str(component_id) if component_id else None),
                    )
                )
                or 0
            ) + 1

    def add_readiness(self, item):
        with self._sessions() as session:
            values = asdict(item)
            values["decision"] = item.decision.value
            row = GovernanceReleaseReadinessModel(**values)
            session.add(row)
            session.commit()
            session.refresh(row)
            return _readiness(row)

    def list_readiness(
        self, organization_id, project_id, offset, limit, environment=None
    ):
        with self._sessions() as session:
            where = [
                GovernanceReleaseReadinessModel.organization_id == organization_id,
                GovernanceReleaseReadinessModel.project_id == str(project_id),
            ]
            if environment is not None:
                where.append(
                    GovernanceReleaseReadinessModel.target_environment == environment
                )
            total = (
                session.scalar(
                    select(func.count())
                    .select_from(GovernanceReleaseReadinessModel)
                    .where(*where)
                )
                or 0
            )
            rows = session.scalars(
                select(GovernanceReleaseReadinessModel)
                .where(*where)
                .order_by(GovernanceReleaseReadinessModel.evaluated_at.desc())
                .offset(offset)
                .limit(limit)
            ).all()
            return tuple(_readiness(row) for row in rows), total

    def get_readiness(self, organization_id, item_id):
        with self._sessions() as session:
            row = session.scalar(
                select(GovernanceReleaseReadinessModel).where(
                    GovernanceReleaseReadinessModel.organization_id == organization_id,
                    GovernanceReleaseReadinessModel.id == item_id,
                )
            )
            return _readiness(row) if row else None

    def add_operational_evidence(self, item):
        with self._sessions() as session:
            values = asdict(item)
            values["kind"] = item.kind.value
            row = GovernanceOperationalEvidenceModel(**values)
            session.add(row)
            session.commit()
            session.refresh(row)
            return _operational_evidence(row)

    def list_operational_evidence(
        self, organization_id, project_id, environment, offset, limit
    ):
        with self._sessions() as session:
            where = (
                GovernanceOperationalEvidenceModel.organization_id == organization_id,
                GovernanceOperationalEvidenceModel.project_id == str(project_id),
                GovernanceOperationalEvidenceModel.environment == environment,
            )
            total = (
                session.scalar(
                    select(func.count())
                    .select_from(GovernanceOperationalEvidenceModel)
                    .where(*where)
                )
                or 0
            )
            rows = session.scalars(
                select(GovernanceOperationalEvidenceModel)
                .where(*where)
                .order_by(GovernanceOperationalEvidenceModel.observed_at.desc())
                .offset(offset)
                .limit(limit)
            ).all()
            return tuple(_operational_evidence(row) for row in rows), total

    def get_operational_evidence(self, organization_id, item_id):
        with self._sessions() as session:
            row = session.scalar(
                select(GovernanceOperationalEvidenceModel).where(
                    GovernanceOperationalEvidenceModel.organization_id
                    == organization_id,
                    GovernanceOperationalEvidenceModel.id == item_id,
                )
            )
            return _operational_evidence(row) if row else None

    def next_operational_readiness_version(
        self, organization_id, project_id, environment, component_id, bundle_id
    ):
        with self._sessions() as session:
            return int(
                session.scalar(
                    select(
                        func.max(GovernanceOperationalReadinessModel.version)
                    ).where(
                        GovernanceOperationalReadinessModel.organization_id
                        == organization_id,
                        GovernanceOperationalReadinessModel.project_id
                        == str(project_id),
                        GovernanceOperationalReadinessModel.environment == environment,
                        GovernanceOperationalReadinessModel.component_id
                        == (str(component_id) if component_id else None),
                        GovernanceOperationalReadinessModel.release_bundle_id
                        == (str(bundle_id) if bundle_id else None),
                    )
                )
                or 0
            ) + 1

    def add_operational_readiness(self, item):
        with self._sessions() as session:
            values = asdict(item)
            values["decision"] = item.decision.value
            row = GovernanceOperationalReadinessModel(**values)
            session.add(row)
            session.commit()
            session.refresh(row)
            return _operational_readiness(row)

    def list_operational_readiness(
        self, organization_id, project_id, environment, offset, limit
    ):
        with self._sessions() as session:
            where = (
                GovernanceOperationalReadinessModel.organization_id == organization_id,
                GovernanceOperationalReadinessModel.project_id == str(project_id),
                GovernanceOperationalReadinessModel.environment == environment,
            )
            total = (
                session.scalar(
                    select(func.count())
                    .select_from(GovernanceOperationalReadinessModel)
                    .where(*where)
                )
                or 0
            )
            rows = session.scalars(
                select(GovernanceOperationalReadinessModel)
                .where(*where)
                .order_by(GovernanceOperationalReadinessModel.evaluated_at.desc())
                .offset(offset)
                .limit(limit)
            ).all()
            return tuple(_operational_readiness(row) for row in rows), total

    def get_operational_readiness(self, organization_id, item_id):
        with self._sessions() as session:
            row = session.scalar(
                select(GovernanceOperationalReadinessModel).where(
                    GovernanceOperationalReadinessModel.organization_id
                    == organization_id,
                    GovernanceOperationalReadinessModel.id == item_id,
                )
            )
            return _operational_readiness(row) if row else None

    def latest_operational_readiness(
        self, organization_id, project_id, environment, component_id, bundle_id
    ):
        with self._sessions() as session:
            row = session.scalar(
                select(GovernanceOperationalReadinessModel)
                .where(
                    GovernanceOperationalReadinessModel.organization_id
                    == organization_id,
                    GovernanceOperationalReadinessModel.project_id == str(project_id),
                    GovernanceOperationalReadinessModel.environment == environment,
                    GovernanceOperationalReadinessModel.component_id
                    == (str(component_id) if component_id else None),
                    GovernanceOperationalReadinessModel.release_bundle_id
                    == (str(bundle_id) if bundle_id else None),
                )
                .order_by(GovernanceOperationalReadinessModel.version.desc())
                .limit(1)
            )
            return _operational_readiness(row) if row else None


class InMemoryGovernanceStore:
    def __init__(self) -> None:
        self.definitions: dict[UUID, PolicyDefinition] = {}
        self.versions: dict[UUID, PolicyVersion] = {}
        self.assignments: dict[UUID, PolicyAssignment] = {}
        self.evaluations: dict[UUID, PolicyEvaluation] = {}
        self.risk_profiles = {}
        self.risk_assessments = {}
        self.changes = {}
        self.exceptions = {}
        self.approvals = {}
        self.ledger = {}
        self.readiness = {}
        self.operational_evidence = {}
        self.operational_readiness = {}
        self.framework_selections = {}

    def add_definition(self, item):
        self.definitions[item.id] = item
        return item

    def get_definition(self, organization_id, definition_id):
        item = self.definitions.get(definition_id)
        return item if item and item.organization_id == organization_id else None

    def find_definition_by_key(self, organization_id, key):
        return next(
            (
                item
                for item in self.definitions.values()
                if item.organization_id == organization_id and item.key == key
            ),
            None,
        )

    def list_definitions(self, organization_id, offset, limit):
        items = sorted(
            (
                item
                for item in self.definitions.values()
                if item.organization_id == organization_id
            ),
            key=lambda item: item.key,
        )
        return tuple(items[offset : offset + limit]), len(items)

    def next_version(self, organization_id, definition_id):
        return 1 + max(
            (
                item.version
                for item in self.versions.values()
                if item.organization_id == organization_id
                and item.definition_id == definition_id
            ),
            default=0,
        )

    def add_version(self, item):
        self.versions[item.id] = item
        return item

    def get_version(self, organization_id, version_id):
        item = self.versions.get(version_id)
        return item if item and item.organization_id == organization_id else None

    def list_versions(self, organization_id, definition_id):
        return tuple(
            sorted(
                (
                    item
                    for item in self.versions.values()
                    if item.organization_id == organization_id
                    and item.definition_id == definition_id
                ),
                key=lambda item: item.version,
                reverse=True,
            )
        )

    def transition_version(self, organization_id, version_id, lifecycle, **changes):
        item = self.get_version(organization_id, version_id)
        if item is None:
            return None
        updated = replace(item, lifecycle=lifecycle, **changes)
        self.versions[item.id] = updated
        return updated

    def find_assignment_conflict(self, item):
        return next(
            (
                current
                for current in self.assignments.values()
                if current.organization_id == item.organization_id
                and current.definition_id == item.definition_id
                and current.scope == item.scope
                and current.project_id == item.project_id
                and current.environment == item.environment
                and current.component_id == item.component_id
            ),
            None,
        )

    def add_assignment(self, item):
        self.assignments[item.id] = item
        return item

    def get_assignment(self, organization_id, assignment_id):
        item = self.assignments.get(assignment_id)
        return item if item and item.organization_id == organization_id else None

    def list_assignments(self, organization_id):
        return tuple(
            item
            for item in self.assignments.values()
            if item.organization_id == organization_id
        )

    def add_framework_selection(self, item):
        self.framework_selections[item.id] = item
        return item

    def list_framework_selections(self, organization_id):
        return tuple(
            item
            for item in self.framework_selections.values()
            if item.organization_id == organization_id
        )

    def get_framework_selection(self, organization_id, selection_id):
        item = self.framework_selections.get(selection_id)
        return item if item and item.organization_id == organization_id else None

    def delete_framework_selection(self, organization_id, selection_id):
        item = self.get_framework_selection(organization_id, selection_id)
        if item is None:
            return False
        del self.framework_selections[selection_id]
        return True

    def activate_assignment(
        self, organization_id, assignment_id, user_id, activated_at
    ):
        item = self.get_assignment(organization_id, assignment_id)
        if item is None:
            return None
        updated = replace(
            item,
            enforcement_mode=EnforcementMode.ENFORCING,
            activated_by_user_id=user_id,
            activated_at=activated_at,
        )
        self.assignments[item.id] = updated
        return updated

    def add_evaluation(self, item):
        self.evaluations[item.id] = item
        return item

    def list_evaluations(self, organization_id, offset, limit):
        items = sorted(
            (
                item
                for item in self.evaluations.values()
                if item.organization_id == organization_id
            ),
            key=lambda item: item.evaluated_at,
            reverse=True,
        )
        return tuple(items[offset : offset + limit]), len(items)

    def add_risk_profile(self, item):
        self.risk_profiles[item.id] = item
        return item

    def next_risk_profile_version(self, organization_id, key):
        return 1 + max(
            (
                x.version
                for x in self.risk_profiles.values()
                if x.organization_id == organization_id and x.key == key
            ),
            default=0,
        )

    def get_risk_profile(self, organization_id, item_id):
        item = self.risk_profiles.get(item_id)
        return item if item and item.organization_id == organization_id else None

    def list_risk_profiles(self, organization_id, offset, limit):
        items = sorted(
            (
                item
                for item in self.risk_profiles.values()
                if item.organization_id == organization_id
            ),
            key=lambda item: (item.created_at, item.version),
            reverse=True,
        )
        return tuple(items[offset : offset + limit]), len(items)

    def add_risk_assessment(self, item):
        self.risk_assessments[item.id] = item
        return item

    def get_risk_assessment(self, organization_id, item_id):
        item = self.risk_assessments.get(item_id)
        return item if item and item.organization_id == organization_id else None

    def list_risk_assessments(
        self, organization_id, project_id, offset, limit
    ):
        items = sorted(
            (
                item
                for item in self.risk_assessments.values()
                if item.organization_id == organization_id
                and (project_id is None or item.project_id == str(project_id))
            ),
            key=lambda item: item.evaluated_at,
            reverse=True,
        )
        return tuple(items[offset : offset + limit]), len(items)

    def add_change(self, item):
        self.changes[item.id] = item
        return item

    def get_change(self, organization_id, item_id):
        item = self.changes.get(item_id)
        return item if item and item.organization_id == organization_id else None

    def update_change(self, item):
        self.changes[item.id] = item
        return item

    def list_changes(
        self, organization_id, offset, limit, project_id=None, environment=None
    ):
        items = sorted(
            (
                item
                for item in self.changes.values()
                if item.organization_id == organization_id
                and (project_id is None or item.project_id == str(project_id))
                and (environment is None or environment in item.environments)
            ),
            key=lambda x: x.created_at,
            reverse=True,
        )
        return tuple(items[offset : offset + limit]), len(items)

    def add_exception(self, item):
        self.exceptions[item.id] = item
        return item

    def get_exception(self, organization_id, item_id):
        item = self.exceptions.get(item_id)
        return item if item and item.organization_id == organization_id else None

    def update_exception(self, item):
        self.exceptions[item.id] = item
        return item

    def list_exceptions(
        self, organization_id, offset, limit, project_id=None, environment=None
    ):
        items = sorted(
            (
                item
                for item in self.exceptions.values()
                if item.organization_id == organization_id
                and (project_id is None or item.project_id == str(project_id))
                and (
                    environment is None
                    or (
                        (change := self.changes.get(item.change_id)) is not None
                        and environment in change.environments
                    )
                )
            ),
            key=lambda item: item.created_at,
            reverse=True,
        )
        return tuple(items[offset : offset + limit]), len(items)

    def add_approval(self, item):
        self.approvals[item.id] = item
        return item

    def list_approvals(self, organization_id, change_id):
        return tuple(
            x
            for x in self.approvals.values()
            if x.organization_id == organization_id and x.change_id == change_id
        )

    def add_ledger_event(self, item):
        self.ledger[item.id] = item
        return item

    def list_ledger(self, organization_id, offset=0, limit=1000):
        items = sorted(
            (x for x in self.ledger.values() if x.organization_id == organization_id),
            key=lambda x: x.sequence,
        )
        return tuple(items[offset : offset + limit])

    def next_readiness_version(
        self, organization_id, project_id, bundle_id, environment, component_id
    ):
        return 1 + max(
            (
                item.version
                for item in self.readiness.values()
                if item.organization_id == organization_id
                and item.project_id == str(project_id)
                and item.release_bundle_id == str(bundle_id)
                and item.target_environment == environment
                and item.component_id == (str(component_id) if component_id else None)
            ),
            default=0,
        )

    def add_readiness(self, item):
        self.readiness[item.id] = item
        return item

    def list_readiness(
        self, organization_id, project_id, offset, limit, environment=None
    ):
        items = sorted(
            (
                item
                for item in self.readiness.values()
                if item.organization_id == organization_id
                and item.project_id == str(project_id)
                and (
                    environment is None or item.target_environment == environment
                )
            ),
            key=lambda item: item.evaluated_at,
            reverse=True,
        )
        return tuple(items[offset : offset + limit]), len(items)

    def get_readiness(self, organization_id, item_id):
        item = self.readiness.get(item_id)
        return item if item and item.organization_id == organization_id else None

    def add_operational_evidence(self, item):
        self.operational_evidence[item.id] = item
        return item

    def list_operational_evidence(
        self, organization_id, project_id, environment, offset, limit
    ):
        items = sorted(
            (
                item
                for item in self.operational_evidence.values()
                if item.organization_id == organization_id
                and item.project_id == str(project_id)
                and item.environment == environment
            ),
            key=lambda item: item.observed_at,
            reverse=True,
        )
        return tuple(items[offset : offset + limit]), len(items)

    def get_operational_evidence(self, organization_id, item_id):
        item = self.operational_evidence.get(item_id)
        return item if item and item.organization_id == organization_id else None

    def next_operational_readiness_version(
        self, organization_id, project_id, environment, component_id, bundle_id
    ):
        return 1 + max(
            (
                item.version
                for item in self.operational_readiness.values()
                if item.organization_id == organization_id
                and item.project_id == str(project_id)
                and item.environment == environment
                and item.component_id
                == (str(component_id) if component_id else None)
                and item.release_bundle_id == (str(bundle_id) if bundle_id else None)
            ),
            default=0,
        )

    def add_operational_readiness(self, item):
        self.operational_readiness[item.id] = item
        return item

    def list_operational_readiness(
        self, organization_id, project_id, environment, offset, limit
    ):
        items = sorted(
            (
                item
                for item in self.operational_readiness.values()
                if item.organization_id == organization_id
                and item.project_id == str(project_id)
                and item.environment == environment
            ),
            key=lambda item: item.evaluated_at,
            reverse=True,
        )
        return tuple(items[offset : offset + limit]), len(items)

    def get_operational_readiness(self, organization_id, item_id):
        item = self.operational_readiness.get(item_id)
        return item if item and item.organization_id == organization_id else None

    def latest_operational_readiness(
        self, organization_id, project_id, environment, component_id, bundle_id
    ):
        items, _ = self.list_operational_readiness(
            organization_id, project_id, environment, 0, 10_000
        )
        expected_component = str(component_id) if component_id else None
        expected_bundle = str(bundle_id) if bundle_id else None
        return next(
            (
                item
                for item in items
                if item.component_id == expected_component
                and item.release_bundle_id == expected_bundle
            ),
            None,
        )
