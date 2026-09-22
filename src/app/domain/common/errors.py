class DomainError(Exception):
    """Base exception for domain rule violations."""


class DomainValidationError(DomainError, ValueError):
    """Raised when a domain object violates an invariant."""


class IllegalStateTransition(DomainError, ValueError):
    """Raised when an execution status transition is not permitted."""

