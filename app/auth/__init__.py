"""Provider-neutral authentication contracts.

This package is intentionally not connected to the application middleware yet.
"""

from app.auth.models import ActorType, AuthenticatedPrincipal
from app.auth.permissions import Permission, Role, has_permission

__all__ = [
    "ActorType",
    "AuthenticatedPrincipal",
    "Permission",
    "Role",
    "has_permission",
]
