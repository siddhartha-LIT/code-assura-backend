from threading import RLock
from uuid import UUID

from app.domain.releases import Release


class InMemoryReleaseStore:
    def __init__(self) -> None:
        self._items: dict[UUID, Release] = {}
        self._lock = RLock()

    def add(self, release: Release) -> Release:
        with self._lock:
            existing = self.get_by_idempotency(
                release.organization_id, release.idempotency_key_hash
            )
            if existing:
                return existing
            duplicate = self.get_by_run_target(
                release.organization_id, release.run_id, release.deployment_target_id
            )
            if duplicate:
                return duplicate
            self._items[release.id] = release
            return release

    def get(self, release_id: UUID, organization_id: UUID) -> Release | None:
        with self._lock:
            release = self._items.get(release_id)
            return (
                release
                if release and release.organization_id == organization_id
                else None
            )

    def get_by_idempotency(
        self, organization_id: UUID, key_hash: str
    ) -> Release | None:
        return next(
            (
                item
                for item in self._items.values()
                if item.organization_id == organization_id
                and item.idempotency_key_hash == key_hash
            ),
            None,
        )

    def get_by_run_target(
        self, organization_id: UUID, run_id: UUID, target_id: UUID
    ) -> Release | None:
        return next(
            (
                item
                for item in self._items.values()
                if item.organization_id == organization_id
                and item.run_id == run_id
                and item.deployment_target_id == target_id
            ),
            None,
        )

    def list(
        self, organization_id: UUID, pipeline_id: UUID, offset: int, limit: int
    ) -> tuple[tuple[Release, ...], int]:
        items = sorted(
            (
                item
                for item in self._items.values()
                if item.organization_id == organization_id
                and item.pipeline_id == pipeline_id
            ),
            key=lambda item: item.created_at,
            reverse=True,
        )
        return tuple(items[offset : offset + limit]), len(items)

    def list_by_run(self, organization_id: UUID, run_id: UUID) -> tuple[Release, ...]:
        return tuple(
            sorted(
                (
                    item
                    for item in self._items.values()
                    if item.organization_id == organization_id and item.run_id == run_id
                ),
                key=lambda item: item.created_at,
                reverse=True,
            )
        )
