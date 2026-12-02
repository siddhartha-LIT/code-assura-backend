from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from urllib.parse import urlparse

import httpx
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from app.api.router import api_router
from app.core.config import settings
from app.core.container import (
    ApplicationContainer,
    build_development_container,
    build_production_container,
)
from app.core.exceptions import register_exception_handlers
from app.core.observability import instrument_fastapi


def create_app(container: ApplicationContainer | None = None) -> FastAPI:
    uses_database = container is None and settings.use_database
    if container is None:
        if settings.use_database:
            container = build_production_container()
        else:
            container = build_development_container()

    auth_http_client: httpx.AsyncClient | None = None

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        try:
            if uses_database:
                from app.db.schema import require_compatible_schema
                from app.db.session import engine

                require_compatible_schema(engine)
            yield
        finally:
            if auth_http_client is not None:
                await auth_http_client.aclose()
            container.close()

    application = FastAPI(title="DevSecOps Backend", version="0.1.0", lifespan=lifespan)
    application.add_middleware(
        CORSMiddleware,
        allow_origins=[
            item.strip() for item in settings.cors_origins.split(",") if item.strip()
        ],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    application.state.container = container
    application.state.uses_database = uses_database
    application.state.auth_sessions = None
    application.state.auth_cookie_name = (
        "__Host-orvion_session" if settings.auth_cookie_secure else "orvion_session"
    )
    register_exception_handlers(application)
    application.include_router(api_router)

    from app.auth.routes import create_auth_status_router

    application.include_router(
        create_auth_status_router(
            enabled=settings.auth_enabled,
            provider_name=settings.oidc_provider_name,
            demo_auth_enabled=settings.demo_auth_enabled,
        )
    )
    if settings.auth_enabled:
        if not uses_database:
            raise RuntimeError("Enabled authentication requires PostgreSQL persistence")
        from app.auth.config import OidcProviderConfig
        from app.auth.flow import OidcAuthorizationFlow
        from app.auth.oidc import HttpOidcClient
        from app.auth.routes import create_auth_router
        from app.auth.sessions import SessionCookieSettings
        from app.auth.stores import (
            SqlAuthorizationRequestStore,
            SqlIdentityResolver,
            SqlSessionStore,
        )
        from app.db.session import SessionFactory

        auth_config = OidcProviderConfig(
            enabled=True,
            provider_name=settings.oidc_provider_name,
            issuer_url=settings.oidc_issuer_url,
            client_id=settings.oidc_client_id,
            client_secret=settings.oidc_client_secret,
            redirect_uri=settings.oidc_redirect_uri,
            audience=settings.oidc_audience,
            scopes=tuple(settings.oidc_scopes.split()),
            allow_insecure_localhost=settings.oidc_allow_insecure_localhost,
        )
        auth_config.validate()
        redirect_host = urlparse(settings.oidc_redirect_uri or "").hostname
        if not settings.auth_cookie_secure and (
            not settings.oidc_allow_insecure_localhost
            or redirect_host not in {"localhost", "127.0.0.1"}
        ):
            raise RuntimeError(
                "Insecure auth cookies are allowed only for explicit localhost OIDC"
            )
        auth_http_client = httpx.AsyncClient(
            timeout=httpx.Timeout(settings.upstream_timeout_seconds),
            # Authentication must not silently inherit stale or untrusted
            # process-level proxy variables. Azure/local OIDC is direct unless
            # an explicit provider transport is configured.
            trust_env=False,
        )
        from datetime import timedelta

        from app.auth.throttle import SqlAuthThrottler

        auth_session_store = SqlSessionStore(
            SessionFactory,
            idle_timeout=timedelta(seconds=settings.auth_session_idle_seconds),
            activity_write_interval=timedelta(
                seconds=settings.auth_session_activity_write_seconds
            ),
            demo_sessions_enabled=settings.demo_auth_enabled,
        )
        auth_throttler = (
            SqlAuthThrottler(
                SessionFactory,
                window=timedelta(seconds=settings.auth_throttle_window_seconds),
                login_limit=settings.auth_login_limit,
                callback_limit=settings.auth_callback_limit,
                trusted_proxy_cidrs=settings.auth_trusted_proxy_cidrs,
            )
            if settings.auth_throttle_enabled
            else None
        )
        application.state.auth_sessions = auth_session_store
        auth_flow = OidcAuthorizationFlow(
            config=auth_config,
            client=HttpOidcClient(auth_config, auth_http_client),
            requests=SqlAuthorizationRequestStore(SessionFactory),
            sessions=auth_session_store,
            identities=SqlIdentityResolver(SessionFactory),
        )
        demo_auth = None
        if settings.demo_auth_enabled:
            from app.auth.demo import DemoAuthenticationService

            demo_auth = DemoAuthenticationService(
                SessionFactory,
                auth_session_store,
                session_ttl=timedelta(seconds=settings.demo_auth_session_seconds),
            )
        application.include_router(
            create_auth_router(
                auth_flow,
                post_login_redirect=settings.auth_post_login_redirect,
                post_logout_redirect=settings.auth_post_logout_redirect,
                cookies=SessionCookieSettings(
                    name=(
                        "__Host-orvion_session"
                        if settings.auth_cookie_secure
                        else "orvion_session"
                    ),
                    secure=settings.auth_cookie_secure,
                ),
                throttler=auth_throttler,
                demo_auth=demo_auth,
            )
        )

    if uses_database:
        from uuid import uuid4

        from app.db.session import REQUEST_SESSION_SCOPE, SessionLocal

        @application.middleware("http")
        async def remove_session(request: Request, call_next):
            scope_token = REQUEST_SESSION_SCOPE.set(uuid4())
            try:
                return await call_next(request)
            finally:
                SessionLocal.remove()
                REQUEST_SESSION_SCOPE.reset(scope_token)

    instrument_fastapi(application)

    return application
