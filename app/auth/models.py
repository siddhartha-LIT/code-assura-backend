"""Identity types passed across the application authorization boundary."""

from dataclasses import dataclass, field
from enum import StrEnum
from uuid import UUID

from app.auth.errors import InvalidIdentityToken


class ActorType(StrEnum):
    USER = "user"
    SERVICE = "service"


@dataclass(frozen=True, slots=True)
class AuthenticatedPrincipal:
    subject: str
    issuer: str
    actor_type: ActorType
    user_id: UUID | None = None
    organization_id: UUID | None = None
    organization_name: str | None = None
    email: str | None = None
    display_name: str | None = None
    roles: frozenset[str] = field(default_factory=frozenset)
    permissions: frozenset[str] = field(default_factory=frozenset)

    def __post_init__(self) -> None:
        if not self.subject.strip() or not self.issuer.strip():
            raise InvalidIdentityToken("Identity issuer and subject are required")
        if self.actor_type is ActorType.USER and self.user_id is None:
            raise InvalidIdentityToken("User principals require an internal user_id")
