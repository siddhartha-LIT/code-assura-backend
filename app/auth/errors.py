"""Authentication and authorization error taxonomy."""


class AuthError(Exception):
    """Base error for authentication boundary failures."""


class AuthConfigurationError(AuthError):
    """Raised when enabled authentication is not safely configured."""


class AuthenticationRequired(AuthError):
    """Raised when an authenticated principal is required."""


class InvalidIdentityToken(AuthError):
    """Raised when provider token validation fails."""


class AuthorizationStateInvalid(InvalidIdentityToken):
    """Raised when an OIDC state has expired, been consumed, or is unknown."""


class SessionExpired(AuthError):
    """Raised when a browser session is absent, expired, or revoked."""


class AccessDenied(AuthError):
    """Raised when the principal lacks tenant or action permission."""
