from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True, slots=True)
class CommandExecutionResult:
    stdout: str
    stderr: str
    exit_code: int | None
    started_at: datetime
    finished_at: datetime
    timed_out: bool = False
    outputs: tuple[tuple[str, str], ...] = ()
    stdout_streamed: bool = False
    stderr_streamed: bool = False
    stdout_truncated: bool = False
    stderr_truncated: bool = False
    skipped: bool = False

    @property
    def succeeded(self) -> bool:
        return not self.timed_out and self.exit_code == 0

    @property
    def duration_seconds(self) -> float:
        return (self.finished_at - self.started_at).total_seconds()
