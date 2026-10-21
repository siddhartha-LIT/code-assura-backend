"""Provider-independent OIDC authorization-code flow and JWT validation."""

import asyncio
import base64
import hashlib
import json
import re
import secrets
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Protocol
from urllib.parse import urlencode, urlparse

import httpx
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.hashes import SHA256

from app.auth.config import OidcProviderConfig
from app.auth.errors import AuthConfigurationError, InvalidIdentityToken


@dataclass(frozen=True, slots=True)
class PkcePair:
    verifier: str
    challenge: str
    method: str = "S256"


def create_pkce_pair() -> PkcePair:
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return PkcePair(verifier=verifier, challenge=challenge)


@dataclass(frozen=True, slots=True)
class OidcTokenSet:
    access_token: str
    id_token: str
    expires_at: datetime
    refresh_token: str | None = None


@dataclass(frozen=True, slots=True)
class OidcClaims:
    issuer: str
    subject: str
    audience: tuple[str, ...]
    expires_at: datetime
    nonce: str | None = None
    email: str | None = None
    display_name: str | None = None
    raw: Mapping[str, object] | None = None


class OidcClient(Protocol):
    """External-provider adapter boundary.

    Implementations must use discovery metadata, validate the JWT signature with
    the provider JWKS (including safe key rotation), and reject unsupported
    algorithms before returning claims. The auth flow performs independent
    issuer, audience, nonce, and expiry checks as defence in depth.
    """

    def authorization_url(
        self, *, state: str, nonce: str, code_challenge: str
    ) -> str: ...

    async def exchange_code(self, *, code: str, code_verifier: str) -> OidcTokenSet: ...

    async def validate_id_token(
        self, *, token: str, expected_nonce: str
    ) -> OidcClaims: ...


@dataclass(frozen=True, slots=True)
class OidcDiscovery:
    issuer: str
    authorization_endpoint: str
    token_endpoint: str
    jwks_uri: str
    token_endpoint_auth_methods: tuple[str, ...]


