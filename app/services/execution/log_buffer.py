import asyncio
import logging
import time
from collections.abc import Callable

from app.domain.common.identifiers import EntityId
from app.domain.runs.models import (
    MAX_STEP_LOG_CONTENT_LENGTH,
    PendingStepLogEntry,
    StepLogEntry,
)
from app.services.execution.security import SecretRedactor, StreamingSecretRedactor

logger = logging.getLogger(__name__)
_TRUNCATION_MESSAGE = "\n[SDLC] log output truncated: configured step quota reached\n"


class BufferedStepLogWriter:
    """Redact, bound, and persist stable log records in retry-safe batches."""

    def __init__(
        self,
        step_run_id: EntityId,
        write_batch: Callable[
            [tuple[PendingStepLogEntry, ...]], tuple[StepLogEntry, ...]
        ],
        *,
        batch_size: int = 50,
        batch_max_bytes: int = 262_144,
        step_max_bytes: int = 10_485_760,
        flush_interval_seconds: float = 0.5,
        max_retries: int = 3,
        retry_backoff_seconds: float = 0.05,
        redactor: SecretRedactor | None = None,
    ) -> None:
        if batch_size < 1 or batch_max_bytes < 1 or step_max_bytes < 1:
            raise ValueError("log batch and quota limits must be positive")
        if flush_interval_seconds <= 0 or max_retries < 0:
            raise ValueError("log flush interval and retry count are invalid")
        self._step_run_id = step_run_id
        self._write_batch = write_batch
        self._batch_size = batch_size
        self._batch_max_bytes = batch_max_bytes
        self._step_max_bytes = step_max_bytes
        self._flush_interval_seconds = flush_interval_seconds
        self._max_retries = max_retries
        self._retry_backoff_seconds = retry_backoff_seconds
        self._redactor = redactor or SecretRedactor()
        self._stream_redactor = StreamingSecretRedactor(self._redactor)
        self._pending: list[PendingStepLogEntry] = []
        self._pending_bytes = 0
        self._accepted_bytes = 0
        self._timer: asyncio.TimerHandle | None = None
        self._flush_failure: BaseException | None = None
        self._closed = False
        self._quota_reached = False
        self._flush_count = 0
        self._retry_count = 0
        self._persisted_entries = 0
        self._persisted_bytes = 0

    @property
    def quota_reached(self) -> bool:
        return self._quota_reached

    @property
    def metrics(self) -> dict[str, int]:
        return {
            "flush_count": self._flush_count,
            "retry_count": self._retry_count,
            "persisted_entries": self._persisted_entries,
            "persisted_bytes": self._persisted_bytes,
            "pending_entries": len(self._pending),
            "pending_bytes": self._pending_bytes,
        }

    def append(self, stream: str, content: str) -> str:
        if self._closed:
            raise RuntimeError("step log buffer is closed")
        self._retry_failed_flush()
        if self._quota_reached:
            return ""
        emitted = self._stream_redactor.feed(stream, content)
        accepted = "".join(self._queue(stream, item) for item in emitted)
        return accepted

    def _queue(self, stream: str, content: str) -> str:
        accepted = self._apply_step_quota(content)
        for offset in range(0, len(accepted), MAX_STEP_LOG_CONTENT_LENGTH):
            chunk = accepted[offset : offset + MAX_STEP_LOG_CONTENT_LENGTH]
            if not chunk:
                continue
            entry = PendingStepLogEntry(
                step_run_id=self._step_run_id, stream=stream, content=chunk
            )
            self._pending.append(entry)
            self._pending_bytes += len(chunk.encode("utf-8"))
            if (
                len(self._pending) >= self._batch_size
                or self._pending_bytes >= self._batch_max_bytes
            ):
                self.flush()
        if self._pending and self._timer is None:
            self._timer = asyncio.get_running_loop().call_later(
                self._flush_interval_seconds, self._flush_from_timer
            )
        return accepted

    def flush(self) -> None:
        self._cancel_timer()
        while self._pending:
            batch = self._next_batch()
            persisted = self._write_with_retry(batch)
            if {entry.id for entry in persisted} != {entry.id for entry in batch}:
                raise RuntimeError("log persistence did not acknowledge the full batch")
            self._flush_count += 1
            self._persisted_entries += len(batch)
            self._persisted_bytes += sum(
                len(entry.content.encode("utf-8")) for entry in batch
            )
            del self._pending[: len(batch)]
            self._pending_bytes -= sum(
                len(entry.content.encode("utf-8")) for entry in batch
            )
        self._flush_failure = None

    def close(self) -> None:
        if self._closed:
            return
        self._cancel_timer()
        self._retry_failed_flush()
        self.flush_redaction()
        self.flush()
        self._closed = True

    def flush_redaction(self) -> None:
        for stream, content in self._stream_redactor.finalize():
            self._queue(stream, content)

    def _apply_step_quota(self, content: str) -> str:
        encoded = content.encode("utf-8")
        remaining = self._step_max_bytes - self._accepted_bytes
        if len(encoded) <= remaining:
            self._accepted_bytes += len(encoded)
            return content
        marker = _TRUNCATION_MESSAGE.encode("utf-8")
        prefix = encoded[: max(0, remaining - len(marker))].decode(
            "utf-8", errors="ignore"
        )
        accepted = prefix + _TRUNCATION_MESSAGE
        if len(accepted.encode("utf-8")) > remaining:
            accepted = marker[:remaining].decode("utf-8", errors="ignore")
        self._accepted_bytes += len(accepted.encode("utf-8"))
        self._quota_reached = True
        return accepted

    def _next_batch(self) -> tuple[PendingStepLogEntry, ...]:
        selected: list[PendingStepLogEntry] = []
        selected_bytes = 0
        for entry in self._pending:
            entry_bytes = len(entry.content.encode("utf-8"))
            if selected and (
                len(selected) >= self._batch_size
                or selected_bytes + entry_bytes > self._batch_max_bytes
            ):
                break
            selected.append(entry)
            selected_bytes += entry_bytes
        return tuple(selected)

    def _write_with_retry(
        self, batch: tuple[PendingStepLogEntry, ...]
    ) -> tuple[StepLogEntry, ...]:
        for attempt in range(self._max_retries + 1):
            try:
                return self._write_batch(batch)
            except Exception:
                if attempt >= self._max_retries:
                    logger.exception(
                        "step log persistence failed after %s attempts", attempt + 1
                    )
                    raise
                self._retry_count += 1
                logger.warning(
                    "step log persistence failed; retrying batch (attempt %s/%s)",
                    attempt + 1,
                    self._max_retries + 1,
                )
                time.sleep(self._retry_backoff_seconds * (2**attempt))
        raise AssertionError("unreachable")

    def _flush_from_timer(self) -> None:
        self._timer = None
        try:
            self.flush()
        except BaseException as exc:
            self._flush_failure = exc

    def _retry_failed_flush(self) -> None:
        if self._flush_failure is None:
            return
        self._flush_failure = None
        self.flush()

    def _cancel_timer(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
