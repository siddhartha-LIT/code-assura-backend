from cryptography.fernet import Fernet, InvalidToken


class CredentialEncryptionNotConfigured(RuntimeError):
    """Raised when credential encryption has no persistent deployment key."""


class CredentialCipher:
    def __init__(self, key: str | None) -> None:
        self._key = key
        self._fernet: Fernet | None = None

    def _get_fernet(self) -> Fernet:
        if self._fernet is not None:
            return self._fernet
        key = self._key
        if not key:
            raise CredentialEncryptionNotConfigured(
                "CREDENTIAL_ENCRYPTION_KEY must be configured before storing "
                "Git credentials"
            )
        try:
            self._fernet = Fernet(key.encode("ascii"))
        except (ValueError, UnicodeEncodeError) as exc:
            raise CredentialEncryptionNotConfigured(
                "CREDENTIAL_ENCRYPTION_KEY must be a valid Fernet key"
            ) from exc
        return self._fernet

    def encrypt(self, value: str) -> str:
        return self._get_fernet().encrypt(value.encode("utf-8")).decode("ascii")

    def decrypt(self, value: str) -> str:
        try:
            return self._get_fernet().decrypt(value.encode("ascii")).decode("utf-8")
        except (InvalidToken, UnicodeEncodeError) as exc:
            raise CredentialEncryptionNotConfigured(
                "Credential encryption key cannot decrypt stored credentials"
            ) from exc
