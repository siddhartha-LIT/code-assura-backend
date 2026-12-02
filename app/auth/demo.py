"""DEV-only password authentication backed by existing tenant sessions and RBAC."""

import base64
import binascii
import secrets
import unicodedata
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from cryptography.exceptions import InvalidKey
from cryptography.hazmat.primitives import constant_time
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.errors import AccessDenied
from app.auth.flow import CallbackResult
from app.auth.models import ActorType, AuthenticatedPrincipal
from app.auth.sessions import (
    SessionRecord,
    SessionStore,
    digest_csrf_token,
    digest_session_token,
    issue_csrf_token,
    issue_session_token,
)
from app.core.observability import CORRELATION_ID
from app.models.identity import (
    AuditEventModel,
    DemoPasswordCredentialModel,
    OrganizationMembershipModel,
    OrganizationModel,
    UserModel,
)

_SCRYPT_N = 2**15
_SCRYPT_R = 8
_SCRYPT_P = 1
_KEY_LENGTH = 32


def normalize_demo_username(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value).strip().casefold()
    if not normalized or len(normalized) > 320:
        raise ValueError("Username must contain between 1 and 320 characters")
    return normalized


def hash_demo_password(password: str) -> str:
    if len(password) < 14 or len(password) > 1024:
        raise ValueError("Password must contain between 14 and 1024 characters")
    salt = secrets.token_bytes(16)
    key = Scrypt(
        salt=salt,
        length=_KEY_LENGTH,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
    ).derive(password.encode("utf-8"))
    return "scrypt$v=1$n=32768$r=8$p=1${}${}".format(
        base64.urlsafe_b64encode(salt).decode("ascii"),
        base64.urlsafe_b64encode(key).decode("ascii"),
    )


def verify_demo_password(password: str, encoded: str) -> bool:
    try:
        algorithm, version, n_value, r_value, p_value, salt_value, key_value = (
            encoded.split("$")
        )
        if algorithm != "scrypt" or version != "v=1":
            return False
        n = int(n_value.removeprefix("n="))
        r = int(r_value.removeprefix("r="))
        p = int(p_value.removeprefix("p="))
        if (n, r, p) != (_SCRYPT_N, _SCRYPT_R, _SCRYPT_P):
            return False
        salt = base64.urlsafe_b64decode(salt_value.encode("ascii"))
        expected = base64.urlsafe_b64decode(key_value.encode("ascii"))
        actual = Scrypt(salt=salt, length=len(expected), n=n, r=r, p=p).derive(
            password.encode("utf-8")
        )
        return constant_time.bytes_eq(actual, expected)
    except (ValueError, TypeError, binascii.Error, InvalidKey):
        return False


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


class DemoAuthenticationService:
    """Authenticate an expiring credential and issue the normal browser session."""

    def __init__(
        self,
        session_factory,
        session_store: SessionStore,
        *,
        session_ttl: timedelta = timedelta(hours=8),
        now=lambda: datetime.now(UTC),
    ) -> None:
        self._session_factory = session_factory
        self._session_store = session_store
        self._session_ttl = session_ttl
        self._now = now
        self._dummy_hash = hash_demo_password(secrets.token_urlsafe(24))

    @staticmethod
    def _audit(
        database: Session,
        credential: DemoPasswordCredentialModel,
        membership: OrganizationMembershipModel,
        *,
        decision: str,
        reason: str,
    ) -> None:
        database.add(
            AuditEventModel(
                organization_id=credential.organization_id,
                actor_type="user",
                actor_membership_id=membership.id,
                actor_user_id=credential.user_id,
                action="auth.demo.login",
                resource_type="demo_password_credential",
                resource_id=str(credential.id),
                decision=decision,
                sanitized_metadata={"reason_code": reason},
                correlation_id=CORRELATION_ID.get() or None,
            )
        )

    async def authenticate(self, identifier: str, password: str) -> CallbackResult:
        try:
            normalized = normalize_demo_username(identifier)
        except ValueError:
            normalized = ""
        now = self._now()
        principal: AuthenticatedPrincipal | None = None
        credential_id: UUID | None = None
        credential_expiry: datetime | None = None
        with self._session_factory() as database:
            result = database.execute(
                select(
                    DemoPasswordCredentialModel,
                    OrganizationMembershipModel,
                    UserModel,
                    OrganizationModel,
                )
                .join(
                    OrganizationMembershipModel,
                    OrganizationMembershipModel.id
                    == DemoPasswordCredentialModel.membership_id,
                )
                .join(UserModel, UserModel.id == DemoPasswordCredentialModel.user_id)
                .join(
                    OrganizationModel,
                    OrganizationModel.id
                    == DemoPasswordCredentialModel.organization_id,
                )
                .where(
                    DemoPasswordCredentialModel.normalized_username == normalized,
                    DemoPasswordCredentialModel.disabled_at.is_(None),
                    OrganizationMembershipModel.status == "active",
                    UserModel.status == "active",
                    OrganizationModel.status == "active",
                )
            ).one_or_none()
            encoded = result[0].password_hash if result else self._dummy_hash
            valid_password = verify_demo_password(password, encoded)
            if result is not None:
                credential, membership, user, organization = result
                expiry = _aware(credential.expires_at)
                if valid_password and expiry > now:
                    credential_id = credential.id
                    credential_expiry = expiry
                    principal = AuthenticatedPrincipal(
                        subject=user.oidc_subject,
                        issuer=user.oidc_issuer,
                        actor_type=ActorType.USER,
                        user_id=user.id,
                        organization_id=organization.id,
                        organization_name=organization.display_name,
                        email=user.normalized_email,
                        display_name=user.display_name,
                        roles=frozenset({membership.role}),
                    )
                    user.last_login_at = now
                    self._audit(
                        database,
                        credential,
                        membership,
                        decision="allowed",
                        reason="DEMO_LOGIN_SUCCEEDED",
                    )
                else:
                    self._audit(
                        database,
                        credential,
                        membership,
                        decision="denied",
                        reason="DEMO_CREDENTIAL_REJECTED",
                    )
                database.commit()
        if principal is None or credential_id is None or credential_expiry is None:
            raise AccessDenied("Invalid username or password")

        session_token = issue_session_token()
        csrf_token = issue_csrf_token()
        record = SessionRecord(
            id=uuid4(),
            token_digest=digest_session_token(session_token),
            principal=principal,
            csrf_digest=digest_csrf_token(csrf_token),
            created_at=now,
            expires_at=min(credential_expiry, now + self._session_ttl),
            authentication_method="demo",
            demo_credential_id=credential_id,
        )
        await self._session_store.create(record)
        return CallbackResult(
            session_token=session_token, csrf_token=csrf_token, session=record
        )
