import os
from fastapi import FastAPI, Request

from app.api.errors import register_exception_handlers
from app.api.router import api_router
from app.application.container import (
    ApplicationContainer, 
    build_development_container,
    build_production_container
)
from app.config import settings


def create_app(container: ApplicationContainer | None = None) -> FastAPI:
    application = FastAPI(title="SDLC Backend", version="0.1.0")
    
    if container is None:
        if settings.use_database:
            container = build_production_container()
        else:
            container = build_development_container()
            
    application.state.container = container
    register_exception_handlers(application)
    application.include_router(api_router)
    
    @application.middleware("http")
    async def remove_session(request: Request, call_next):
        response = await call_next(request)
        if settings.use_database:
            from app.adapters.database.database import SessionLocal
            SessionLocal.remove()
        return response
        
    return application


app = create_app()

