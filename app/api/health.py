from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

router = APIRouter(tags=["health"])


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "devsecops-backend"}


@router.get("/ready", response_model=None)
def readiness(request: Request) -> dict[str, str] | JSONResponse:
    if not request.app.state.uses_database:
        return {
            "status": "ready",
            "service": "devsecops-backend",
            "database_schema": "not-required",
        }
    try:
        from app.db.schema import schema_compatibility
        from app.db.session import engine

        compatibility = schema_compatibility(engine)
    except Exception:
        return JSONResponse(
            status_code=503,
            content={
                "status": "not-ready",
                "service": "devsecops-backend",
                "database_schema": "unavailable",
            },
        )
    if not compatibility.compatible:
        return JSONResponse(
            status_code=503,
            content={
                "status": "not-ready",
                "service": "devsecops-backend",
                "database_schema": "incompatible",
                "current_revisions": list(compatibility.current),
                "expected_revisions": list(compatibility.expected),
            },
        )
    return {
        "status": "ready",
        "service": "devsecops-backend",
        "database_schema": "compatible",
    }
