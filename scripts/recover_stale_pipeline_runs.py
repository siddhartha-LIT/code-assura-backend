"""Safely plan or apply recovery of the eight audited orphaned pipeline runs.

Dry-run is the default. Applying requires ``--apply`` and uses row locks, exact
status preconditions, and one database transaction. No execution logs, reports,
artifacts, or existing runtime outputs are removed.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.session import SessionFactory
from app.domain.runs.status import ExecutionStatus
from app.models.identity import AuditEventModel
from app.models.pipeline import PipelineModel
from app.models.project import ProjectModel
from app.models.run import PipelineRunModel, StageRunModel, StepRunModel

RECOVERY_SOURCE = "phase-6b-stale-run-recovery"
DEFAULT_REASON = (
    "Execution owner was absent after backend restart and runtime inspection; "
    "the nonterminal database record was recovered without asserting an "
    "application or scanner failure."
)
EXPECTED_RUNS: dict[str, str] = {
    "01b3288f-b6a2-47d0-9fa1-f70778d7fd18": ExecutionStatus.RUNNING.value,
    "0332403a-f9ad-47fb-b705-c6a8cc8644eb": ExecutionStatus.RUNNING.value,
    "2a406aac-4d9b-4c62-aa25-da111e0b1dd1": ExecutionStatus.RUNNING.value,
    "7557622a-b9c6-459e-8600-db837db095ab": ExecutionStatus.PENDING.value,
    "795ff5f2-c38b-4c0c-bb81-9d88b344db49": ExecutionStatus.RUNNING.value,
    "adb4f7b0-cad2-43ff-acf9-66cb084799d3": ExecutionStatus.RUNNING.value,
    "be10a7eb-ae3a-4dce-915c-97995b844f82": ExecutionStatus.RUNNING.value,
    "d264289a-8fb2-4006-910e-d6bb33ce41d7": ExecutionStatus.RUNNING.value,
}
RECOVERABLE_CHILD_STATUSES = (
    ExecutionStatus.PENDING.value,
    ExecutionStatus.QUEUED.value,
    ExecutionStatus.RUNNING.value,
    ExecutionStatus.WAITING_APPROVAL.value,
)
AUDIT_KEYS = {
    "source": "_orvion_recovery_source",
    "reason": "_orvion_recovery_reason",
    "correlation_id": "_orvion_recovery_correlation_id",
    "recovered_at": "_orvion_recovered_at",
    "previous_status": "_orvion_recovery_previous_status",
}


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Apply the displayed recovery atomically; default is dry-run.",
    )
    parser.add_argument("--reason", default=DEFAULT_REASON)
    parser.add_argument(
        "--correlation-id",
        default=None,
        help="Operator/change-ticket correlation ID (generated if omitted).",
    )
    return parser.parse_args(argv)


def classify_run(row: PipelineRunModel) -> str:
    outputs = row.runtime_outputs or {}
    if (
        row.status == ExecutionStatus.CANCELLED.value
        and outputs.get(AUDIT_KEYS["source"]) == RECOVERY_SOURCE
    ):
        return "already_recovered"
    if row.status == EXPECTED_RUNS[row.id]:
        return "would_recover"
    return "conflict"


def _load_runs(session: Session, *, lock: bool) -> list[tuple[Any, ...]]:
    statement = (
        select(
            PipelineRunModel,
            PipelineModel.name,
            ProjectModel.name,
            ProjectModel.organization_id,
        )
        .join(PipelineModel, PipelineModel.id == PipelineRunModel.pipeline_id)
        .join(ProjectModel, ProjectModel.id == PipelineModel.project_id)
        .where(PipelineRunModel.id.in_(tuple(EXPECTED_RUNS)))
        .order_by(PipelineRunModel.id)
    )
    if lock:
        statement = statement.with_for_update(of=PipelineRunModel)
    return list(session.execute(statement).all())


def _child_statuses(session: Session) -> tuple[Counter[str], Counter[str]]:
    run_ids = tuple(EXPECTED_RUNS)
    stage_statuses = session.execute(
        select(StageRunModel.status).where(StageRunModel.pipeline_run_id.in_(run_ids))
    ).scalars()
    step_statuses = session.execute(
        select(StepRunModel.status)
        .join(StageRunModel, StageRunModel.id == StepRunModel.stage_run_id)
        .where(StageRunModel.pipeline_run_id.in_(run_ids))
    ).scalars()
    return Counter(stage_statuses), Counter(step_statuses)


def _metadata(
    *, reason: str, correlation_id: str, recovered_at: datetime, previous_status: str
) -> dict[str, str]:
    return {
        AUDIT_KEYS["source"]: RECOVERY_SOURCE,
        AUDIT_KEYS["reason"]: reason,
        AUDIT_KEYS["correlation_id"]: correlation_id,
        AUDIT_KEYS["recovered_at"]: recovered_at.isoformat(),
        AUDIT_KEYS["previous_status"]: previous_status,
    }


def recover(
    session: Session,
    *,
    apply: bool,
    reason: str,
    correlation_id: str,
    recovered_at: datetime,
) -> dict[str, Any]:
    rows = _load_runs(session, lock=apply)
    found_ids = {row[0].id for row in rows}
    missing = sorted(set(EXPECTED_RUNS) - found_ids)
    if missing:
        raise RuntimeError(f"recovery aborted; target runs missing: {missing}")

    run_results: list[dict[str, Any]] = []
    conflicts: list[str] = []
    actionable: list[tuple[PipelineRunModel, str, str, Any]] = []
    for run, pipeline_name, project_name, organization_id in rows:
        action = classify_run(run)
        if action == "conflict":
            conflicts.append(
                f"{run.id}: expected={EXPECTED_RUNS[run.id]}, actual={run.status}"
            )
        elif action == "would_recover":
            actionable.append((run, pipeline_name, project_name, organization_id))
        run_results.append(
            {
                "run_id": run.id,
                "project": project_name,
                "pipeline": pipeline_name,
                "current_status": run.status,
                "expected_status": EXPECTED_RUNS[run.id],
                "proposed_status": ExecutionStatus.CANCELLED.value,
                "action": action,
                "organization_id": str(organization_id) if organization_id else None,
            }
        )
    if conflicts:
        detail = "; ".join(conflicts)
        raise RuntimeError(f"recovery aborted; concurrency/status conflict: {detail}")

    stage_statuses, step_statuses = _child_statuses(session)
    if apply and actionable:
        actionable_ids = tuple(item[0].id for item in actionable)
        session.query(StageRunModel).filter(
            StageRunModel.pipeline_run_id.in_(actionable_ids),
            StageRunModel.status.in_(RECOVERABLE_CHILD_STATUSES),
        ).update(
            {
                StageRunModel.status: ExecutionStatus.CANCELLED.value,
                StageRunModel.finished_at: recovered_at,
            },
            synchronize_session=False,
        )
        session.query(StepRunModel).filter(
            StepRunModel.stage_run_id.in_(
                select(StageRunModel.id).where(
                    StageRunModel.pipeline_run_id.in_(actionable_ids)
                )
            ),
            StepRunModel.status.in_(RECOVERABLE_CHILD_STATUSES),
        ).update(
            {
                StepRunModel.status: ExecutionStatus.CANCELLED.value,
                StepRunModel.finished_at: recovered_at,
            },
            synchronize_session=False,
        )
        for run, _pipeline, _project, organization_id in actionable:
            previous_status = run.status
            run.status = ExecutionStatus.CANCELLED.value
            run.finished_at = recovered_at
            run.runtime_outputs = {
                **(run.runtime_outputs or {}),
                **_metadata(
                    reason=reason,
                    correlation_id=correlation_id,
                    recovered_at=recovered_at,
                    previous_status=previous_status,
                ),
            }
            if organization_id is not None:
                session.add(
                    AuditEventModel(
                        organization_id=organization_id,
                        actor_type="system",
                        action="pipeline_run.recover_stale",
                        resource_type="pipeline_run",
                        resource_id=run.id,
                        decision="allowed",
                        sanitized_metadata={
                            "source": RECOVERY_SOURCE,
                            "reason": reason,
                            "previous_status": previous_status,
                            "new_status": ExecutionStatus.CANCELLED.value,
                        },
                        correlation_id=correlation_id,
                        occurred_at=recovered_at,
                    )
                )
        session.flush()

    return {
        "mode": "APPLY" if apply else "DRY_RUN",
        "target_status": ExecutionStatus.CANCELLED.value,
        "reason": reason,
        "correlation_id": correlation_id,
        "target_count": len(rows),
        "would_recover_count": len(actionable),
        "already_recovered_count": sum(
            result["action"] == "already_recovered" for result in run_results
        ),
        "recoverable_stage_count": sum(
            stage_statuses[status] for status in RECOVERABLE_CHILD_STATUSES
        ),
        "recoverable_step_count": sum(
            step_statuses[status] for status in RECOVERABLE_CHILD_STATUSES
        ),
        "audit": (
            "identity.audit_events for owned projects; atomic reserved runtime_outputs "
            "evidence for legacy unowned projects"
        ),
        "runs": run_results,
    }


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    reason = args.reason.strip()
    if not reason:
        raise SystemExit("--reason must not be empty")
    correlation_id = args.correlation_id or f"phase6b-{uuid4()}"
    recovered_at = datetime.now(UTC)

    with SessionFactory() as session:
        try:
            result = recover(
                session,
                apply=args.apply,
                reason=reason,
                correlation_id=correlation_id,
                recovered_at=recovered_at,
            )
            if args.apply:
                session.commit()
            else:
                session.rollback()
        except Exception:
            session.rollback()
            raise

    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
