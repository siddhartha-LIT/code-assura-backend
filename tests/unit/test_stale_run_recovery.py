from argparse import Namespace

from app.domain.runs.status import ExecutionStatus
from scripts.recover_stale_pipeline_runs import (
    AUDIT_KEYS,
    EXPECTED_RUNS,
    RECOVERY_SOURCE,
    classify_run,
    parse_args,
)


class _Run:
    def __init__(self, run_id: str, status: str, outputs: dict[str, str] | None = None):
        self.id = run_id
        self.status = status
        self.runtime_outputs = outputs or {}


def test_recovery_targets_exact_expected_status_set() -> None:
    assert len(EXPECTED_RUNS) == 8
    assert list(EXPECTED_RUNS.values()).count(ExecutionStatus.RUNNING.value) == 7
    assert list(EXPECTED_RUNS.values()).count(ExecutionStatus.PENDING.value) == 1


def test_recovery_is_dry_run_by_default() -> None:
    args: Namespace = parse_args([])
    assert args.apply is False


def test_classification_is_idempotent_and_fails_closed() -> None:
    run_id = next(iter(EXPECTED_RUNS))
    assert classify_run(_Run(run_id, EXPECTED_RUNS[run_id])) == "would_recover"
    assert (
        classify_run(
            _Run(
                run_id,
                ExecutionStatus.CANCELLED.value,
                {AUDIT_KEYS["source"]: RECOVERY_SOURCE},
            )
        )
        == "already_recovered"
    )
    assert classify_run(_Run(run_id, ExecutionStatus.PASSED.value)) == "conflict"
