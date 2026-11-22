from dataclasses import asdict
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status

from app.auth.dependencies import (
    require_approval_decide,
    require_governance_manage,
    require_governance_read,
)
from app.auth.models import AuthenticatedPrincipal
from app.core.container import ApplicationContainer
from app.core.dependencies import get_container
from app.schemas.common import PageResponse
from app.schemas.governance import (
    ChangeRecordResponse,
    ChangeRecordWrite,
    ChangeTransitionWrite,
    ComplianceFrameworkCoverageResponse,
    ComplianceFrameworkSelectionResponse,
    ComplianceFrameworkSelectionWrite,
    ExceptionDecisionWrite,
    GovernanceApprovalResponse,
    GovernanceApprovalWrite,
    GovernanceExceptionResponse,
    GovernanceExceptionWrite,
    GovernanceKpiDashboardResponse,
    GovernanceTraceabilityResponse,
    LedgerEventResponse,
    OperationalEvidenceResponse,
    OperationalEvidenceWrite,
    OperationalReadinessResponse,
    OperationalReadinessWrite,
    PolicyAssignmentResponse,
    PolicyAssignmentWrite,
    PolicyDefinitionResponse,
    PolicyDefinitionWrite,
    PolicyEvaluationResponse,
    PolicyEvaluationWrite,
    PolicyPublishWrite,
    PolicyVersionResponse,
    PolicyVersionWrite,
    ReleaseReadinessResponse,
    ReleaseReadinessWrite,
    RiskAssessmentResponse,
    RiskAssessmentWrite,
    RiskProfileResponse,
    RiskProfileWrite,
)

router = APIRouter(prefix="/governance", tags=["governance"])


def _response(model, item):
    return model.model_validate(asdict(item))


@router.get("/control-catalog")
def get_control_catalog(
    container: Annotated[ApplicationContainer, Depends(get_container)],
    _principal: Annotated[AuthenticatedPrincipal, Depends(require_governance_read)],
):
    return container.governance.governance_control_catalog()


@router.get("/frameworks/catalog")
def list_framework_catalog(
    container: Annotated[ApplicationContainer, Depends(get_container)],
    _principal: Annotated[AuthenticatedPrincipal, Depends(require_governance_read)],
):
    return {"items": list(container.governance.list_framework_catalog())}


@router.get(
    "/frameworks/selections",
    response_model=list[ComplianceFrameworkSelectionResponse],
)
def list_framework_selections(
    container: Annotated[ApplicationContainer, Depends(get_container)],
    principal: Annotated[AuthenticatedPrincipal, Depends(require_governance_read)],
):
    return [
        _response(ComplianceFrameworkSelectionResponse, item)
        for item in container.governance.list_framework_selections(
            principal.organization_id
        )
    ]


