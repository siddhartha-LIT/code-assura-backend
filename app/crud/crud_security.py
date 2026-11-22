from datetime import datetime
from threading import RLock
from uuid import uuid4

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.domain.common.identifiers import EntityId
from app.domain.security import (
    NormalizedSecurityFinding,
    SecurityFinding,
    SecurityFindingAuditEvent,
    SecurityGateOutcome,
    SecurityScanRun,
)
from app.models.security import (
    SecurityFindingAuditEventModel,
    SecurityFindingModel,
    SecurityFindingOccurrenceModel,
    SecurityGateOutcomeModel,
    SecurityPolicyVersionModel,
    SecurityScanRunModel,
)


def _finding(row: SecurityFindingModel) -> SecurityFinding:
    return SecurityFinding(
        id=EntityId(row.id),
        pipeline_id=EntityId(row.pipeline_id),
        fingerprint=row.fingerprint,
        scanner=row.scanner,
        rule=row.rule,
        title=row.title,
        severity=row.severity,
        source_location=row.source_location,
        vulnerability_id=row.vulnerability_id,
        description=row.description,
        recommended_action=row.recommended_action,
        first_seen_at=row.first_seen_at,
        last_seen_at=row.last_seen_at,
        status=row.status,
        assigned_to=row.assigned_to,
        acknowledged_at=row.acknowledged_at,
        exception_reason=row.exception_reason,
        exception_expires_at=row.exception_expires_at,
    )


def _scan(row: SecurityScanRunModel) -> SecurityScanRun:
    return SecurityScanRun(
        id=EntityId(row.id),
        run_id=EntityId(row.run_id),
        pipeline_id=EntityId(row.pipeline_id),
        scanner=row.scanner,
        step_definition_id=row.step_definition_id,
        status=row.status,
        findings_count=row.findings_count,
        executed_at=row.executed_at,
        duration_seconds=row.duration_seconds,
    )


