from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query

from app.auth.dependencies import require_project_read, require_security_manage
from app.auth.models import AuthenticatedPrincipal
from app.core.container import ApplicationContainer
from app.core.dependencies import get_container
from app.schemas.common import PageResponse
from app.schemas.security import (
    ComplianceCoverageResponse,
    SecurityAuditEventResponse,
    SecurityEvidenceResponse,
    SecurityFindingResponse,
    SecurityFindingWorkflowWrite,
    SecurityGateResponse,
    SecurityScannerRunResponse,
    SecuritySnapshotResponse,
)
from app.services.security_service import compliance_coverage, framework_controls

router = APIRouter(prefix="/security", tags=["security"])


def _finding_response(item, names, project_ids) -> SecurityFindingResponse:
    return SecurityFindingResponse(
        id=item.id,
        title=item.title,
        rule=item.rule,
        severity=item.severity,
        scanner=item.scanner,
        project=names[item.pipeline_id],
        project_id=project_ids[item.pipeline_id],
        source_location=item.source_location,
        vulnerability_id=item.vulnerability_id,
        description=item.description,
        recommended_action=item.recommended_action,
        detected_at=item.last_seen_at,
        status=item.status,
        assigned_to=item.assigned_to,
        acknowledged_at=item.acknowledged_at,
        exception_reason=item.exception_reason,
        exception_expires_at=item.exception_expires_at,
    )


@router.get("/findings", response_model=PageResponse[SecurityFindingResponse])
def security_findings(
    container: Annotated[ApplicationContainer, Depends(get_container)],
    principal: Annotated[AuthenticatedPrincipal, Depends(require_project_read)],
    project_id: Annotated[UUID | None, Query()] = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    severity: Annotated[str | None, Query()] = None,
    scanner: Annotated[str | None, Query()] = None,
    search: Annotated[str | None, Query(max_length=200)] = None,
) -> PageResponse[SecurityFindingResponse]:
    if project_id is not None:
        container.projects.get_for_organization(project_id, principal.organization_id)
    data = container.security.snapshot(principal.organization_id, project_id, 0, 10000)
    items = [
        _finding_response(item, data["projects"], data["project_ids"])
        for item in data["findings"]
    ]
    if severity:
        items = [item for item in items if item.severity == severity.upper()]
    if scanner:
        items = [
            item for item in items if item.scanner.casefold() == scanner.casefold()
        ]
    if search:
        needle = search.casefold()
        items = [
            item
            for item in items
            if needle
            in " ".join(
                (
                    item.title,
                    item.rule,
                    item.project,
                    item.source_location,
                    item.vulnerability_id or "",
                )
            ).casefold()
        ]
    return PageResponse(
        items=items[offset : offset + limit],
        offset=offset,
        limit=limit,
        total=len(items),
    )


