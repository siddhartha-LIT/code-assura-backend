import hmac
from datetime import UTC, datetime, timedelta
from typing import Protocol
from uuid import UUID

from app.core.exceptions import OperationNotReadyError
from app.domain.runner_readiness import (
    FULL_CI_CAPABILITIES,
    LOCAL_DOCKER_CAPABILITIES,
    RunnerProvider,
    RunnerReadiness,
    RunnerRegistration,
)


class RunnerRegistrationStorePort(Protocol):
    def save(self, registration: RunnerRegistration) -> RunnerRegistration: ...
    def get(
        self, organization_id: UUID, provider: RunnerProvider
    ) -> RunnerRegistration | None: ...


class RunnerReadinessService:
    def __init__(
        self,
        store: RunnerRegistrationStorePort,
        *,
        provider: str,
        token: str | None,
        organization_id: str | None,
        ttl_seconds: int,
    ) -> None:
        self._store = store
        self._provider = RunnerProvider(provider)
        self._token = token
        self._organization_id = UUID(organization_id) if organization_id else None
        self._ttl_seconds = ttl_seconds

    @property
    def provider(self) -> RunnerProvider:
        return self._provider

    def heartbeat(
        self,
        *,
        token: str,
        worker_id: str,
        capabilities: tuple[str, ...],
        blockers: tuple[str, ...],
    ) -> RunnerRegistration:
        if self._provider is not RunnerProvider.LOCAL_DOCKER:
            raise OperationNotReadyError(
                "LOCAL_DOCKER is not the selected runner provider"
            )
        if not self._token or not hmac.compare_digest(token, self._token):
            raise PermissionError("invalid worker credential")
        if self._organization_id is None:
            raise OperationNotReadyError("local worker organization is not configured")
        if not worker_id.strip() or set(capabilities) - set(LOCAL_DOCKER_CAPABILITIES):
            raise OperationNotReadyError("worker capability registration is invalid")
        now = datetime.now(UTC)
        return self._store.save(
            RunnerRegistration(
                organization_id=self._organization_id,
                worker_id=worker_id.strip()[:255],
                provider=RunnerProvider.LOCAL_DOCKER,
                capabilities=tuple(sorted(set(capabilities))),
                blockers=tuple(item[:500] for item in blockers),
                heartbeat_at=now,
                expires_at=now + timedelta(seconds=self._ttl_seconds),
            )
        )

    def readiness(self, organization_id: UUID) -> RunnerReadiness:
        return self.readiness_for(organization_id, FULL_CI_CAPABILITIES)

    def readiness_for(
        self, organization_id: UUID, required_capabilities: frozenset[str]
    ) -> RunnerReadiness:
        now = datetime.now(UTC)
        if self._provider is RunnerProvider.DISABLED:
            return RunnerReadiness(
                self._provider,
                False,
                (),
                ("Runner provider is disabled",),
                None,
                None,
                None,
                now,
            )
        if self._provider is RunnerProvider.AZURE:
            return RunnerReadiness(
                self._provider,
                False,
                (),
                (
                    "Azure provider is selected; use the existing Azure runner "
                    "readiness contract",
                ),
                None,
                None,
                None,
                now,
            )
        registration = self._store.get(organization_id, self._provider)
        if registration is None:
            return RunnerReadiness(
                self._provider,
                False,
                (),
                ("No authenticated LOCAL_DOCKER worker heartbeat received",),
                None,
                None,
                None,
                now,
            )
        blockers = list(registration.blockers)
        if required_capabilities.issubset(
            {"SOURCE", "VALIDATE", "PREPARE", "TEST", "SECURITY"}
        ):
            blockers = [
                blocker
                for blocker in blockers
                if blocker
                != "Authorized ACR build and publish target is not configured"
            ]
        if registration.expires_at <= now:
            blockers.append("LOCAL_DOCKER worker heartbeat expired")
        missing = set(required_capabilities) - set(registration.capabilities)
        if missing:
            blockers.append("Missing capabilities: " + ", ".join(sorted(missing)))
        return RunnerReadiness(
            self._provider,
            not blockers,
            registration.capabilities,
            tuple(blockers),
            registration.worker_id,
            registration.heartbeat_at,
            registration.expires_at,
            now,
        )

    def require_ready(self, organization_id: UUID) -> None:
        readiness = self.readiness(organization_id)
        if not readiness.ready:
            raise OperationNotReadyError(
                "runner is not ready: " + "; ".join(readiness.blockers)
            )

    def require_capabilities(
        self, organization_id: UUID, required_capabilities: frozenset[str]
    ) -> None:
        readiness = self.readiness_for(organization_id, required_capabilities)
        if not readiness.ready:
            raise OperationNotReadyError(
                "runner is not ready: " + "; ".join(readiness.blockers)
            )
