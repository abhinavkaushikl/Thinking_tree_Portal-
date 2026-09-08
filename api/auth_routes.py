"""
Authentication endpoints.

HTTP only: cookies, status codes, request shapes. Every rule lives in
AuthService, which is why this file has no hashing, no SQL and no expiry
arithmetic in it.
"""

from __future__ import annotations

import os
import secrets
from urllib.parse import urlencode, urlsplit

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
import httpx
from authlib.jose import JsonWebKey, jwt
from fastapi.responses import RedirectResponse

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
_OAUTH_STATE_COOKIE = "tt_oauth_state"
_OAUTH_STATE_SECONDS = 600


def _allowed_origins() -> list[str]:
    configured = os.getenv("ALLOWED_ORIGINS", "").strip()
    if configured:
        return [origin.strip() for origin in configured.split(",") if origin.strip()]
    return list(_SETTINGS.get("allowed_origins") or [])


def _frontend_origin() -> str:
    """The origin the browser is actually on.

    Not the backend's own origin. The browser reaches this service through the
    Next rewrite, so every cookie in the OAuth flow — the state cookie and the
    session cookie the callback issues — is stored against this host.
    """
    return os.getenv("FRONTEND_URL", "").strip().rstrip("/")


def _frontend_url() -> str:
    frontend_url = _frontend_origin()
    if not frontend_url:
        raise HTTPException(status_code=503, detail="Google sign-in is not configured.")
    return frontend_url


def _origin(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}".lower()


def _google_settings() -> tuple[str, str, str] | None:
    client_id = os.getenv("GOOGLE_CLIENT_ID", "").strip()
    client_secret = os.getenv("GOOGLE_CLIENT_SECRET", "").strip()
    frontend_url = _frontend_origin()
    if not client_id or not client_secret or not frontend_url:
        return None

    # The callback MUST land back on the frontend origin, which is where the
    # state cookie was set and where the session cookie has to end up. Point it
    # at the backend's own hostname instead and the callback arrives at a host
    # that was never handed either cookie: the state check sees nothing and
    # fails, and even if it did not, the session cookie would be written to a
    # domain the app never reads. That failure is completely silent — an
    # endless "google_invalid_state" bounce — so refuse the misconfiguration
    # here rather than serve a sign-in button that cannot work.
    redirect_uri = os.getenv("GOOGLE_REDIRECT_URI", "").strip()
    if not redirect_uri:
        return client_id, client_secret, f"{frontend_url}/api/auth/google/callback"
    if _origin(redirect_uri) != _origin(frontend_url):
        logger.error(
            "GOOGLE_REDIRECT_URI (%s) is not on FRONTEND_URL's origin (%s). "
            "The OAuth cookies live on the frontend origin; set it to "
            "%s/api/auth/google/callback and register that URI in the Google "
            "Cloud console.",
            redirect_uri, frontend_url, frontend_url,
        )
        return None
    return client_id, client_secret, redirect_uri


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

    allowed = _allowed_origins()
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


def _set_oauth_state(response: Response, state: str) -> None:
    response.set_cookie(
        key=_OAUTH_STATE_COOKIE,
        value=state,
        max_age=_OAUTH_STATE_SECONDS,
        httponly=True,
        secure=_SECURE_COOKIES,
        samesite="lax",
        path="/api/auth/google",
    )


def _clear_oauth_state(response: Response) -> None:
    response.delete_cookie(
        key=_OAUTH_STATE_COOKIE,
        httponly=True,
        secure=_SECURE_COOKIES,
        samesite="lax",
        path="/api/auth/google",
    )


def _oauth_failure(error: str = "google_failed") -> RedirectResponse:
    # Deliberately does not use _frontend_url(): this path runs precisely when
    # the deployment may be misconfigured, and raising here would answer a
    # failed sign-in with a 500 that says nothing about why.
    base = _frontend_origin()
    redirect = RedirectResponse(
        url=f"{base}/login?{urlencode({'auth_error': error})}", status_code=303
    )
    _clear_oauth_state(redirect)
    return redirect


def _guard(svc: AuthService) -> None:
    if not svc.available:
        # Courses still work without PostgreSQL; authentication cannot.
        raise HTTPException(
            status_code=503,
            detail="Accounts are unavailable right now. Please try again shortly.",
        )


@router.get("/google")
async def google_start(svc: AuthService = Depends(get_auth_service)):
    _guard(svc)
    settings = _google_settings()
    if settings is None:
        raise HTTPException(status_code=503, detail="Google sign-in is not configured.")
    client_id, _, redirect_uri = settings
    state = secrets.token_urlsafe(32)
    query = urlencode(
        {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": "openid email profile",
            "state": state,
            "access_type": "online",
            "prompt": "select_account",
        }
    )
    redirect = RedirectResponse(
        f"https://accounts.google.com/o/oauth2/v2/auth?{query}", status_code=303
    )
    await svc.create_google_oauth_state(state, expires_at_seconds=_OAUTH_STATE_SECONDS)
    _set_oauth_state(redirect, state)
    return redirect


@router.get("/google/callback")
async def google_callback(
    request: Request,
    svc: AuthService = Depends(get_auth_service),
    user_agent: str | None = Header(default=None, alias="user-agent"),
):
    settings = _google_settings()
    state = request.query_params.get("state", "")
    cookie_state = request.cookies.get(_OAUTH_STATE_COOKIE, "")
    if settings is None or not state or not cookie_state or not secrets.compare_digest(state, cookie_state):
        return _oauth_failure("google_invalid_state")
    if request.query_params.get("error") or not request.query_params.get("code"):
        return _oauth_failure("google_cancelled")
    _guard(svc)
    if not await svc.consume_google_oauth_state(state):
        return _oauth_failure("google_invalid_state")

    client_id, client_secret, redirect_uri = settings
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            token_response = await client.post(
                "https://oauth2.googleapis.com/token",
                data={
                    "code": request.query_params["code"],
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "redirect_uri": redirect_uri,
                    "grant_type": "authorization_code",
                },
            )
            token_response.raise_for_status()
            token_data = token_response.json()
            id_token = token_data.get("id_token")
            if not id_token:
                raise ValueError("Google response did not contain an ID token")
            jwks_response = await client.get("https://www.googleapis.com/oauth2/v3/certs")
            jwks_response.raise_for_status()
            claims = jwt.decode(
                id_token,
                JsonWebKey.import_key_set(jwks_response.json()),
                claims_options={
                    "iss": {
                        "essential": True,
                        "values": ["https://accounts.google.com", "accounts.google.com"],
                    },
                    "aud": {"essential": True, "value": client_id},
                    "exp": {"essential": True},
                    "sub": {"essential": True},
                },
            )
            claims.validate()
    except Exception:
        logger.warning("Google OAuth validation failed", exc_info=True)
        return _oauth_failure("google_failed")

    email = str(claims.get("email", "")).strip().lower()
    subject = str(claims.get("sub", "")).strip()
    if not email or not subject or claims.get("email_verified") is not True:
        return _oauth_failure("google_failed")

    try:
        user, session_token = await svc.google_login(
            subject=subject,
            email=email,
            name=claims.get("name"),
            user_agent=user_agent,
            ip=_client_ip(request),
        )
    except AuthError as e:
        logger.info("Google sign-in rejected: %s", e.message)
        return _oauth_failure("google_linking_required" if e.status == 409 else "google_failed")

    redirect = RedirectResponse(url=f"{_frontend_url()}/", status_code=303)
    _set_session_cookie(redirect, session_token)
    _clear_oauth_state(redirect)
    return redirect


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