@router.get("/scans", response_model=PageResponse[SecurityScannerRunResponse])
def security_scans(
    container: Annotated[ApplicationContainer, Depends(get_container)],
    principal: Annotated[AuthenticatedPrincipal, Depends(require_project_read)],
    project_id: Annotated[UUID | None, Query()] = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> PageResponse[SecurityScannerRunResponse]:
    if project_id is not None:
        container.projects.get_for_organization(project_id, principal.organization_id)
    data = container.security.snapshot(
        principal.organization_id, project_id, 0, offset + limit
    )
    items = [
        SecurityScannerRunResponse(
            id=item.id,
            scanner=item.scanner,
            project=data["projects"][item.pipeline_id],
            project_id=data["project_ids"][item.pipeline_id],
            status=item.status,
            findings=item.findings_count,
            executed_at=item.executed_at,
            duration_seconds=item.duration_seconds,
        )
        for item in data["scans"]
    ]
    return PageResponse(
        items=items[offset : offset + limit],
        offset=offset,
        limit=limit,
        total=data["scans_total"],
    )


@router.get("/gates", response_model=PageResponse[SecurityGateResponse])
def security_gates(
    container: Annotated[ApplicationContainer, Depends(get_container)],
    principal: Annotated[AuthenticatedPrincipal, Depends(require_project_read)],
    project_id: Annotated[UUID | None, Query()] = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> PageResponse[SecurityGateResponse]:
    if project_id is not None:
        container.projects.get_for_organization(project_id, principal.organization_id)
    data = container.security.snapshot(
        principal.organization_id, project_id, 0, offset + limit
    )
    items = [
        SecurityGateResponse(
            id=f"gate:{item.id}",
            project=data["projects"][item.pipeline_id],
            project_id=data["project_ids"][item.pipeline_id],
            gate=item.gate,
            status=item.status,
            reason=f"Policy v{item.policy_version}: {item.reason}",
            evaluated_at=item.evaluated_at,
        )
        for item in data["gate_outcomes"]
    ]
    return PageResponse(
        items=items[offset : offset + limit],
        offset=offset,
        limit=limit,
        total=data["gates_total"],
    )


@router.get("/evidence", response_model=PageResponse[SecurityEvidenceResponse])
def security_evidence(
    container: Annotated[ApplicationContainer, Depends(get_container)],
    principal: Annotated[AuthenticatedPrincipal, Depends(require_project_read)],
    project_id: Annotated[UUID | None, Query()] = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> PageResponse[SecurityEvidenceResponse]:
    if project_id is not None:
        container.projects.get_for_organization(project_id, principal.organization_id)
    data = container.security.snapshot(
        principal.organization_id, project_id, 0, offset + limit
    )
    items = [
        SecurityEvidenceResponse(
            id=f"evidence:{item.id}",
            title=f"{item.scanner} scanner report",
            category="Pipeline security scan",
            project=data["projects"][item.pipeline_id],
            project_id=data["project_ids"][item.pipeline_id],
            source=item.scanner,
            run_id=item.run_id,
            commit_sha=data["provenance"].get(item.run_id, {}).get("commit_sha"),
            image_digest=data["provenance"].get(item.run_id, {}).get("image_digest"),
            framework_controls=framework_controls(item.scanner),
            captured_at=item.executed_at,
            status="REVIEW_REQUIRED" if item.status == "FAILED" else "AVAILABLE",
        )
        for item in data["scans"]
    ]
    return PageResponse(
        items=items[offset : offset + limit],
        offset=offset,
        limit=limit,
        total=data["scans_total"],
    )


@router.get("/audit-events", response_model=PageResponse[SecurityAuditEventResponse])
def security_audit_events(
    container: Annotated[ApplicationContainer, Depends(get_container)],
    principal: Annotated[AuthenticatedPrincipal, Depends(require_project_read)],
    project_id: Annotated[UUID | None, Query()] = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> PageResponse[SecurityAuditEventResponse]:
    if project_id is not None:
        container.projects.get_for_organization(project_id, principal.organization_id)
    data = container.security.snapshot(
        principal.organization_id, project_id, 0, offset + limit
    )
    items = [
        SecurityAuditEventResponse(
            id=f"audit:{item.id}",
            action=f"{item.scanner} scan completed",
            actor="Pipeline execution",
            project=data["projects"][item.pipeline_id],
            project_id=data["project_ids"][item.pipeline_id],
            detail=f"{item.findings_count} finding(s); gate {item.status.lower()}.",
            occurred_at=item.executed_at,
            tone="success" if item.status == "PASSED" else "warning",
        )
        for item in data["scans"]
    ] + [
        SecurityAuditEventResponse(
            id=f"audit:{item.id}",
            action=item.action,
            actor=item.actor,
            project=data["projects"][item.pipeline_id],
            project_id=data["project_ids"][item.pipeline_id],
            detail=item.detail,
            occurred_at=item.occurred_at,
            tone="info",
        )
        for item in data["audit_events"]
    ]
    items.sort(key=lambda item: item.occurred_at, reverse=True)
    return PageResponse(
        items=items[offset : offset + limit],
        offset=offset,
        limit=limit,
        total=data["scans_total"] + data["audit_total"],
    )


@router.get("/snapshot", response_model=SecuritySnapshotResponse)
def security_snapshot(
    container: Annotated[ApplicationContainer, Depends(get_container)],
    principal: Annotated[AuthenticatedPrincipal, Depends(require_project_read)],
    project_id: Annotated[UUID | None, Query()] = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> SecuritySnapshotResponse:
    if project_id is not None:
        container.projects.get_for_organization(project_id, principal.organization_id)
    data = container.security.snapshot(
        principal.organization_id, project_id, offset, limit
    )
    names = data["projects"]
    project_ids = data["project_ids"]
    findings = [
        _finding_response(item, names, project_ids) for item in data["findings"]
    ]
    scanner_runs = [
        SecurityScannerRunResponse(
            id=item.id,
            scanner=item.scanner,
            project=names[item.pipeline_id],
            project_id=project_ids[item.pipeline_id],
            status=item.status,
            findings=item.findings_count,
            executed_at=item.executed_at,
            duration_seconds=item.duration_seconds,
        )
        for item in data["scans"]
    ]
    gates = [
        SecurityGateResponse(
            id=f"gate:{item.id}",
            project=names[item.pipeline_id],
            project_id=project_ids[item.pipeline_id],
            gate=item.gate,
            status=item.status,
            reason=f"Policy v{item.policy_version}: {item.reason}",
            evaluated_at=item.evaluated_at,
        )
        for item in data["gate_outcomes"]
    ]
    evidence = [
        SecurityEvidenceResponse(
            id=f"evidence:{item.id}",
            title=f"{item.scanner} scanner report",
            category="Pipeline security scan",
            project=names[item.pipeline_id],
            project_id=project_ids[item.pipeline_id],
            source=item.scanner,
            run_id=item.run_id,
            commit_sha=data["provenance"].get(item.run_id, {}).get("commit_sha"),
            image_digest=data["provenance"].get(item.run_id, {}).get("image_digest"),
            framework_controls=framework_controls(item.scanner),
            captured_at=item.executed_at,
            status="REVIEW_REQUIRED" if item.status == "FAILED" else "AVAILABLE",
        )
        for item in data["scans"]
    ]
    audit_events = [
        SecurityAuditEventResponse(
            id=f"audit:{item.id}",
            action=f"{item.scanner} scan completed",
            actor="Pipeline execution",
            project=names[item.pipeline_id],
            project_id=project_ids[item.pipeline_id],
            detail=f"{item.findings_count} finding(s); gate {item.status.lower()}.",
            occurred_at=item.executed_at,
            tone="success" if item.status == "PASSED" else "warning",
        )
        for item in data["scans"]
    ] + [
        SecurityAuditEventResponse(
            id=f"audit:{item.id}",
            action=item.action,
            actor=item.actor,
            project=names[item.pipeline_id],
            project_id=project_ids[item.pipeline_id],
            detail=item.detail,
            occurred_at=item.occurred_at,
            tone="info",
        )
        for item in data["audit_events"]
    ]
    return SecuritySnapshotResponse(
        generated_at=data["generated_at"],
        active_runs=data["active_runs"],
        findings_total=data["findings_total"],
        scanner_runs_total=data["scans_total"],
        gates_total=data["gates_total"],
        audit_events_total=data["audit_total"],
        offset=data["offset"],
        limit=data["limit"],
        findings=findings,
        scanner_runs=scanner_runs,
        gates=gates,
        evidence=evidence,
        compliance_coverage=[
            ComplianceCoverageResponse(**item)
            for item in compliance_coverage({scan.scanner for scan in data["scans"]})
        ],
        audit_events=audit_events,
    )


@router.post("/findings/{finding_id}/workflow", response_model=SecurityFindingResponse)
def finding_workflow(
    finding_id: UUID,
    payload: SecurityFindingWorkflowWrite,
    container: Annotated[ApplicationContainer, Depends(get_container)],
    principal: Annotated[AuthenticatedPrincipal, Depends(require_security_manage)],
) -> SecurityFindingResponse:
    allowed = {"assign", "acknowledge", "resolve", "reopen", "exception"}
    if payload.action not in allowed:
        raise HTTPException(
            status_code=422, detail="Unsupported finding workflow action"
        )
    if payload.action == "assign" and not payload.assignee:
        raise HTTPException(status_code=422, detail="Assignee is required")
    if payload.action == "exception" and (not payload.reason or not payload.expires_at):
        raise HTTPException(
            status_code=422, detail="Exception reason and expiry are required"
        )
    if payload.expires_at and payload.expires_at <= datetime.now(UTC):
        raise HTTPException(status_code=422, detail="Exception expiry must be future")
    try:
        item = container.security.transition(
            principal.organization_id,
            finding_id,
            payload.action,
            str(principal.user_id),
            assignee=payload.assignee,
            reason=payload.reason,
            expires_at=payload.expires_at,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if item is None:
        raise HTTPException(status_code=404, detail="Security finding not found")
    snapshot = container.security.snapshot(principal.organization_id)
    return _finding_response(item, snapshot["projects"], snapshot["project_ids"])
