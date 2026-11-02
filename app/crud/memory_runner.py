from threading import RLock
from uuid import UUID

from app.domain.runner_readiness import RunnerProvider, RunnerRegistration


class InMemoryRunnerRegistrationStore:
    def __init__(self) -> None:
        self._items: dict[tuple[UUID, RunnerProvider], RunnerRegistration] = {}
        self._lock = RLock()

    def save(self, registration: RunnerRegistration) -> RunnerRegistration:
        with self._lock:
            self._items[(registration.organization_id, registration.provider)] = (
                registration
            )
            return registration

    def get(
        self, organization_id: UUID, provider: RunnerProvider
    ) -> RunnerRegistration | None:
        with self._lock:
            return self._items.get((organization_id, provider))
