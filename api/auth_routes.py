"""
Authentication endpoints.

HTTP only: cookies, status codes, request shapes. Every rule lives in
AuthService, which is why this file has no hashing, no SQL and no expiry
arithmetic in it.
"""

from __future__ import annotations

import os

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response

from api.dependencies import get_auth_service
from models.schemas import (
    AuthResponse,
    LoginRequest,
    MeResponse,
    PublicUser,
    RegisterRequest,
    SimpleMessage,
)
from services.auth import AuthError, AuthService, SESSION_COOKIE
from utils.config_loader import load_config
from utils.logger import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/api/auth", tags=["auth"])

_SETTINGS = load_config().get("auth") or {}
# Secure cookies require HTTPS, which localhost is not. Driven by config rather
# than by guessing from the request, so a deployment cannot accidentally serve
# insecure cookies because a proxy header was missing.
_SECURE_COOKIES = (
    os.getenv("SECURE_COOKIES", "").strip().lower() in ("1", "true")
    or bool(_SETTINGS.get("secure_cookies", False))
)
_SESSION_DAYS = int(_SETTINGS.get("session_days", 30))


def _set_session_cookie(response: Response, token: str) -> None:
    """The cookie. This is the whole authentication surface.

    httponly   JavaScript cannot read it, so an XSS bug cannot exfiltrate the
               session. This is the single most valuable property here and the
               reason the token is not in localStorage.
    samesite   'lax' blocks the cookie on cross-site POSTs, which is what makes
               CSRF hard. 'strict' would also drop it when following a link in
               from elsewhere, logging people out for no security gain.
    secure     HTTPS only. Off in local development because localhost is HTTP;
               see config.yaml, and turn it on for anything deployed.
    path       Site-wide: the SPA calls /api/auth and /api/v1 alike.
    """
    response.set_cookie(
        key=SESSION_COOKIE,
        value=token,
        max_age=_SESSION_DAYS * 24 * 3600,
        httponly=True,
        secure=_SECURE_COOKIES,
        samesite="lax",
        path="/",
    )


def _clear_session_cookie(response: Response) -> None:
    # Same attributes as when it was set — a browser will not replace a cookie
    # whose path or security flags differ, and the stale one would survive.
    response.delete_cookie(
        key=SESSION_COOKIE,
        httponly=True,
        secure=_SECURE_COOKIES,
        samesite="lax",
        path="/",
    )


def _client_ip(request: Request) -> str | None:
    """The caller's address, for rate limiting only.

    X-Forwarded-For is honoured because this sits behind the Next.js rewrite in
    development and would sit behind a proxy in production. It is spoofable, so
    it is used ONLY for throttling and never for authorization — the worst a
    forged header achieves is evading a rate limit it could evade anyway by
    changing address.
    """
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip() or None
    return request.client.host if request.client else None


def _require_same_origin(request: Request) -> None:
    """Origin check on state-changing requests. CSRF defence in depth.

    SameSite=lax already blocks cross-site POSTs in every browser that
    implements it. This is the second layer, for older browsers and for
    anything that manages to send the cookie anyway: a real cross-site attack
    cannot forge the Origin header, because the browser sets it.

    A missing Origin is allowed. Non-browser clients — curl, the test suite,
    server-to-server calls — send none, and those are not the threat CSRF
    describes: an attacker needs a victim's browser to carry the cookie.
    """
    origin = request.headers.get("origin")
    if not origin:
        return

    allowed = list(_SETTINGS.get("allowed_origins") or [])
    env_origins = os.getenv("ALLOWED_ORIGINS", "")
    if env_origins:
        allowed.extend(o.strip() for o in env_origins.split(",") if o.strip())
    if origin in allowed:
        return

    # Same-host is a convenience for direct calls. It does NOT cover the dev
    # setup: the browser's Origin is localhost:3000 while this service's Host
    # is 127.0.0.1:8000 behind the Next rewrite, so the browser-facing origin
    # has to be named in config. X-Forwarded-Host is deliberately not consulted
    # — see the note beside allowed_origins in config.yaml.
    host = request.headers.get("host", "")
    if host and origin in (f"http://{host}", f"https://{host}"):
        return

    logger.warning("Rejected cross-origin auth request from %s", origin)
    raise HTTPException(status_code=403, detail="Request blocked.")


def _guard(svc: AuthService) -> None:
    if not svc.available:
        # Courses still work without PostgreSQL; authentication cannot.
        raise HTTPException(
            status_code=503,
            detail="Accounts are unavailable right now. Please try again shortly.",
        )


@router.post("/register", response_model=AuthResponse, status_code=201)
async def register(
    body: RegisterRequest,
    request: Request,
    response: Response,
    svc: AuthService = Depends(get_auth_service),
    user_agent: str | None = Header(default=None, alias="user-agent"),
):
    """Create an account and sign in, in one transaction."""
    _require_same_origin(request)
    _guard(svc)
    try:
        user, token = await svc.register(
            email=body.email,
            password=body.password,
            name=body.name,
            user_agent=user_agent,
            ip=_client_ip(request),
        )
    except AuthError as e:
        raise HTTPException(status_code=e.status, detail=e.message) from None

    _set_session_cookie(response, token)
    return AuthResponse(user=PublicUser(**user.public()))


@router.post("/login", response_model=AuthResponse)
async def login(
    body: LoginRequest,
    request: Request,
    response: Response,
    svc: AuthService = Depends(get_auth_service),
    user_agent: str | None = Header(default=None, alias="user-agent"),
):
    """Verify credentials and start a fresh session.

    A new session row every time, and the old cookie is simply replaced. That
    is session rotation: a token captured before login is not valid after it.
    """
    _require_same_origin(request)
    _guard(svc)
    try:
        user, token = await svc.login(
            email=body.email,
            password=body.password,
            user_agent=user_agent,
            ip=_client_ip(request),
        )
    except AuthError as e:
        raise HTTPException(status_code=e.status, detail=e.message) from None

    _set_session_cookie(response, token)
    return AuthResponse(user=PublicUser(**user.public()))


@router.post("/logout", response_model=SimpleMessage)
async def logout(
    request: Request,
    response: Response,
    svc: AuthService = Depends(get_auth_service),
):
    """Destroy the session, then clear the cookie.

    Always answers 200, even with no session. Logging out is idempotent, and
    reporting "you were not signed in" tells a caller something about state
    they should not be asking about.
    """
    _require_same_origin(request)
    await svc.logout(request.cookies.get(SESSION_COOKIE))
    _clear_session_cookie(response)
    return SimpleMessage(ok=True, message="Signed out.")


@router.get("/me", response_model=MeResponse)
async def me(
    request: Request,
    svc: AuthService = Depends(get_auth_service),
):
    """Who is signed in, if anyone.

    Returns 200 with `user: null` when signed out rather than 401 — see
    MeResponse. The client asks this on every load to decide what to render,
    and a visitor is not an error.
    """
    if not svc.available:
        return MeResponse(user=None)
    user = await svc.resolve(request.cookies.get(SESSION_COOKIE))
    return MeResponse(user=PublicUser(**user.public()) if user else None)
