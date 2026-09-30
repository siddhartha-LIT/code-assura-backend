import os
from fastapi import FastAPI, Request

from app.api.errors import register_exception_handlers
from app.api.router import api_router
from app.application.container import (
    ApplicationContainer, 
    build_development_container,
    build_production_container
)


def create_app(container: ApplicationContainer | None = None) -> FastAPI:
    application = FastAPI(title="SDLC Backend", version="0.1.0")
    
    if container is None:
        if os.getenv("USE_DATABASE", "false").lower() == "true":
            container = build_production_container()
        else:
            container = build_development_container()
            
    application.state.container = container
    register_exception_handlers(application)
    application.include_router(api_router)
    
    @application.middleware("http")
    async def remove_session(request: Request, call_next):
        response = await call_next(request)
        if os.getenv("USE_DATABASE", "false").lower() == "true":
            from app.adapters.database.database import SessionLocal
            SessionLocal.remove()
        return response
        
    return application


app = create_app()

