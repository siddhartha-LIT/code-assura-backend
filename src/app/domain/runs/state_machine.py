from dataclasses import replace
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


def transition(
    entity: ExecutionEntity, target: ExecutionStatus
) -> ExecutionEntity:
    validate_transition(entity.status, target)
    return replace(entity, status=target)
