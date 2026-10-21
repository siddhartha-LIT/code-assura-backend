from typing import Protocol

from app.core.exceptions import OperationNotReadyError
from app.domain.isolated_runner import (
    IsolatedJobHandle,
    IsolatedJobRequest,
    IsolatedJobResult,
    RunnerCapability,
)


class IsolatedExecutionProvider(Protocol):
    capabilities: frozenset[RunnerCapability]

    def supports(self, request: IsolatedJobRequest) -> bool: ...
    async def submit(self, request: IsolatedJobRequest) -> IsolatedJobHandle: ...
    async def status(self, handle: IsolatedJobHandle) -> IsolatedJobResult: ...
    async def cancel(self, handle: IsolatedJobHandle) -> None: ...
    async def logs(
        self, handle: IsolatedJobHandle, cursor: str | None
    ) -> tuple[str, str | None]: ...
    async def cleanup(self, handle: IsolatedJobHandle) -> None: ...


class RunnerProviderRegistry:
    def __init__(self, *providers: IsolatedExecutionProvider) -> None:
        self._providers = providers

    def select(self, request: IsolatedJobRequest) -> IsolatedExecutionProvider:
        matches = [item for item in self._providers if item.supports(request)]
        if len(matches) != 1:
            raise OperationNotReadyError(
                "exactly one authorized isolated runner must satisfy "
                "the requested capabilities"
            )
        return matches[0]