@router.post(
    "/frameworks/selections",
    response_model=ComplianceFrameworkSelectionResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_framework_selection(
    payload: ComplianceFrameworkSelectionWrite,
    container: Annotated[ApplicationContainer, Depends(get_container)],
    principal: Annotated[AuthenticatedPrincipal, Depends(require_governance_manage)],
):
    return _response(
        ComplianceFrameworkSelectionResponse,
        container.governance.create_framework_selection(
            principal.organization_id,
            principal.user_id,
            **payload.model_dump(),
        ),
    )


@router.delete(
    "/frameworks/selections/{selection_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_framework_selection(
    selection_id: UUID,
    container: Annotated[ApplicationContainer, Depends(get_container)],
    principal: Annotated[AuthenticatedPrincipal, Depends(require_governance_manage)],
):
    container.governance.delete_framework_selection(
        principal.organization_id, selection_id
    )


@router.get(
    "/frameworks/selections/{selection_id}/coverage",
    response_model=ComplianceFrameworkCoverageResponse,
)
def get_framework_coverage(
    selection_id: UUID,
    container: Annotated[ApplicationContainer, Depends(get_container)],
    principal: Annotated[AuthenticatedPrincipal, Depends(require_governance_read)],
):
    result = container.governance.framework_coverage(
        principal.organization_id, selection_id
    )
    return ComplianceFrameworkCoverageResponse.model_validate(
        {**result, "selection": asdict(result["selection"])}
    )


@router.get("/policies", response_model=PageResponse[PolicyDefinitionResponse])
def list_policies(
    container: Annotated[ApplicationContainer, Depends(get_container)],
    principal: Annotated[AuthenticatedPrincipal, Depends(require_governance_read)],
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
):
    rows, total = container.governance.list_definitions(
        principal.organization_id, offset, limit
    )
    return PageResponse(
        items=[_response(PolicyDefinitionResponse, row) for row in rows],
        total=total,
        offset=offset,
        limit=limit,
    )


@router.post(
    "/policies",
    response_model=PolicyDefinitionResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_policy(
    payload: PolicyDefinitionWrite,
    container: Annotated[ApplicationContainer, Depends(get_container)],
    principal: Annotated[AuthenticatedPrincipal, Depends(require_governance_manage)],
):
    return _response(
        PolicyDefinitionResponse,
        container.governance.create_definition(
            principal.organization_id, principal.user_id, **payload.model_dump()
        ),
    )


@router.get(
    "/policies/{definition_id}/versions", response_model=list[PolicyVersionResponse]
)
def list_versions(
    definition_id: UUID,
    container: Annotated[ApplicationContainer, Depends(get_container)],
    principal: Annotated[AuthenticatedPrincipal, Depends(require_governance_read)],
):
    return [
        _response(PolicyVersionResponse, row)
        for row in container.governance.list_versions(
            principal.organization_id, definition_id
        )
    ]


@router.post(
    "/policies/{definition_id}/versions",
    response_model=PolicyVersionResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_version(
    definition_id: UUID,
    payload: PolicyVersionWrite,
    container: Annotated[ApplicationContainer, Depends(get_container)],
    principal: Annotated[AuthenticatedPrincipal, Depends(require_governance_manage)],
):
    return _response(
        PolicyVersionResponse,
        container.governance.create_version(
            principal.organization_id,
            principal.user_id,
            definition_id,
            payload.model_dump(mode="json")["rules"],
        ),
    )


@router.post("/versions/{version_id}/validate", response_model=PolicyVersionResponse)
def validate_version(
    version_id: UUID,
    container: Annotated[ApplicationContainer, Depends(get_container)],
    principal: Annotated[AuthenticatedPrincipal, Depends(require_governance_manage)],
):
    return _response(
        PolicyVersionResponse,
        container.governance.validate_version(
            principal.organization_id, version_id, principal.user_id
        ),
    )


@router.post("/versions/{version_id}/publish", response_model=PolicyVersionResponse)
def publish_version(
    version_id: UUID,
    payload: PolicyPublishWrite,
    container: Annotated[ApplicationContainer, Depends(get_container)],
    principal: Annotated[AuthenticatedPrincipal, Depends(require_governance_manage)],
):
    return _response(
        PolicyVersionResponse,
        container.governance.publish_version(
            principal.organization_id,
            version_id,
            user_id=principal.user_id,
            **payload.model_dump(),
        ),
    )


@router.post("/versions/{version_id}/retire", response_model=PolicyVersionResponse)
def retire_version(
    version_id: UUID,
    container: Annotated[ApplicationContainer, Depends(get_container)],
    principal: Annotated[AuthenticatedPrincipal, Depends(require_governance_manage)],
):
    return _response(
        PolicyVersionResponse,
        container.governance.retire_version(
            principal.organization_id, version_id, principal.user_id
        ),
    )


@router.get("/assignments", response_model=list[PolicyAssignmentResponse])
def list_assignments(
    container: Annotated[ApplicationContainer, Depends(get_container)],
    principal: Annotated[AuthenticatedPrincipal, Depends(require_governance_read)],
):
    return [
        _response(PolicyAssignmentResponse, row)
        for row in container.governance.list_assignments(principal.organization_id)
    ]


@router.post(
    "/assignments",
    response_model=PolicyAssignmentResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_assignment(
    payload: PolicyAssignmentWrite,
    container: Annotated[ApplicationContainer, Depends(get_container)],
    principal: Annotated[AuthenticatedPrincipal, Depends(require_governance_manage)],
):
    return _response(
        PolicyAssignmentResponse,
        container.governance.create_assignment(
            principal.organization_id, principal.user_id, **payload.model_dump()
        ),
    )


@router.post(
    "/assignments/{assignment_id}/activate", response_model=PolicyAssignmentResponse
)
def activate_assignment(
    assignment_id: UUID,
    container: Annotated[ApplicationContainer, Depends(get_container)],
    principal: Annotated[AuthenticatedPrincipal, Depends(require_governance_manage)],
):
    return _response(
        PolicyAssignmentResponse,
        container.governance.activate_assignment(
            principal.organization_id, assignment_id, principal.user_id
        ),
    )


@router.get("/evaluations", response_model=PageResponse[PolicyEvaluationResponse])
def list_evaluations(
    container: Annotated[ApplicationContainer, Depends(get_container)],
    principal: Annotated[AuthenticatedPrincipal, Depends(require_governance_read)],
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
):
    rows, total = container.governance.list_evaluations(
        principal.organization_id, offset, limit
    )
    return PageResponse(
        items=[_response(PolicyEvaluationResponse, row) for row in rows],
        total=total,
        offset=offset,
        limit=limit,
    )


@router.post(
    "/evaluations",
    response_model=PolicyEvaluationResponse,
    status_code=status.HTTP_201_CREATED,
)
def evaluate(
    payload: PolicyEvaluationWrite,
    container: Annotated[ApplicationContainer, Depends(get_container)],
    principal: Annotated[AuthenticatedPrincipal, Depends(require_governance_manage)],
):
    return _response(
        PolicyEvaluationResponse,
        container.governance.evaluate(
            principal.organization_id, principal.user_id, **payload.model_dump()
        ),
    )


@router.post(
    "/risk-profiles",
    response_model=RiskProfileResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_risk_profile(
    payload: RiskProfileWrite,
    container: Annotated[ApplicationContainer, Depends(get_container)],
    principal: Annotated[AuthenticatedPrincipal, Depends(require_governance_manage)],
):
    return _response(
        RiskProfileResponse,
        container.governance.create_risk_profile(
            principal.organization_id, principal.user_id, **payload.model_dump()
        ),
    )


@router.get("/risk-profiles", response_model=PageResponse[RiskProfileResponse])
def list_risk_profiles(
    container: Annotated[ApplicationContainer, Depends(get_container)],
    principal: Annotated[AuthenticatedPrincipal, Depends(require_governance_read)],
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
):
    rows, total = container.governance.list_risk_profiles(
        principal.organization_id, offset, limit
    )
    return PageResponse(
        items=[_response(RiskProfileResponse, row) for row in rows],
        total=total,
        offset=offset,
        limit=limit,
    )


@router.post(
    "/risk-assessments",
    response_model=RiskAssessmentResponse,
    status_code=status.HTTP_201_CREATED,
)
def assess_risk(
    payload: RiskAssessmentWrite,
    container: Annotated[ApplicationContainer, Depends(get_container)],
    principal: Annotated[AuthenticatedPrincipal, Depends(require_governance_manage)],
):
    return _response(
        RiskAssessmentResponse,
        container.governance.assess_risk(
            principal.organization_id, principal.user_id, **payload.model_dump()
        ),
    )


@router.get("/risk-assessments", response_model=PageResponse[RiskAssessmentResponse])
def list_risk_assessments(
    container: Annotated[ApplicationContainer, Depends(get_container)],
    principal: Annotated[AuthenticatedPrincipal, Depends(require_governance_read)],
    project_id: UUID | None = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
):
    rows, total = container.governance.list_risk_assessments(
        principal.organization_id, project_id, offset, limit
    )
    return PageResponse(
        items=[_response(RiskAssessmentResponse, row) for row in rows],
        total=total,
        offset=offset,
        limit=limit,
    )


@router.get("/changes", response_model=PageResponse[ChangeRecordResponse])
def list_changes(
    container: Annotated[ApplicationContainer, Depends(get_container)],
    principal: Annotated[AuthenticatedPrincipal, Depends(require_governance_read)],
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    project_id: UUID | None = None,
    environment: Annotated[
        str | None, Query(pattern=r"^[a-z0-9][a-z0-9_-]{0,63}$")
    ] = None,
):
    rows, total = container.governance.list_changes(
        principal.organization_id, offset, limit, project_id, environment
    )
    return PageResponse(
        items=[_response(ChangeRecordResponse, row) for row in rows],
        total=total,
        offset=offset,
        limit=limit,
    )


@router.post(
    "/changes", response_model=ChangeRecordResponse, status_code=status.HTTP_201_CREATED
)
def create_change(
    payload: ChangeRecordWrite,
    container: Annotated[ApplicationContainer, Depends(get_container)],
    principal: Annotated[AuthenticatedPrincipal, Depends(require_governance_manage)],
):
    return _response(
        ChangeRecordResponse,
        container.governance.create_change(
            principal.organization_id, principal.user_id, **payload.model_dump()
        ),
    )


@router.post("/changes/{change_id}/transition", response_model=ChangeRecordResponse)
def transition_change(
    change_id: UUID,
    payload: ChangeTransitionWrite,
    container: Annotated[ApplicationContainer, Depends(get_container)],
    principal: Annotated[AuthenticatedPrincipal, Depends(require_governance_manage)],
):
    return _response(
        ChangeRecordResponse,
        container.governance.transition_change(
            principal.organization_id,
            principal.user_id,
            change_id,
            actor_roles=principal.roles,
            **payload.model_dump(),
        ),
    )


@router.post(
    "/exceptions",
    response_model=GovernanceExceptionResponse,
    status_code=status.HTTP_201_CREATED,
)
def request_exception(
    payload: GovernanceExceptionWrite,
    container: Annotated[ApplicationContainer, Depends(get_container)],
    principal: Annotated[AuthenticatedPrincipal, Depends(require_governance_manage)],
):
    return _response(
        GovernanceExceptionResponse,
        container.governance.request_exception(
            principal.organization_id, principal.user_id, **payload.model_dump()
        ),
    )


@router.post(
    "/exceptions/{exception_id}/decision", response_model=GovernanceExceptionResponse
)
def decide_exception(
    exception_id: UUID,
    payload: ExceptionDecisionWrite,
    container: Annotated[ApplicationContainer, Depends(get_container)],
    principal: Annotated[AuthenticatedPrincipal, Depends(require_approval_decide)],
):
    return _response(
        GovernanceExceptionResponse,
        container.governance.decide_exception(
            principal.organization_id,
            principal.user_id,
            exception_id,
            payload.decision,
            payload.reason,
        ),
    )


@router.get("/exceptions", response_model=PageResponse[GovernanceExceptionResponse])
def list_exceptions(
    container: Annotated[ApplicationContainer, Depends(get_container)],
    principal: Annotated[AuthenticatedPrincipal, Depends(require_governance_read)],
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    project_id: UUID | None = None,
    environment: Annotated[
        str | None, Query(pattern=r"^[a-z0-9][a-z0-9_-]{0,63}$")
    ] = None,
):
    rows, total = container.governance.list_exceptions(
        principal.organization_id,
        principal.user_id,
        offset,
        limit,
        project_id,
        environment,
    )
    return PageResponse(
        items=[_response(GovernanceExceptionResponse, row) for row in rows],
        total=total,
        offset=offset,
        limit=limit,
    )


@router.post(
    "/changes/{change_id}/approvals",
    response_model=GovernanceApprovalResponse,
    status_code=status.HTTP_201_CREATED,
)
def approve_change(
    change_id: UUID,
    payload: GovernanceApprovalWrite,
    container: Annotated[ApplicationContainer, Depends(get_container)],
    principal: Annotated[AuthenticatedPrincipal, Depends(require_approval_decide)],
):
    return _response(
        GovernanceApprovalResponse,
        container.governance.record_governance_approval(
            principal.organization_id,
            principal.user_id,
            change_id,
            actor_roles=principal.roles,
            **payload.model_dump(),
        ),
    )


@router.get(
    "/changes/{change_id}/approvals",
    response_model=list[GovernanceApprovalResponse],
)
def list_change_approvals(
    change_id: UUID,
    container: Annotated[ApplicationContainer, Depends(get_container)],
    principal: Annotated[AuthenticatedPrincipal, Depends(require_governance_read)],
):
    return [
        _response(GovernanceApprovalResponse, row)
        for row in container.governance.list_governance_approvals(
            principal.organization_id, change_id
        )
    ]


@router.get("/ledger", response_model=list[LedgerEventResponse])
def list_ledger(
    container: Annotated[ApplicationContainer, Depends(get_container)],
    principal: Annotated[AuthenticatedPrincipal, Depends(require_governance_read)],
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
):
    return [
        _response(LedgerEventResponse, row)
        for row in container.governance.list_ledger(
            principal.organization_id, offset, limit
        )
    ]


@router.get("/ledger/verify")
def verify_ledger(
    container: Annotated[ApplicationContainer, Depends(get_container)],
    principal: Annotated[AuthenticatedPrincipal, Depends(require_governance_read)],
):
    return {"valid": container.governance.verify_ledger(principal.organization_id)}


@router.post(
    "/release-readiness/evaluations",
    response_model=ReleaseReadinessResponse,
    status_code=status.HTTP_201_CREATED,
)
def evaluate_release_readiness(
    payload: ReleaseReadinessWrite,
    container: Annotated[ApplicationContainer, Depends(get_container)],
    principal: Annotated[AuthenticatedPrincipal, Depends(require_governance_manage)],
):
    return _response(
        ReleaseReadinessResponse,
        container.governance.evaluate_release_readiness(
            principal.organization_id,
            principal.user_id,
            **payload.model_dump(),
        ),
    )


@router.get(
    "/release-readiness",
    response_model=PageResponse[ReleaseReadinessResponse],
)
def list_release_readiness(
    project_id: UUID,
    container: Annotated[ApplicationContainer, Depends(get_container)],
    principal: Annotated[AuthenticatedPrincipal, Depends(require_governance_read)],
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    environment: Annotated[
        str | None, Query(pattern=r"^[a-z0-9][a-z0-9_-]{0,63}$")
    ] = None,
):
    rows, total = container.governance.list_release_readiness(
        principal.organization_id, project_id, offset, limit, environment
    )
    return PageResponse(
        items=[_response(ReleaseReadinessResponse, row) for row in rows],
        total=total,
        offset=offset,
        limit=limit,
    )


@router.get("/release-readiness/{snapshot_id}", response_model=ReleaseReadinessResponse)
def get_release_readiness(
    snapshot_id: UUID,
    container: Annotated[ApplicationContainer, Depends(get_container)],
    principal: Annotated[AuthenticatedPrincipal, Depends(require_governance_read)],
):
    return _response(
        ReleaseReadinessResponse,
        container.governance.get_release_readiness(
            principal.organization_id, snapshot_id
        ),
    )


@router.post(
    "/operational-evidence",
    response_model=OperationalEvidenceResponse,
    status_code=status.HTTP_201_CREATED,
)
def record_operational_evidence(
    payload: OperationalEvidenceWrite,
    container: Annotated[ApplicationContainer, Depends(get_container)],
    principal: Annotated[AuthenticatedPrincipal, Depends(require_governance_manage)],
):
    return _response(
        OperationalEvidenceResponse,
        container.governance.record_operational_evidence(
            principal.organization_id,
            principal.user_id,
            **payload.model_dump(),
        ),
    )


@router.get(
    "/operational-evidence",
    response_model=PageResponse[OperationalEvidenceResponse],
)
def list_operational_evidence(
    project_id: UUID,
    environment: Annotated[str, Query(pattern=r"^[a-z][a-z0-9_-]{0,63}$")],
    container: Annotated[ApplicationContainer, Depends(get_container)],
    principal: Annotated[AuthenticatedPrincipal, Depends(require_governance_read)],
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
):
    rows, total = container.governance.list_operational_evidence(
        principal.organization_id, project_id, environment, offset, limit
    )
    return PageResponse(
        items=[_response(OperationalEvidenceResponse, row) for row in rows],
        total=total,
        offset=offset,
        limit=limit,
    )


@router.get("/operational-evidence/{evidence_id}/integrity")
def verify_operational_evidence(
    evidence_id: UUID,
    container: Annotated[ApplicationContainer, Depends(get_container)],
    principal: Annotated[AuthenticatedPrincipal, Depends(require_governance_read)],
):
    return {
        "valid": container.governance.verify_operational_evidence(
            principal.organization_id, evidence_id
        )
    }


@router.get("/traceability", response_model=GovernanceTraceabilityResponse)
def get_governance_traceability(
    project_id: UUID,
    environment: Annotated[str, Query(pattern=r"^[a-z][a-z0-9_-]{0,63}$")],
    container: Annotated[ApplicationContainer, Depends(get_container)],
    principal: Annotated[AuthenticatedPrincipal, Depends(require_governance_read)],
    component_id: UUID | None = None,
):
    return GovernanceTraceabilityResponse.model_validate(
        container.governance.governance_traceability(
            principal.organization_id, project_id, environment, component_id
        )
    )


@router.get("/kpis", response_model=GovernanceKpiDashboardResponse)
def get_governance_kpis(
    project_id: UUID,
    container: Annotated[ApplicationContainer, Depends(get_container)],
    principal: Annotated[AuthenticatedPrincipal, Depends(require_governance_read)],
    environment: Annotated[
        str | None, Query(pattern=r"^[a-z][a-z0-9_-]{0,63}$")
    ] = None,
):
    return GovernanceKpiDashboardResponse.model_validate(
        container.governance.governance_kpis(
            principal.organization_id, project_id, environment
        )
    )


@router.get(
    "/operational-evidence/{evidence_id}",
    response_model=OperationalEvidenceResponse,
)
def get_operational_evidence(
    evidence_id: UUID,
    container: Annotated[ApplicationContainer, Depends(get_container)],
    principal: Annotated[AuthenticatedPrincipal, Depends(require_governance_read)],
):
    return _response(
        OperationalEvidenceResponse,
        container.governance.get_operational_evidence(
            principal.organization_id, evidence_id
        ),
    )


@router.post(
    "/operational-readiness/evaluations",
    response_model=OperationalReadinessResponse,
    status_code=status.HTTP_201_CREATED,
)
def evaluate_operational_readiness(
    payload: OperationalReadinessWrite,
    container: Annotated[ApplicationContainer, Depends(get_container)],
    principal: Annotated[AuthenticatedPrincipal, Depends(require_governance_manage)],
):
    return _response(
        OperationalReadinessResponse,
        container.governance.evaluate_operational_readiness(
            principal.organization_id,
            principal.user_id,
            **payload.model_dump(),
        ),
    )


@router.get(
    "/operational-readiness",
    response_model=PageResponse[OperationalReadinessResponse],
)
def list_operational_readiness(
    project_id: UUID,
    environment: Annotated[str, Query(pattern=r"^[a-z][a-z0-9_-]{0,63}$")],
    container: Annotated[ApplicationContainer, Depends(get_container)],
    principal: Annotated[AuthenticatedPrincipal, Depends(require_governance_read)],
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
):
    rows, total = container.governance.list_operational_readiness(
        principal.organization_id, project_id, environment, offset, limit
    )
    return PageResponse(
        items=[_response(OperationalReadinessResponse, row) for row in rows],
        total=total,
        offset=offset,
        limit=limit,
    )


@router.get(
    "/operational-readiness/{snapshot_id}",
    response_model=OperationalReadinessResponse,
)
def get_operational_readiness(
    snapshot_id: UUID,
    container: Annotated[ApplicationContainer, Depends(get_container)],
    principal: Annotated[AuthenticatedPrincipal, Depends(require_governance_read)],
):
    return _response(
        OperationalReadinessResponse,
        container.governance.get_operational_readiness(
            principal.organization_id, snapshot_id
        ),
    )
