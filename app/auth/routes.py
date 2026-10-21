"""FastAPI route factories for the opt-in Phase 3 OIDC flow."""

import hmac
from datetime import UTC, datetime

from fastapi import APIRouter, Cookie, Header, HTTPException, Query
from fastapi.responses import JSONResponse, RedirectResponse

from app.auth.errors import AuthConfigurationError, AuthError
from app.auth.flow import OidcAuthorizationFlow
from app.auth.permissions import effective_permissions
from app.auth.sessions import SessionCookieSettings


def create_auth_router(
    flow: OidcAuthorizationFlow,
    *,
    post_login_redirect: str = "/devops/dashboard",
    post_logout_redirect: str = "/",
    cookies: SessionCookieSettings = SessionCookieSettings(),
) -> APIRouter:
    """Create auth routes without mounting them into the application."""
    router = APIRouter(prefix="/auth", tags=["authentication"])
    state_cookie_name = (
        "__Host-orvion_oidc_state"
        if cookies.name.startswith("__Host-")
        else "orvion_oidc_state"
    )

    @router.get("/login", include_in_schema=False)
    async def login() -> RedirectResponse:
        try:
            result = await flow.begin_login()
        except AuthConfigurationError as error:
            raise HTTPException(
                status_code=503, detail="Identity provider is unavailable"
            ) from error
        response = RedirectResponse(result.authorization_url, status_code=302)
        response.set_cookie(
            state_cookie_name,
            result.state,
            httponly=True,
            secure=cookies.secure,
            samesite="lax",
            path=cookies.path,
            max_age=600,
        )
        return response

    @router.get("/callback", include_in_schema=False)
    async def callback(
        code: str = Query(min_length=1),
        state: str = Query(min_length=1),
        state_cookie: str | None = Cookie(default=None, alias=state_cookie_name),
    ) -> RedirectResponse:
        if state_cookie is None or not hmac.compare_digest(state_cookie, state):
            raise HTTPException(status_code=401, detail="OIDC callback rejected")
        try:
            result = await flow.complete_callback(code=code, state=state)
        except AuthError as error:
            raise HTTPException(
                status_code=401, detail="OIDC callback rejected"
            ) from error
        response = RedirectResponse(post_login_redirect, status_code=303)
        response.delete_cookie(
            state_cookie_name,
            path=cookies.path,
            secure=cookies.secure,
            httponly=True,
            samesite="lax",
        )
        response.set_cookie(
            cookies.name,
            result.session_token,
            httponly=cookies.http_only,
            secure=cookies.secure,
            samesite=cookies.same_site,
            path=cookies.path,
            max_age=max(
                0,
                int((result.session.expires_at - datetime.now(UTC)).total_seconds()),
            ),
        )
        response.set_cookie(
            "orvion_csrf",
            result.csrf_token,
            httponly=False,
            secure=cookies.secure,
            samesite="strict",
            path=cookies.path,
            max_age=max(
                0,
                int((result.session.expires_at - datetime.now(UTC)).total_seconds()),
            ),
        )
        return response

    @router.get("/session/me")
    async def session_me(
        session_token: str | None = Cookie(default=None, alias=cookies.name),
    ) -> JSONResponse:
        try:
            session = await flow.session_me(session_token or "")
        except AuthError as error:
            raise HTTPException(
                status_code=401, detail="Authentication required"
            ) from error
        principal = session.principal
        response = JSONResponse({
            "actor_type": principal.actor_type.value,
            "display_name": principal.display_name,
            "email": principal.email,
            "organization_id": str(principal.organization_id)
            if principal.organization_id
            else None,
            "organization": (
                {
                    "id": str(principal.organization_id),
                    "display_name": principal.organization_name,
                }
                if principal.organization_id
                else None
            ),
            "roles": sorted(principal.roles),
            "permissions": sorted(effective_permissions(principal)),
        })
        response.headers["Cache-Control"] = "no-store"
        return response

    @router.post("/logout", status_code=303)
    async def logout(
        session_token: str | None = Cookie(default=None, alias=cookies.name),
        csrf_token: str | None = Header(default=None, alias="X-CSRF-Token"),
    ) -> RedirectResponse:
        try:
            await flow.logout(
                session_token=session_token or "",
                csrf_token=csrf_token or "",
            )
        except AuthError as error:
            raise HTTPException(status_code=401, detail="Logout rejected") from error
        response = RedirectResponse(post_logout_redirect, status_code=303)
        response.delete_cookie(
            cookies.name,
            path=cookies.path,
            secure=cookies.secure,
            httponly=cookies.http_only,
            samesite=cookies.same_site,
        )
        response.delete_cookie(
            "orvion_csrf",
            path=cookies.path,
            secure=cookies.secure,
            httponly=False,
            samesite="strict",
        )
        return response

    return router


def create_auth_status_router(*, enabled: bool, provider_name: str) -> APIRouter:
    """Expose only activation state; never provider credentials or endpoints."""
    router = APIRouter(prefix="/auth", tags=["authentication"])

    @router.get("/status")
    async def auth_status() -> dict[str, object]:
        return {
            "enabled": enabled,
            "provider": provider_name if enabled else None,
            "login_path": "/auth/login" if enabled else None,
        }

    return router
