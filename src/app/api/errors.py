from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.application.credential_encryption import CredentialEncryptionNotConfigured
from app.application.errors import (
    ConflictError,
    EntityNotFoundError,
    OperationNotReadyError,
    RepositoryProviderUnavailableError,
    UnsupportedOperationError,
)
from app.domain.common.errors import DomainValidationError, IllegalStateTransition


def _response(
    status_code: int, code: str, message: str, details: list[dict] | None = None
) -> JSONResponse:
    content: dict[str, object] = {"error": {"code": code, "message": message}}
    if details is not None:
        content["error"]["details"] = details  # type: ignore[index]
    return JSONResponse(status_code=status_code, content=content)


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(RequestValidationError)
    async def request_validation_handler(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        details = [
            {
                "location": list(error["loc"]),
                "message": error["msg"],
                "type": error["type"],
            }
            for error in exc.errors()
        ]
        return _response(422, "VALIDATION_ERROR", "Request validation failed", details)

    @app.exception_handler(EntityNotFoundError)
    async def not_found_handler(
        _request: Request, exc: EntityNotFoundError
    ) -> JSONResponse:
        return _response(404, "NOT_FOUND", str(exc))

    @app.exception_handler(OperationNotReadyError)
    async def not_ready_handler(
        _request: Request, exc: OperationNotReadyError
    ) -> JSONResponse:
        return _response(409, "OPERATION_NOT_READY", str(exc))

    @app.exception_handler(ConflictError)
    async def conflict_handler(_request: Request, exc: ConflictError) -> JSONResponse:
        return _response(409, "CONFLICT", str(exc))

    @app.exception_handler(UnsupportedOperationError)
    async def unsupported_handler(
        _request: Request, exc: UnsupportedOperationError
    ) -> JSONResponse:
        return _response(422, "UNSUPPORTED_OPERATION", str(exc))

    @app.exception_handler(RepositoryProviderUnavailableError)
    async def provider_unavailable_handler(
        _request: Request, exc: RepositoryProviderUnavailableError
    ) -> JSONResponse:
        return _response(503, "GIT_PROVIDER_UNAVAILABLE", str(exc))

    @app.exception_handler(CredentialEncryptionNotConfigured)
    async def credential_encryption_handler(
        _request: Request, exc: CredentialEncryptionNotConfigured
    ) -> JSONResponse:
        return _response(503, "CREDENTIAL_ENCRYPTION_NOT_CONFIGURED", str(exc))

    @app.exception_handler(IllegalStateTransition)
    async def transition_handler(
        _request: Request, exc: IllegalStateTransition
    ) -> JSONResponse:
        return _response(409, "ILLEGAL_STATE_TRANSITION", str(exc))

    @app.exception_handler(DomainValidationError)
    async def domain_validation_handler(
        _request: Request, exc: DomainValidationError
    ) -> JSONResponse:
        return _response(422, "DOMAIN_VALIDATION_ERROR", str(exc))
