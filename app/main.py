from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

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
        try:
            if uses_database:
                from app.db.schema import require_compatible_schema
                from app.db.session import engine

                require_compatible_schema(engine)
            yield
        finally:
            container.close()

    application = FastAPI(title="DevSecOps Backend", version="0.1.0", lifespan=lifespan)
    application.add_middleware(
        CORSMiddleware,
        allow_origins=[
            item.strip()
            for item in settings.cors_origins.split(",")
            if item.strip()
        ],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    application.state.container = container
    application.state.uses_database = uses_database
    register_exception_handlers(application)
    application.include_router(api_router)

    if uses_database:
        from uuid import uuid4

        from app.db.session import REQUEST_SESSION_SCOPE, SessionLocal

        @application.middleware("http")
        async def remove_session(request: Request, call_next):
            scope_token = REQUEST_SESSION_SCOPE.set(uuid4())
            try:
                return await call_next(request)
            finally:
                SessionLocal.remove()
                REQUEST_SESSION_SCOPE.reset(scope_token)

    return application
