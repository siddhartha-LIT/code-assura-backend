"""Integrity-verifying durable artifact storage contract."""

from hashlib import sha256
from typing import Protocol
from uuid import UUID

from app.core.exceptions import OperationNotReadyError, UpstreamUnavailableError
from app.domain.isolated_runner import ArtifactReference


class ArtifactBlobTransport(Protocol):
    async def put(self, object_name: str, content: bytes) -> None: ...
    async def get(self, object_name: str) -> bytes: ...
    async def exists(self, object_name: str) -> bool: ...


class VerifiedArtifactStore:
    def __init__(self, transport: ArtifactBlobTransport | None) -> None:
        self._transport = transport

    async def persist(
        self, organization_id: UUID, run_id: UUID, name: str, content: bytes
    ) -> ArtifactReference:
        if self._transport is None:
            raise OperationNotReadyError("durable artifact storage is not configured")
        digest = sha256(content).hexdigest()
        safe_name = name.replace("\\", "/").rsplit("/", 1)[-1]
        if not safe_name or safe_name in {".", ".."}:
            raise OperationNotReadyError("artifact name is invalid")
        object_name = (
            f"organizations/{organization_id}/runs/{run_id}/{digest}/{safe_name}"
        )
        await self._transport.put(object_name, content)
        if not await self._transport.exists(object_name):
            raise UpstreamUnavailableError(
                "artifact storage did not confirm persistence"
            )
        stored = await self._transport.get(object_name)
        if sha256(stored).hexdigest() != digest:
            raise UpstreamUnavailableError("artifact integrity verification failed")
        return ArtifactReference(uri=f"azure-blob://{object_name}", sha256=digest)
