from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request

from app.api.router import api_router
from app.core.config import settings
from app.core.container import (
    ApplicationContainer,
    build_development_container,
    build_production_container,
)
from app.core.exceptions import register_exception_handlers


def create_app(container: ApplicationContainer | None = None) -> FastAPI:
    uses_database = container is None and settings.use_database
    if container is None:
        if settings.use_database:
            container = build_production_container()
        else:
            container = build_development_container()

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        yield
        container.close()

    application = FastAPI(title="DevSecOps Backend", version="0.1.0", lifespan=lifespan)
    application.state.container = container
    register_exception_handlers(application)
    application.include_router(api_router)

    if uses_database:
        from app.db.session import SessionLocal

        @application.middleware("http")
        async def remove_session(request: Request, call_next):
            try:
                return await call_next(request)
            finally:
                SessionLocal.remove()

    return application
