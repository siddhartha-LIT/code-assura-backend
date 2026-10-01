import hmac
from typing import Annotated

from cryptography.fernet import Fernet, InvalidToken
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from repository_integration_service.config import settings

_bearer = HTTPBearer(auto_error=False)


class EncryptionNotConfigured(RuntimeError):
    pass


class CredentialCipher:
    def __init__(self, key: str | None) -> None:
        self._key = key
        self._fernet: Fernet | None = None

    def _cipher(self) -> Fernet:
        if self._fernet is not None:
            return self._fernet
        if not self._key:
            raise EncryptionNotConfigured(
                "CREDENTIAL_ENCRYPTION_KEY must be configured"
            )
        try:
            self._fernet = Fernet(self._key.encode("ascii"))
        except (ValueError, UnicodeEncodeError) as exc:
            raise EncryptionNotConfigured(
                "CREDENTIAL_ENCRYPTION_KEY must be a valid Fernet key"
            ) from exc
        return self._fernet

    def encrypt(self, value: str) -> str:
        return self._cipher().encrypt(value.encode("utf-8")).decode("ascii")

    def decrypt(self, value: str) -> str:
        try:
            return self._cipher().decrypt(value.encode("ascii")).decode("utf-8")
        except (InvalidToken, UnicodeEncodeError) as exc:
            raise EncryptionNotConfigured(
                "Configured encryption key cannot decrypt stored credentials"
            ) from exc


def require_service_key(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> None:
    configured_key = settings.service_api_key
    if not configured_key:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="SERVICE_API_KEY is not configured",
        )
    if credentials is None or not hmac.compare_digest(
        credentials.credentials, configured_key
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing service bearer token",
            headers={"WWW-Authenticate": "Bearer"},
        )
