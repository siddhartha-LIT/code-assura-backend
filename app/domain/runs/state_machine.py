from dataclasses import fields, replace
from datetime import UTC, datetime
from typing import TypeVar

from app.domain.common.errors import IllegalStateTransition
from app.domain.runs.models import PipelineRun, StageRun, StepRun
from app.domain.runs.status import ExecutionStatus

ALLOWED_TRANSITIONS: dict[ExecutionStatus, frozenset[ExecutionStatus]] = {
    ExecutionStatus.PENDING: frozenset(
        {
            ExecutionStatus.QUEUED,
            ExecutionStatus.WAITING_APPROVAL,
            ExecutionStatus.BLOCKED,
            ExecutionStatus.SKIPPED,
            ExecutionStatus.CANCELLED,
        }
    ),
    ExecutionStatus.QUEUED: frozenset(
        {
            ExecutionStatus.RUNNING,
            ExecutionStatus.FAILED,
            ExecutionStatus.CANCELLED,
        }
    ),
    ExecutionStatus.RUNNING: frozenset(
        {
            ExecutionStatus.PASSED,
            ExecutionStatus.FAILED,
            ExecutionStatus.SKIPPED,
            ExecutionStatus.CANCELLED,
        }
    ),
    ExecutionStatus.WAITING_APPROVAL: frozenset(
        {
            ExecutionStatus.PASSED,
            ExecutionStatus.FAILED,
            ExecutionStatus.CANCELLED,
        }
    ),
    ExecutionStatus.PASSED: frozenset(),
    ExecutionStatus.FAILED: frozenset(),
    ExecutionStatus.BLOCKED: frozenset(),
    ExecutionStatus.CANCELLED: frozenset(),
    ExecutionStatus.SKIPPED: frozenset(),
}

ExecutionEntity = TypeVar("ExecutionEntity", PipelineRun, StageRun, StepRun)


def can_transition(current: ExecutionStatus, target: ExecutionStatus) -> bool:
    return target in ALLOWED_TRANSITIONS[current]


def validate_transition(current: ExecutionStatus, target: ExecutionStatus) -> None:
    if not can_transition(current, target):
        raise IllegalStateTransition(
            f"illegal execution transition: {current.value} -> {target.value}"
        )


def transition(entity: ExecutionEntity, target: ExecutionStatus) -> ExecutionEntity:
    validate_transition(entity.status, target)
    changes = {"status": target}
    field_names = {item.name for item in fields(entity)}
    now = datetime.now(UTC)
    if target is ExecutionStatus.RUNNING and "started_at" in field_names:
        changes["started_at"] = getattr(entity, "started_at", None) or now
    if target in {
        ExecutionStatus.PASSED,
        ExecutionStatus.FAILED,
        ExecutionStatus.BLOCKED,
        ExecutionStatus.CANCELLED,
        ExecutionStatus.SKIPPED,
    } and "finished_at" in field_names:
        changes["finished_at"] = now
    return replace(entity, **changes)