class SqlSecurityFindingStore:
    def __init__(self, session_factory) -> None:
        self._session_factory = session_factory

    def ingest(
        self,
        run_id: EntityId,
        pipeline_id: EntityId,
        scanner: str,
        step_definition_id: str,
        status: str,
        executed_at: datetime,
        duration_seconds: int,
        findings: tuple[NormalizedSecurityFinding, ...],
        policy_version: int = 1,
        policy_definition: dict | None = None,
    ) -> None:
        with self._session_factory() as session:
            self._upsert_scan(
                session,
                run_id,
                pipeline_id,
                scanner,
                step_definition_id,
                status,
                executed_at,
                duration_seconds,
                len(findings),
            )
            policy = session.scalar(
                select(SecurityPolicyVersionModel).where(
                    SecurityPolicyVersionModel.pipeline_id == str(pipeline_id),
                    SecurityPolicyVersionModel.version == policy_version,
                )
            )
            if policy is None:
                policy = SecurityPolicyVersionModel(
                    id=str(uuid4()),
                    pipeline_id=str(pipeline_id),
                    version=policy_version,
                    definition=policy_definition
                    or {"source": "pipeline-template", "immutable": True},
                    created_at=executed_at,
                )
                session.add(policy)
                session.flush()
            outcome = session.scalar(
                select(SecurityGateOutcomeModel).where(
                    SecurityGateOutcomeModel.run_id == str(run_id),
                    SecurityGateOutcomeModel.gate == step_definition_id,
                )
            )
            if outcome is None:
                session.add(
                    SecurityGateOutcomeModel(
                        id=str(uuid4()),
                        run_id=str(run_id),
                        pipeline_id=str(pipeline_id),
                        policy_version_id=policy.id,
                        gate=step_definition_id,
                        status=status,
                        reason=f"{len(findings)} normalized finding(s)",
                        evaluated_at=executed_at,
                    )
                )
            else:
                outcome.status = status
                outcome.reason = f"{len(findings)} normalized finding(s)"
                outcome.evaluated_at = executed_at
            for item in findings:
                row = session.scalar(
                    select(SecurityFindingModel).where(
                        SecurityFindingModel.pipeline_id == str(pipeline_id),
                        SecurityFindingModel.fingerprint == item.fingerprint,
                    )
                )
                if row is None:
                    row = SecurityFindingModel(
                        id=str(uuid4()),
                        pipeline_id=str(pipeline_id),
                        fingerprint=item.fingerprint,
                        scanner=item.scanner,
                        rule=item.rule,
                        title=item.title,
                        severity=item.severity,
                        source_location=item.source_location,
                        vulnerability_id=item.vulnerability_id,
                        description=item.description,
                        recommended_action=item.recommended_action,
                        first_seen_at=executed_at,
                        last_seen_at=executed_at,
                        status="OPEN",
                    )
                    session.add(row)
                    session.flush()
                    session.add(
                        SecurityFindingAuditEventModel(
                            id=str(uuid4()),
                            finding_id=row.id,
                            pipeline_id=row.pipeline_id,
                            action="DETECTED",
                            actor="Pipeline execution",
                            detail=f"Detected by {item.scanner} in run {run_id}",
                            occurred_at=executed_at,
                        )
                    )
                else:
                    row.last_seen_at = executed_at
                    row.title, row.severity = item.title, item.severity
                    row.description = item.description
                    row.recommended_action = item.recommended_action
                    if row.status == "RESOLVED":
                        row.status = "OPEN"
                        session.add(
                            SecurityFindingAuditEventModel(
                                id=str(uuid4()),
                                finding_id=row.id,
                                pipeline_id=row.pipeline_id,
                                action="REOPEN",
                                actor="Pipeline execution",
                                detail=f"Finding recurred in run {run_id}",
                                occurred_at=executed_at,
                            )
                        )
                occurrence = session.scalar(
                    select(SecurityFindingOccurrenceModel).where(
                        SecurityFindingOccurrenceModel.finding_id == row.id,
                        SecurityFindingOccurrenceModel.run_id == str(run_id),
                        SecurityFindingOccurrenceModel.step_definition_id
                        == step_definition_id,
                    )
                )
                if occurrence is None:
                    session.add(
                        SecurityFindingOccurrenceModel(
                            id=str(uuid4()),
                            finding_id=row.id,
                            run_id=str(run_id),
                            step_definition_id=step_definition_id,
                            detected_at=executed_at,
                        )
                    )
            session.commit()

    def purge_scan_evidence(self, cutoff):
        with self._session_factory() as session:
            session.execute(
                delete(SecurityFindingOccurrenceModel).where(
                    SecurityFindingOccurrenceModel.detected_at < cutoff
                )
            )
            session.execute(
                delete(SecurityGateOutcomeModel).where(
                    SecurityGateOutcomeModel.evaluated_at < cutoff
                )
            )
            session.execute(
                delete(SecurityScanRunModel).where(
                    SecurityScanRunModel.executed_at < cutoff
                )
            )
            session.commit()

    @staticmethod
    def _upsert_scan(
        session: Session,
        run_id: EntityId,
        pipeline_id: EntityId,
        scanner: str,
        step_id: str,
        status: str,
        executed_at: datetime,
        duration: int,
        count: int,
    ) -> None:
        row = session.scalar(
            select(SecurityScanRunModel).where(
                SecurityScanRunModel.run_id == str(run_id),
                SecurityScanRunModel.step_definition_id == step_id,
            )
        )
        if row is None:
            session.add(
                SecurityScanRunModel(
                    id=str(uuid4()),
                    run_id=str(run_id),
                    pipeline_id=str(pipeline_id),
                    scanner=scanner,
                    step_definition_id=step_id,
                    status=status,
                    findings_count=count,
                    executed_at=executed_at,
                    duration_seconds=duration,
                )
            )
        else:
            row.status, row.findings_count = status, count
            row.executed_at, row.duration_seconds = executed_at, duration

    def list_findings(
        self, pipeline_ids: tuple[EntityId, ...]
    ) -> tuple[SecurityFinding, ...]:
        if not pipeline_ids:
            return ()
        with self._session_factory() as session:
            rows = session.scalars(
                select(SecurityFindingModel)
                .where(SecurityFindingModel.pipeline_id.in_(map(str, pipeline_ids)))
                .order_by(SecurityFindingModel.last_seen_at.desc())
            ).all()
            return tuple(_finding(row) for row in rows)

    def list_findings_for_runs(
        self, run_ids: tuple[EntityId, ...]
    ) -> tuple[SecurityFinding, ...]:
        if not run_ids:
            return ()
        with self._session_factory() as session:
            rows = session.scalars(
                select(SecurityFindingModel)
                .join(
                    SecurityFindingOccurrenceModel,
                    SecurityFindingOccurrenceModel.finding_id
                    == SecurityFindingModel.id,
                )
                .where(
                    SecurityFindingOccurrenceModel.run_id.in_(map(str, run_ids))
                )
                .distinct()
                .order_by(SecurityFindingModel.last_seen_at.desc())
            ).all()
            return tuple(_finding(row) for row in rows)

    def list_scans(
        self, pipeline_ids: tuple[EntityId, ...]
    ) -> tuple[SecurityScanRun, ...]:
        if not pipeline_ids:
            return ()
        with self._session_factory() as session:
            rows = session.scalars(
                select(SecurityScanRunModel)
                .where(SecurityScanRunModel.pipeline_id.in_(map(str, pipeline_ids)))
                .order_by(SecurityScanRunModel.executed_at.desc())
            ).all()
            return tuple(_scan(row) for row in rows)

    def list_gate_outcomes(self, pipeline_ids):
        if not pipeline_ids:
            return ()
        with self._session_factory() as session:
            rows = session.execute(
                select(SecurityGateOutcomeModel, SecurityPolicyVersionModel.version)
                .join(
                    SecurityPolicyVersionModel,
                    SecurityGateOutcomeModel.policy_version_id
                    == SecurityPolicyVersionModel.id,
                )
                .where(SecurityGateOutcomeModel.pipeline_id.in_(map(str, pipeline_ids)))
                .order_by(SecurityGateOutcomeModel.evaluated_at.desc())
            ).all()
            return tuple(
                SecurityGateOutcome(
                    id=EntityId(row.id),
                    run_id=EntityId(row.run_id),
                    pipeline_id=EntityId(row.pipeline_id),
                    policy_version=version,
                    gate=row.gate,
                    status=row.status,
                    reason=row.reason,
                    evaluated_at=row.evaluated_at,
                )
                for row, version in rows
            )

    def list_audit_events(self, pipeline_ids):
        if not pipeline_ids:
            return ()
        with self._session_factory() as session:
            rows = session.scalars(
                select(SecurityFindingAuditEventModel)
                .where(
                    SecurityFindingAuditEventModel.pipeline_id.in_(
                        map(str, pipeline_ids)
                    )
                )
                .order_by(SecurityFindingAuditEventModel.occurred_at.desc())
            ).all()
            return tuple(
                SecurityFindingAuditEvent(
                    id=EntityId(row.id),
                    finding_id=EntityId(row.finding_id),
                    pipeline_id=EntityId(row.pipeline_id),
                    action=row.action,
                    actor=row.actor,
                    detail=row.detail,
                    occurred_at=row.occurred_at,
                )
                for row in rows
            )

    def transition(
        self,
        finding_id,
        pipeline_ids,
        action,
        actor,
        assignee=None,
        reason=None,
        expires_at=None,
    ):
        now = datetime.now().astimezone()
        with self._session_factory() as session:
            row = session.scalar(
                select(SecurityFindingModel).where(
                    SecurityFindingModel.id == str(finding_id),
                    SecurityFindingModel.pipeline_id.in_(map(str, pipeline_ids)),
                )
            )
            if row is None:
                return None
            allowed_states = {
                "acknowledge": {"OPEN"},
                "resolve": {"ACKNOWLEDGED"},
                "exception": {"ACKNOWLEDGED"},
                "reopen": {"RESOLVED", "EXCEPTION"},
            }
            if action in allowed_states and row.status not in allowed_states[action]:
                raise ValueError(f"cannot {action} finding in {row.status} state")
            if action == "assign":
                row.assigned_to = assignee
            elif action == "acknowledge":
                row.status, row.acknowledged_at = "ACKNOWLEDGED", now
            elif action == "resolve":
                row.status = "RESOLVED"
            elif action == "reopen":
                row.status, row.exception_reason, row.exception_expires_at = (
                    "OPEN",
                    None,
                    None,
                )
            elif action == "exception":
                row.status, row.exception_reason, row.exception_expires_at = (
                    "EXCEPTION",
                    reason,
                    expires_at,
                )
            else:
                raise ValueError("unsupported security finding action")
            detail = reason or assignee or f"Finding {action}"
            session.add(
                SecurityFindingAuditEventModel(
                    id=str(uuid4()),
                    finding_id=row.id,
                    pipeline_id=row.pipeline_id,
                    action=action.upper(),
                    actor=actor,
                    detail=detail,
                    occurred_at=now,
                )
            )
            session.commit()
            session.refresh(row)
            return _finding(row)


