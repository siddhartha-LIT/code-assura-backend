"""Typed, fail-closed OIDC configuration."""

from dataclasses import dataclass
from urllib.parse import urlparse

from app.auth.errors import AuthConfigurationError


@dataclass(frozen=True, slots=True)
class OidcProviderConfig:
    enabled: bool = False
    provider_name: str = "oidc"
    issuer_url: str | None = None
    client_id: str | None = None
    client_secret: str | None = None
    redirect_uri: str | None = None
    audience: str | None = None
    scopes: tuple[str, ...] = ("openid", "profile", "email")
    allow_insecure_localhost: bool = False

    def validate(self) -> None:
        """Reject partial or unsafe configuration when auth is enabled."""
        if not self.enabled:
            return
        if not self.provider_name.strip():
            raise AuthConfigurationError("OIDC provider name is required")
        required = {
            "issuer_url": self.issuer_url,
            "client_id": self.client_id,
            "client_secret": self.client_secret,
            "redirect_uri": self.redirect_uri,
        }
        missing = sorted(name for name, value in required.items() if not value)
        if missing:
            fields = ", ".join(missing)
            raise AuthConfigurationError(
                f"OIDC is enabled but required configuration is missing: {fields}"
            )
        if "openid" not in self.scopes:
            raise AuthConfigurationError("OIDC scopes must include openid")
        for field_name in ("issuer_url", "redirect_uri"):
            value = getattr(self, field_name)
            parsed = urlparse(value or "")
            local_http = (
                self.allow_insecure_localhost
                and parsed.scheme == "http"
                and parsed.hostname in {"localhost", "127.0.0.1"}
            )
            if parsed.scheme != "https" and not local_http:
                raise AuthConfigurationError(f"{field_name} must use HTTPS")
            if (
                not parsed.hostname
                or parsed.username is not None
                or parsed.password is not None
                or parsed.fragment
            ):
                raise AuthConfigurationError(f"{field_name} is invalid")
        issuer = urlparse(self.issuer_url or "")
        if issuer.query:
            raise AuthConfigurationError("issuer_url must not contain a query")
