import asyncio
import hashlib
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import text
from sqlalchemy.engine import Engine


class LocalDeploymentTargetLock:
    """Process-local target lock used only by the in-memory development mode."""

    def __init__(self) -> None:
        self._locks: dict[str, asyncio.Lock] = {}
        self._guard = asyncio.Lock()

    @asynccontextmanager
    async def acquire(self, target: str) -> AsyncIterator[None]:
        async with self._guard:
            lock = self._locks.setdefault(target, asyncio.Lock())
        async with lock:
            yield


class PostgresDeploymentTargetLock:
    """Hold a PostgreSQL advisory lock on a dedicated connection."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    @staticmethod
    def _key(target: str) -> int:
        raw = hashlib.sha256(target.encode("utf-8")).digest()[:8]
        return int.from_bytes(raw, byteorder="big", signed=True)

    @asynccontextmanager
    async def acquire(self, target: str) -> AsyncIterator[None]:
        key = self._key(target)
        connection = await asyncio.to_thread(self._engine.connect)
        try:
            await asyncio.to_thread(
                connection.execute, text("SELECT pg_advisory_lock(:key)"), {"key": key}
            )
            yield
        finally:
            try:
                await asyncio.to_thread(
                    connection.execute,
                    text("SELECT pg_advisory_unlock(:key)"),
                    {"key": key},
                )
            finally:
                await asyncio.to_thread(connection.close)
