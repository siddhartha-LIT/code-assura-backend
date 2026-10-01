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


class RepositoryProviderUnavailableError(ApplicationError):
    """Raised when an external Git provider cannot be reached or is unavailable."""


class OperationNotReadyError(ConflictError):
    """Raised when prerequisites for an operation have not been produced."""
