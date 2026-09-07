"""
Authorization guards.

`require_user` is how any endpoint becomes protected. It is deliberately its
own module rather than living in dependencies.py: that file wires singletons at
startup, this one runs per request and needs the Request object.
"""

from fastapi import Depends, HTTPException, Request

from api.dependencies import get_auth_service
from services.auth import AuthService, SESSION_COOKIE
from services.auth.repository import UserRow


async def current_user(
    request: Request,
    svc: AuthService = Depends(get_auth_service),
) -> UserRow | None:
    """The signed-in user, or None. Never raises."""
    if svc is None or not svc.available:
        return None
    return await svc.resolve(request.cookies.get(SESSION_COOKIE))


async def require_user(
    user: UserRow | None = Depends(current_user),
) -> UserRow:
    """The signed-in user, or 401.

    Add `user: UserRow = Depends(require_user)` to any route and it is
    protected — enforced on the server, independently of whatever the frontend
    router believes. A client-side guard decides what to render; this decides
    what is allowed.
    """
    if user is None:
        raise HTTPException(
            status_code=401,
            detail="Sign in to continue.",
            headers={"WWW-Authenticate": "cookie"},
        )
    return user
