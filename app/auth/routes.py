"""FastAPI route factories for the opt-in Phase 3 OIDC flow."""

import hmac
import logging
from datetime import UTC, datetime
from urllib.parse import urlparse
from uuid import UUID

from fastapi import APIRouter, Cookie, Header, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, Field

from app.auth.claims import ClaimConflict, IdentityClaimService
from app.auth.errors import (
    AccessDenied,
    AuthConfigurationError,
    AuthError,
    AuthorizationStateInvalid,
)
from app.auth.flow import CallbackResult, OidcAuthorizationFlow, PendingCallbackResult
from app.auth.permissions import effective_permissions
from app.auth.sessions import SessionCookieSettings
from app.auth.throttle import SqlAuthThrottler
from app.db.session import SessionFactory

_log = logging.getLogger("codeassura.identity")


def _auth_event(event: str, outcome: str, reason: str) -> None:
    _log.info(
        "authentication event",
        extra={"event_name": event, "outcome": outcome, "reason_code": reason},
    )


def create_auth_router(
    flow: OidcAuthorizationFlow,
    *,
    post_login_redirect: str = "/devops/dashboard",
    post_logout_redirect: str = "/",
    cookies: SessionCookieSettings = SessionCookieSettings(),
    throttler: SqlAuthThrottler | None = None,
    demo_auth=None,
) -> APIRouter:
    """Create auth routes without mounting them into the application."""
    router = APIRouter(prefix="/auth", tags=["authentication"])
    state_cookie_name = (
        "__Host-orvion_oidc_state"
        if cookies.name.startswith("__Host-")
        else "orvion_oidc_state"
    )
    invite_cookie_name = (
        "__Host-orvion_invitation"
        if cookies.name.startswith("__Host-")
        else "orvion_invitation"
    )
    pending_cookie_name = (
        "__Host-orvion_pending"
        if cookies.name.startswith("__Host-")
        else "orvion_pending"
    )

    def set_session_cookies(response: Response, result: CallbackResult) -> None:
        max_age = max(
            0, int((result.session.expires_at - datetime.now(UTC)).total_seconds())
        )
        response.set_cookie(
            cookies.name,
            result.session_token,
            httponly=cookies.http_only,
            secure=cookies.secure,
            samesite=cookies.same_site,
            path=cookies.path,
            max_age=max_age,
        )
        response.set_cookie(
            "orvion_csrf",
            result.csrf_token,
            httponly=False,
            secure=cookies.secure,
            samesite="strict",
            path=cookies.path,
            max_age=max_age,
        )

    def require_frontend_origin(request: Request) -> None:
        origin = urlparse(request.headers.get("origin", ""))
        expected = urlparse(post_login_redirect)
        if (
            not origin.scheme
            or origin.scheme != expected.scheme
            or origin.netloc != expected.netloc
        ):
            raise HTTPException(status_code=403, detail="Same-origin request required")

    class InvitationStart(BaseModel):
        token: str = Field(min_length=32, max_length=256)

    class DemoLogin(BaseModel):
        identifier: str = Field(min_length=1, max_length=320)
        password: str = Field(min_length=1, max_length=1024)

    @router.post("/demo/login")
    async def demo_login(request: Request, payload: DemoLogin) -> JSONResponse:
        if demo_auth is None:
            raise HTTPException(status_code=404, detail="Not Found")
        require_frontend_origin(request)
        if throttler is not None:
            retry_after = throttler.check("login", request)
            if retry_after is not None:
                _auth_event("auth.demo.login", "denied", "AUTH_RATE_LIMITED")
                raise HTTPException(
                    status_code=429,
                    detail="Too many authentication attempts",
                    headers={"Retry-After": str(retry_after)},
                )
        try:
            result = await demo_auth.authenticate(payload.identifier, payload.password)
        except AccessDenied as error:
            _auth_event("auth.demo.login", "denied", "INVALID_CREDENTIALS")
            raise HTTPException(
                status_code=401, detail="Invalid username or password"
            ) from error
        response = JSONResponse({"redirect": post_login_redirect})
        set_session_cookies(response, result)
        response.headers["Cache-Control"] = "no-store"
        _auth_event("auth.demo.login", "allowed", "LOGIN_SUCCEEDED")
        return response

    @router.post("/invitations/start", status_code=204)
    async def start_invitation(request: Request, payload: InvitationStart) -> Response:
        origin = request.headers.get("origin", "")
        parsed = urlparse(origin)
        frontend = urlparse(post_login_redirect)
        if (
            not origin
            or parsed.scheme != frontend.scheme
            or parsed.netloc != frontend.netloc
        ):
            raise HTTPException(status_code=403, detail="Same-origin request required")
        response = Response(status_code=204)
        response.set_cookie(
            invite_cookie_name,
            payload.token,
            httponly=True,
            secure=cookies.secure,
            samesite="lax",
            path=cookies.path,
            max_age=600,
        )
        return response

    @router.get("/login", include_in_schema=False)
    async def login(request: Request) -> RedirectResponse:
        if throttler is not None:
            retry_after = throttler.check("login", request)
            if retry_after is not None:
                _auth_event("auth.login", "denied", "AUTH_RATE_LIMITED")
                raise HTTPException(
                    status_code=429,
                    detail="Too many authentication attempts",
                    headers={"Retry-After": str(retry_after)},
                )
        try:
            result = await flow.begin_login()
        except AuthConfigurationError as error:
            _auth_event("auth.login", "error", "IDENTITY_PROVIDER_UNAVAILABLE")
            raise HTTPException(
                status_code=503, detail="Identity provider is unavailable"
            ) from error
        response = RedirectResponse(result.authorization_url, status_code=302)
        _auth_event("auth.login", "allowed", "LOGIN_STARTED")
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
        request: Request,
        code: str = Query(min_length=1),
        state: str = Query(min_length=1),
        state_cookie: str | None = Cookie(default=None, alias=state_cookie_name),
        invitation_token: str | None = Cookie(default=None, alias=invite_cookie_name),
    ) -> RedirectResponse:
        if throttler is not None:
            retry_after = throttler.check("callback", request)
            if retry_after is not None:
                _auth_event("auth.callback", "denied", "AUTH_RATE_LIMITED")
                raise HTTPException(
                    status_code=429,
                    detail="Too many authentication attempts",
                    headers={"Retry-After": str(retry_after)},
                )
        if state_cookie is None or not hmac.compare_digest(state_cookie, state):
            _auth_event("auth.callback", "denied", "OIDC_STATE_MISMATCH")
            raise HTTPException(status_code=401, detail="OIDC callback rejected")
        try:
            result = await flow.complete_callback(
                code=code, state=state, invitation_token=invitation_token
            )
        except AuthError as error:
            reason = (
                "OIDC_STATE_INVALID"
                if isinstance(error, AuthorizationStateInvalid)
                else "IDENTITY_ACCESS_DENIED"
                if isinstance(error, AccessDenied)
                else "OIDC_CALLBACK_REJECTED"
            )
            _auth_event("auth.callback", "denied", reason)
            raise HTTPException(
                status_code=401, detail="OIDC callback rejected"
            ) from error
        frontend = urlparse(post_login_redirect)
        if isinstance(result, PendingCallbackResult):
            response = RedirectResponse(
                f"{frontend.scheme}://{frontend.netloc}/workspace", status_code=303
            )
            response.delete_cookie(
                cookies.name, path=cookies.path, secure=cookies.secure
            )
            response.delete_cookie(
                "orvion_csrf", path=cookies.path, secure=cookies.secure
            )
            response.set_cookie(
                pending_cookie_name,
                result.pending_token,
                httponly=True,
                secure=cookies.secure,
                samesite="lax",
                path=cookies.path,
                max_age=600,
            )
            response.delete_cookie(state_cookie_name, path=cookies.path)
            response.delete_cookie(invite_cookie_name, path=cookies.path)
            _auth_event("auth.callback", "allowed", "WORKSPACE_SELECTION_REQUIRED")
            return response
        response = RedirectResponse(post_login_redirect, status_code=303)
        response.delete_cookie(
            pending_cookie_name, path=cookies.path, secure=cookies.secure
        )
        _log.info(
            "authentication event",
            extra={
                "event_name": "auth.session.created",
                "outcome": "allowed",
                "reason_code": "LOGIN_SUCCEEDED",
                "actor_id": result.session.principal.user_id,
                "organization_id": result.session.principal.organization_id,
            },
        )
        response.delete_cookie(
            state_cookie_name,
            path=cookies.path,
            secure=cookies.secure,
            httponly=True,
            samesite="lax",
        )
        response.delete_cookie(
            invite_cookie_name,
            path=cookies.path,
            secure=cookies.secure,
            httponly=True,
            samesite="lax",
        )
        set_session_cookies(response, result)
        return response

    @router.get("/workspaces")
    async def workspaces(
        session_token: str | None = Cookie(default=None, alias=cookies.name),
        pending_token: str | None = Cookie(default=None, alias=pending_cookie_name),
    ) -> JSONResponse:
        try:
            items = (
                (await flow.user_workspaces(session_token))
                if session_token
                else (await flow.pending_workspaces(pending_token or ""))
            )
        except AuthError as error:
            raise HTTPException(
                status_code=401, detail="Authentication required"
            ) from error
        response = JSONResponse({"items": items, "pending": not bool(session_token)})
        response.headers["Cache-Control"] = "no-store"
        return response

    @router.post("/workspaces/{organization_id}/select")
    async def select_workspace(
        request: Request,
        organization_id: UUID,
        session_token: str | None = Cookie(default=None, alias=cookies.name),
        pending_token: str | None = Cookie(default=None, alias=pending_cookie_name),
        csrf_token: str | None = Header(default=None, alias="X-CSRF-Token"),
    ) -> JSONResponse:
        require_frontend_origin(request)
        try:
            if session_token:
                result = await flow.switch_organization(
                    session_token, csrf_token or "", organization_id
                )
            else:
                result = await flow.select_organization(
                    pending_token or "", organization_id
                )
        except AuthError as error:
            raise HTTPException(
                status_code=403, detail="Workspace selection denied"
            ) from error
        response = JSONResponse({"organization_id": str(organization_id)})
        set_session_cookies(response, result)
        response.delete_cookie(
            pending_cookie_name, path=cookies.path, secure=cookies.secure
        )
        response.headers["Cache-Control"] = "no-store"
        _auth_event("auth.organization.select", "allowed", "WORKSPACE_SELECTED")
        return response

    @router.post("/identity-claims/{organization_id}")
    async def request_identity_claim(
        request: Request,
        organization_id: UUID,
        pending_token: str | None = Cookie(default=None, alias=pending_cookie_name),
    ) -> JSONResponse:
        require_frontend_origin(request)
        if not pending_token:
            raise HTTPException(status_code=401, detail="Verified sign-in required")
        if throttler is not None:
            retry_after = throttler.check("identity_claim", request)
            if retry_after is not None:
                raise HTTPException(
                    status_code=429,
                    detail="Too many requests",
                    headers={"Retry-After": str(retry_after)},
                )
        try:
            claim_id = IdentityClaimService(SessionFactory).request(
                pending_token, organization_id
            )
        except AccessDenied as error:
            raise HTTPException(status_code=403, detail=str(error)) from error
        except ClaimConflict as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        response = JSONResponse(
            {"claim_id": str(claim_id), "status": "pending"}, status_code=202
        )
        response.headers["Cache-Control"] = "no-store"
        return response

    @router.get("/session/me")
    async def session_me(
        session_token: str | None = Cookie(default=None, alias=cookies.name),
    ) -> JSONResponse:
        try:
            session = await flow.session_me(session_token or "")
        except AuthError as error:
            _auth_event("auth.session.read", "denied", "SESSION_UNAVAILABLE")
            raise HTTPException(
                status_code=401, detail="Authentication required"
            ) from error
        principal = session.principal
        permissions = effective_permissions(principal)

        from app.core.config import settings

        if (
            settings.use_database
            and principal.user_id is not None
            and principal.organization_id is not None
        ):
            from app.auth.errors import AccessDenied
            from app.auth.scoped_access import ScopedAccessService
            from app.db.session import SessionFactory

            try:
                permissions = ScopedAccessService(
                    SessionFactory
                ).effective(principal)
            except AccessDenied as error:
                raise HTTPException(
                    status_code=403,
                    detail="Active organization membership required",
                ) from error

        response = JSONResponse(
            {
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
                "permissions": sorted(permissions),
            }
        )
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
            _auth_event("auth.logout", "denied", "LOGOUT_REJECTED")
            raise HTTPException(status_code=401, detail="Logout rejected") from error
        _auth_event("auth.logout", "allowed", "SESSION_REVOKED")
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


def create_auth_status_router(
    *, enabled: bool, provider_name: str, demo_auth_enabled: bool = False
) -> APIRouter:
    """Expose only activation state; never provider credentials or endpoints."""
    router = APIRouter(prefix="/auth", tags=["authentication"])

    @router.get("/status")
    async def auth_status() -> dict[str, object]:
        return {
            "enabled": enabled,
            "provider": provider_name if enabled else None,
            "login_path": "/auth/login" if enabled else None,
            "demo_auth_enabled": demo_auth_enabled,
        }

    return router
