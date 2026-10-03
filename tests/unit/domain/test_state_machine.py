import pytest

from app.domain.common.errors import IllegalStateTransition
from app.domain.runs.state_machine import (
    ALLOWED_TRANSITIONS,
    validate_transition,
)
from app.domain.runs.status import ExecutionStatus

VALID_TRANSITIONS = tuple(
    (current, target)
    for current, targets in ALLOWED_TRANSITIONS.items()
    for target in targets
)


@pytest.mark.parametrize(("current", "target"), VALID_TRANSITIONS)
def test_all_declared_transitions_are_valid(
    current: ExecutionStatus, target: ExecutionStatus
) -> None:
    validate_transition(current, target)


@pytest.mark.parametrize(
    ("current", "target"),
    [
        (ExecutionStatus.PENDING, ExecutionStatus.PASSED),
        (ExecutionStatus.RUNNING, ExecutionStatus.BLOCKED),
        (ExecutionStatus.PASSED, ExecutionStatus.RUNNING),
        (ExecutionStatus.FAILED, ExecutionStatus.QUEUED),
        (ExecutionStatus.CANCELLED, ExecutionStatus.CANCELLED),
    ],
)
def test_invalid_transitions_are_rejected(
    current: ExecutionStatus, target: ExecutionStatus
) -> None:
    with pytest.raises(IllegalStateTransition):
        validate_transition(current, target)
