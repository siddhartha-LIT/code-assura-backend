"""Application exceptions and the FastAPI handlers that map them to the
shared error envelope."""

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from app.core.security import CredentialEncryptionNotConfigured
from app.domain.common.errors import (
    DomainValidationError,
    IllegalStateTransition,
)

# --- Application errors --------------------------------------------------

logger = logging.getLogger(__name__)


class ApplicationError(Exception):
    """Base exception for application-layer failures."""


class EntityNotFoundError(ApplicationError):
    def __init__(self, entity: str, identifier: object) -> None:
        super().__init__(f"{entity} not found: {identifier}")
        self.entity = entity
        self.identifier = identifier


class ConflictError(ApplicationError):
    """Raised when a request conflicts with existing application state."""


class UnsupportedOperationError(ApplicationError):
    """Raised when a known capability is intentionally unavailable."""


class OperationNotReadyError(ConflictError):
    """Raised when prerequisites for an operation have not been produced."""


class UpstreamUnavailableError(ApplicationError):
    """Raised when a dependency outside this application cannot answer."""


class GitProviderUnavailableError(UpstreamUnavailableError):
    """Raised when GitHub or Bitbucket cannot be reached or is unavailable."""


# --- HTTP exception handlers ---------------------------------------------


def _response(
    status_code: int, code: str, message: str, details: list[dict] | None = None
) -> JSONResponse:
    content: dict[str, object] = {"error": {"code": code, "message": message}}
    if details is not None:
        content["error"]["details"] = details  # type: ignore[index]
    return JSONResponse(status_code=status_code, content=content)


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(HTTPException)
    async def http_error_handler(
        _request: Request, exc: HTTPException
    ) -> JSONResponse:
        code = "NOT_FOUND" if exc.status_code == 404 else "HTTP_ERROR"
        return _response(exc.status_code, code, str(exc.detail))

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

    @app.exception_handler(GitProviderUnavailableError)
    async def git_provider_handler(
        _request: Request, exc: GitProviderUnavailableError
    ) -> JSONResponse:
        return _response(503, "GIT_PROVIDER_UNAVAILABLE", str(exc))

    @app.exception_handler(CredentialEncryptionNotConfigured)
    async def encryption_handler(
        _request: Request, exc: CredentialEncryptionNotConfigured
    ) -> JSONResponse:
        return _response(503, "CREDENTIAL_ENCRYPTION_NOT_CONFIGURED", str(exc))

    @app.exception_handler(Exception)
    async def unexpected_error_handler(
        _request: Request, exc: Exception
    ) -> JSONResponse:
        logger.exception("unhandled API error", exc_info=exc)
        return _response(500, "INTERNAL_ERROR", "Internal server error")