class InMemorySecurityFindingStore:
    def __init__(self) -> None:
        self._findings: dict[tuple[EntityId, str], SecurityFinding] = {}
        self._scans: dict[tuple[EntityId, str], SecurityScanRun] = {}
        self._occurrences: set[tuple[EntityId, EntityId, str]] = set()
        self._gates = {}
        self._audit = []
        self._lock = RLock()

    def ingest(
        self,
        run_id,
        pipeline_id,
        scanner,
        step_definition_id,
        status,
        executed_at,
        duration_seconds,
        findings,
        policy_version=1,
        policy_definition=None,
    ) -> None:
        with self._lock:
            scan_key = (run_id, step_definition_id)
            existing_scan = self._scans.get(scan_key)
            self._scans[scan_key] = SecurityScanRun(
                id=existing_scan.id if existing_scan else uuid4(),
                run_id=run_id,
                pipeline_id=pipeline_id,
                scanner=scanner,
                step_definition_id=step_definition_id,
                status=status,
                findings_count=len(findings),
                executed_at=executed_at,
                duration_seconds=duration_seconds,
            )
            self._gates[scan_key] = SecurityGateOutcome(
                id=uuid4(),
                run_id=run_id,
                pipeline_id=pipeline_id,
                policy_version=policy_version,
                gate=step_definition_id,
                status=status,
                reason=f"{len(findings)} normalized finding(s)",
                evaluated_at=executed_at,
            )
            for item in findings:
                key = (pipeline_id, item.fingerprint)
                current = self._findings.get(key)
                self._findings[key] = SecurityFinding(
                    id=current.id if current else uuid4(),
                    pipeline_id=pipeline_id,
                    fingerprint=item.fingerprint,
                    scanner=item.scanner,
                    rule=item.rule,
                    title=item.title,
                    severity=item.severity,
                    source_location=item.source_location,
                    vulnerability_id=item.vulnerability_id,
                    description=item.description,
                    recommended_action=item.recommended_action,
                    first_seen_at=current.first_seen_at if current else executed_at,
                    last_seen_at=executed_at,
                    status="OPEN"
                    if current is None or current.status == "RESOLVED"
                    else current.status,
                )
                self._occurrences.add(
                    (self._findings[key].id, run_id, step_definition_id)
                )
                if current is None:
                    self._audit.append(
                        SecurityFindingAuditEvent(
                            id=uuid4(),
                            finding_id=self._findings[key].id,
                            pipeline_id=pipeline_id,
                            action="DETECTED",
                            actor="Pipeline execution",
                            detail=f"Detected by {item.scanner} in run {run_id}",
                            occurred_at=executed_at,
                        )
                    )
                elif current.status == "RESOLVED":
                    self._audit.append(
                        SecurityFindingAuditEvent(
                            id=uuid4(),
                            finding_id=self._findings[key].id,
                            pipeline_id=pipeline_id,
                            action="REOPEN",
                            actor="Pipeline execution",
                            detail=f"Finding recurred in run {run_id}",
                            occurred_at=executed_at,
                        )
                    )

    def purge_scan_evidence(self, cutoff):
        with self._lock:
            self._scans = {
                key: item
                for key, item in self._scans.items()
                if item.executed_at >= cutoff
            }
            self._gates = {
                key: item
                for key, item in self._gates.items()
                if item.evaluated_at >= cutoff
            }

    def list_findings(self, pipeline_ids):
        allowed = set(pipeline_ids)
        return tuple(
            sorted(
                (
                    item
                    for item in self._findings.values()
                    if item.pipeline_id in allowed
                ),
                key=lambda item: item.last_seen_at,
                reverse=True,
            )
        )

    def list_findings_for_runs(self, run_ids):
        allowed = set(run_ids)
        finding_ids = {
            finding_id
            for finding_id, run_id, _step_id in self._occurrences
            if run_id in allowed
        }
        return tuple(
            sorted(
                (
                    item
                    for item in self._findings.values()
                    if item.id in finding_ids
                ),
                key=lambda item: item.last_seen_at,
                reverse=True,
            )
        )

    def list_scans(self, pipeline_ids):
        allowed = set(pipeline_ids)
        return tuple(
            sorted(
                (item for item in self._scans.values() if item.pipeline_id in allowed),
                key=lambda item: item.executed_at,
                reverse=True,
            )
        )

    def list_gate_outcomes(self, pipeline_ids):
        allowed = set(pipeline_ids)
        return tuple(
            item for item in self._gates.values() if item.pipeline_id in allowed
        )

    def list_audit_events(self, pipeline_ids):
        allowed = set(pipeline_ids)
        return tuple(
            item for item in reversed(self._audit) if item.pipeline_id in allowed
        )

    def transition(
        self,
        finding_id,
        pipeline_ids,
        action,
        actor,
        assignee=None,
        reason=None,
        expires_at=None,
    ):
        from dataclasses import replace

        now = datetime.now().astimezone()
        allowed = set(pipeline_ids)
        with self._lock:
            match = next(
                (
                    key
                    for key, item in self._findings.items()
                    if item.id == finding_id and item.pipeline_id in allowed
                ),
                None,
            )
            if match is None:
                return None
            item = self._findings[match]
            allowed_states = {
                "acknowledge": {"OPEN"},
                "resolve": {"ACKNOWLEDGED"},
                "exception": {"ACKNOWLEDGED"},
                "reopen": {"RESOLVED", "EXCEPTION"},
            }
            if action in allowed_states and item.status not in allowed_states[action]:
                raise ValueError(f"cannot {action} finding in {item.status} state")
            changes = {}
            if action == "assign":
                changes["assigned_to"] = assignee
            elif action == "acknowledge":
                changes.update(status="ACKNOWLEDGED", acknowledged_at=now)
            elif action == "resolve":
                changes["status"] = "RESOLVED"
            elif action == "reopen":
                changes.update(
                    status="OPEN", exception_reason=None, exception_expires_at=None
                )
            elif action == "exception":
                changes.update(
                    status="EXCEPTION",
                    exception_reason=reason,
                    exception_expires_at=expires_at,
                )
            else:
                raise ValueError("unsupported security finding action")
            item = replace(item, **changes)
            self._findings[match] = item
            self._audit.append(
                SecurityFindingAuditEvent(
                    id=uuid4(),
                    finding_id=item.id,
                    pipeline_id=item.pipeline_id,
                    action=action.upper(),
                    actor=actor,
                    detail=reason or assignee or f"Finding {action}",
                    occurred_at=now,
                )
            )
            return item