@dataclass(slots=True)
class HttpOidcClient:
    """OIDC discovery/token client with strict RS256 JWKS verification.

    The implementation deliberately supports the standards shared by Entra ID,
    Okta and Keycloak instead of embedding provider-specific endpoints.
    """

    config: OidcProviderConfig
    client: httpx.AsyncClient
    now: Callable[[], datetime] = lambda: datetime.now(UTC)
    clock_skew: timedelta = timedelta(seconds=60)
    _discovery: OidcDiscovery | None = field(default=None, init=False)
    _jwks: dict[str, object] | None = field(default=None, init=False)
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock, init=False)

    async def discover(self) -> OidcDiscovery:
        if self._discovery is not None:
            return self._discovery
        async with self._lock:
            if self._discovery is not None:
                return self._discovery
            issuer = (self.config.issuer_url or "").rstrip("/")
            metadata = await self._get_json(
                f"{issuer}/.well-known/openid-configuration",
                "OIDC discovery",
            )
            discovered_issuer = _required_text(metadata, "issuer").rstrip("/")
            if discovered_issuer != issuer:
                raise AuthConfigurationError("OIDC discovery issuer does not match")
            authorization_endpoint = _required_text(
                metadata, "authorization_endpoint"
            )
            token_endpoint = _required_text(metadata, "token_endpoint")
            jwks_uri = _required_text(metadata, "jwks_uri")
            for endpoint in (authorization_endpoint, token_endpoint, jwks_uri):
                _require_secure_endpoint(
                    endpoint,
                    allow_insecure_localhost=self.config.allow_insecure_localhost,
                )
            response_types = metadata.get("response_types_supported", [])
            if not isinstance(response_types, list) or "code" not in response_types:
                raise AuthConfigurationError(
                    "OIDC provider does not advertise authorization-code support"
                )
            algorithms = metadata.get("id_token_signing_alg_values_supported", [])
            if not isinstance(algorithms, list) or "RS256" not in algorithms:
                raise AuthConfigurationError(
                    "OIDC provider does not advertise the required RS256 algorithm"
                )
            methods = metadata.get(
                "token_endpoint_auth_methods_supported", ["client_secret_basic"]
            )
            if not isinstance(methods, list):
                raise AuthConfigurationError(
                    "OIDC token endpoint authentication metadata is invalid"
                )
            supported = tuple(
                method
                for method in ("client_secret_basic", "client_secret_post")
                if method in methods
            )
            if not supported:
                raise AuthConfigurationError(
                    "OIDC provider has no supported confidential-client method"
                )
            self._discovery = OidcDiscovery(
                issuer=discovered_issuer,
                authorization_endpoint=authorization_endpoint,
                token_endpoint=token_endpoint,
                jwks_uri=jwks_uri,
                token_endpoint_auth_methods=supported,
            )
            return self._discovery

    def authorization_url(
        self, *, state: str, nonce: str, code_challenge: str
    ) -> str:
        if self._discovery is None:
            raise AuthConfigurationError("OIDC provider has not been discovered")
        query = urlencode(
            {
                "response_type": "code",
                "client_id": self.config.client_id or "",
                "redirect_uri": self.config.redirect_uri or "",
                "scope": " ".join(self.config.scopes),
                "state": state,
                "nonce": nonce,
                "code_challenge": code_challenge,
                "code_challenge_method": "S256",
            }
        )
        return f"{self._discovery.authorization_endpoint}?{query}"

    async def exchange_code(self, *, code: str, code_verifier: str) -> OidcTokenSet:
        discovery = await self.discover()
        form = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": self.config.redirect_uri or "",
            "code_verifier": code_verifier,
        }
        auth: httpx.Auth | None = None
        if discovery.token_endpoint_auth_methods[0] == "client_secret_basic":
            auth = httpx.BasicAuth(
                self.config.client_id or "", self.config.client_secret or ""
            )
        else:
            form.update(
                {
                    "client_id": self.config.client_id or "",
                    "client_secret": self.config.client_secret or "",
                }
            )
        try:
            response = await self.client.post(
                discovery.token_endpoint,
                data=form,
                auth=auth,
                headers={"Accept": "application/json"},
            )
        except httpx.RequestError as exc:
            raise InvalidIdentityToken("OIDC token endpoint is unavailable") from exc
        if response.status_code != 200:
            error_code = _oauth_error_code(response)
            suffix = f" ({error_code})" if error_code else ""
            raise InvalidIdentityToken(
                f"OIDC authorization code was rejected{suffix}"
            )
        payload = _response_json(response, "OIDC token response")
        id_token = _required_text(payload, "id_token")
        access_token = _required_text(payload, "access_token")
        expires_in = payload.get("expires_in", 300)
        if not isinstance(expires_in, (int, float)) or not 0 < expires_in <= 86_400:
            raise InvalidIdentityToken("OIDC token expiry is invalid")
        refresh_token = payload.get("refresh_token")
        return OidcTokenSet(
            access_token=access_token,
            id_token=id_token,
            refresh_token=refresh_token if isinstance(refresh_token, str) else None,
            expires_at=self.now() + timedelta(seconds=float(expires_in)),
        )

    async def validate_id_token(
        self, *, token: str, expected_nonce: str
    ) -> OidcClaims:
        header, payload, signed, signature = _decode_jwt(token)
        if header.get("alg") != "RS256":
            raise InvalidIdentityToken("Identity token algorithm is not allowed")
        kid = header.get("kid")
        if not isinstance(kid, str) or not kid:
            raise InvalidIdentityToken("Identity token key id is missing")
        key = await self._jwk(kid, refresh=False)
        try:
            _verify_rs256(key, signed, signature)
        except InvalidSignature:
            key = await self._jwk(kid, refresh=True)
            try:
                _verify_rs256(key, signed, signature)
            except InvalidSignature as exc:
                raise InvalidIdentityToken(
                    "Identity token signature is invalid"
                ) from exc

        issuer = _required_claim(payload, "iss")
        subject = _required_claim(payload, "sub")
        audience_value = payload.get("aud")
        if isinstance(audience_value, str):
            audience = (audience_value,)
        elif isinstance(audience_value, list) and all(
            isinstance(item, str) and item for item in audience_value
        ):
            audience = tuple(audience_value)
        else:
            raise InvalidIdentityToken("Identity token audience is invalid")
        expected_audience = self.config.audience or self.config.client_id or ""
        if expected_audience not in audience:
            raise InvalidIdentityToken("Identity token audience is invalid")
        if len(audience) > 1 and payload.get("azp") != self.config.client_id:
            raise InvalidIdentityToken("Identity token authorized party is invalid")
        if issuer.rstrip("/") != (self.config.issuer_url or "").rstrip("/"):
            raise InvalidIdentityToken("Identity token issuer is invalid")
        expires_at = _numeric_date(payload, "exp")
        if expires_at <= self.now() - self.clock_skew:
            raise InvalidIdentityToken("Identity token has expired")
        if (
            "nbf" in payload
            and _numeric_date(payload, "nbf") > self.now() + self.clock_skew
        ):
            raise InvalidIdentityToken("Identity token is not active")
        nonce = payload.get("nonce")
        if not isinstance(nonce, str) or not secrets.compare_digest(
            nonce, expected_nonce
        ):
            raise InvalidIdentityToken("Identity token nonce is invalid")
        return OidcClaims(
            issuer=issuer,
            subject=subject,
            audience=audience,
            expires_at=expires_at,
            nonce=nonce,
            email=_optional_claim(payload, "email"),
            display_name=_optional_claim(payload, "name"),
            raw=payload,
        )

    async def _jwk(self, kid: str, *, refresh: bool) -> Mapping[str, object]:
        if refresh:
            self._jwks = None
        if self._jwks is None:
            discovery = await self.discover()
            self._jwks = await self._get_json(discovery.jwks_uri, "OIDC JWKS")
        keys = self._jwks.get("keys")
        if not isinstance(keys, list):
            raise InvalidIdentityToken("OIDC JWKS is invalid")
        matches = [
            item
            for item in keys
            if isinstance(item, dict) and item.get("kid") == kid
        ]
        if len(matches) != 1:
            if not refresh:
                return await self._jwk(kid, refresh=True)
            raise InvalidIdentityToken("Identity token signing key is unavailable")
        return matches[0]

    async def _get_json(self, url: str, purpose: str) -> dict[str, object]:
        try:
            response = await self.client.get(
                url,
                headers={"Accept": "application/json"},
                follow_redirects=False,
            )
        except httpx.RequestError as exc:
            raise AuthConfigurationError(f"{purpose} is unavailable") from exc
        if response.status_code != 200:
            raise AuthConfigurationError(f"{purpose} returned an invalid response")
        return _response_json(response, purpose)


