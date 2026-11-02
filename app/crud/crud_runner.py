from uuid import UUID, uuid4

from sqlalchemy import select

from app.domain.runner_readiness import RunnerProvider, RunnerRegistration
from app.models.execution import RunnerRegistrationModel


class SqlRunnerRegistrationStore:
    def __init__(self, session_factory) -> None:
        self._session_factory = session_factory

    def save(self, registration: RunnerRegistration) -> RunnerRegistration:
        with self._session_factory() as session:
            row = session.scalar(
                select(RunnerRegistrationModel).where(
                    RunnerRegistrationModel.organization_id
                    == registration.organization_id,
                    RunnerRegistrationModel.provider == registration.provider.value,
                )
            )
            if row is None:
                row = RunnerRegistrationModel(
                    id=uuid4(),
                    organization_id=registration.organization_id,
                    provider=registration.provider.value,
                )
                session.add(row)
            row.worker_id = registration.worker_id
            row.capabilities = list(registration.capabilities)
            row.blockers = list(registration.blockers)
            row.heartbeat_at = registration.heartbeat_at
            row.expires_at = registration.expires_at
            session.commit()
            return registration

    def get(
        self, organization_id: UUID, provider: RunnerProvider
    ) -> RunnerRegistration | None:
        with self._session_factory() as session:
            row = session.scalar(
                select(RunnerRegistrationModel).where(
                    RunnerRegistrationModel.organization_id == organization_id,
                    RunnerRegistrationModel.provider == provider.value,
                )
            )
            if row is None:
                return None
            return RunnerRegistration(
                row.organization_id,
                row.worker_id,
                RunnerProvider(row.provider),
                tuple(row.capabilities),
                tuple(row.blockers),
                row.heartbeat_at,
                row.expires_at,
            )
