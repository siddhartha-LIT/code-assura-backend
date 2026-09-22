from fastapi import FastAPI

from app.api.errors import register_exception_handlers
from app.api.router import api_router
from app.application.container import ApplicationContainer, build_development_container


def create_app(container: ApplicationContainer | None = None) -> FastAPI:
    application = FastAPI(title="SDLC Backend", version="0.1.0")
    application.state.container = container or build_development_container()
    register_exception_handlers(application)
    application.include_router(api_router)
    return application


app = create_app()