def _response_json(response: httpx.Response, purpose: str) -> dict[str, object]:
    if len(response.content) > 1_048_576:
        raise AuthConfigurationError(f"{purpose} exceeds the 1 MB limit")
    try:
        payload = response.json()
    except (ValueError, json.JSONDecodeError) as exc:
        raise AuthConfigurationError(f"{purpose} is not valid JSON") from exc
    if not isinstance(payload, dict):
        raise AuthConfigurationError(f"{purpose} must be a JSON object")
    return payload


def _oauth_error_code(response: httpx.Response) -> str | None:
    """Return only a bounded OAuth error identifier, never response details."""
    if len(response.content) > 1_048_576:
        return None
    try:
        payload = response.json()
    except (ValueError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    error = payload.get("error")
    if not isinstance(error, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", error):
        return None
    return error


def _require_secure_endpoint(url: str, *, allow_insecure_localhost: bool) -> None:
    parsed = urlparse(url)
    local = (
        allow_insecure_localhost
        and parsed.scheme == "http"
        and parsed.hostname in {"localhost", "127.0.0.1"}
    )
    if (parsed.scheme != "https" and not local) or not parsed.hostname:
        raise AuthConfigurationError("OIDC discovery returned an unsafe endpoint")
    if parsed.username or parsed.password or parsed.fragment:
        raise AuthConfigurationError("OIDC discovery returned an invalid endpoint")


def _required_text(payload: Mapping[str, object], name: str) -> str:
    value = payload.get(name)
    if not isinstance(value, str) or not value:
        raise AuthConfigurationError(f"OIDC response field is missing: {name}")
    return value


def _required_claim(payload: Mapping[str, object], name: str) -> str:
    value = payload.get(name)
    if not isinstance(value, str) or not value:
        raise InvalidIdentityToken(f"Identity token claim is missing: {name}")
    return value


def _optional_claim(payload: Mapping[str, object], name: str) -> str | None:
    value = payload.get(name)
    return value if isinstance(value, str) and value else None


def _numeric_date(payload: Mapping[str, object], name: str) -> datetime:
    value = payload.get(name)
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        raise InvalidIdentityToken(f"Identity token claim is invalid: {name}")
    return datetime.fromtimestamp(value, UTC)


def _decode_segment(value: str) -> bytes:
    try:
        return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    except (ValueError, UnicodeEncodeError) as exc:
        raise InvalidIdentityToken("Identity token encoding is invalid") from exc


def _decode_jwt(
    token: str,
) -> tuple[dict[str, object], dict[str, object], bytes, bytes]:
    if len(token) > 131_072:
        raise InvalidIdentityToken("Identity token exceeds the size limit")
    parts = token.split(".")
    if len(parts) != 3 or any(
        re.fullmatch(r"[A-Za-z0-9_-]+", part) is None for part in parts
    ):
        raise InvalidIdentityToken("Identity token structure is invalid")
    try:
        header = json.loads(_decode_segment(parts[0]))
        payload = json.loads(_decode_segment(parts[1]))
    except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise InvalidIdentityToken("Identity token JSON is invalid") from exc
    if not isinstance(header, dict) or not isinstance(payload, dict):
        raise InvalidIdentityToken("Identity token JSON is invalid")
    return (
        header,
        payload,
        f"{parts[0]}.{parts[1]}".encode("ascii"),
        _decode_segment(parts[2]),
    )


def _verify_rs256(
    jwk: Mapping[str, object], signed: bytes, signature: bytes
) -> None:
    if jwk.get("kty") != "RSA" or jwk.get("use", "sig") != "sig":
        raise InvalidIdentityToken("OIDC signing key type is invalid")
    if jwk.get("alg", "RS256") != "RS256":
        raise InvalidIdentityToken("OIDC signing key algorithm is invalid")
    modulus = jwk.get("n")
    exponent = jwk.get("e")
    if not isinstance(modulus, str) or not isinstance(exponent, str):
        raise InvalidIdentityToken("OIDC RSA signing key is invalid")
    try:
        public_key = rsa.RSAPublicNumbers(
            int.from_bytes(_decode_segment(exponent), "big"),
            int.from_bytes(_decode_segment(modulus), "big"),
        ).public_key()
    except ValueError as exc:
        raise InvalidIdentityToken("OIDC RSA signing key is invalid") from exc
    public_key.verify(signature, signed, padding.PKCS1v15(), SHA256())
