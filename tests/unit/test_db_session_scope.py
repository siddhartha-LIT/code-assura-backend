import asyncio
from uuid import uuid4

import anyio

from app.db.session import REQUEST_SESSION_SCOPE, SessionLocal


def test_request_scope_cleanup_releases_worker_thread_session() -> None:
    async def exercise_request_scope() -> None:
        scope_token = REQUEST_SESSION_SCOPE.set(uuid4())
        try:
            worker_session = await anyio.to_thread.run_sync(SessionLocal)
            SessionLocal.remove()

            next_worker_session = await anyio.to_thread.run_sync(SessionLocal)

            assert next_worker_session is not worker_session
        finally:
            SessionLocal.remove()
            REQUEST_SESSION_SCOPE.reset(scope_token)

    asyncio.run(exercise_request_scope())