import re

from fastapi import Depends, Header, HTTPException, Request

from app.config import Settings
from app.services.auth import AuthError

_USER_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def get_settings_dep(request: Request) -> Settings:
    return request.app.state.settings


def current_user(request: Request, x_user_id: str | None = Header(default=None)) -> str:
    """Resolve the caller's identity. Fails closed.

    `dev_header` trusts X-User-Id (refused outside env=dev at startup); `jwt` verifies a Supabase bearer token.
    Routes only ever see the resulting owner_id.
    """
    settings: Settings = request.app.state.settings
    if settings.auth_mode == "dev_header":
        if not x_user_id or not _USER_ID.match(x_user_id):
            raise HTTPException(401, {"code": "unauthenticated", "message": "Missing or invalid X-User-Id header."})
        return x_user_id
    if settings.auth_mode == "jwt":
        auth = request.headers.get("Authorization", "")
        scheme, _, token = auth.partition(" ")
        if scheme.lower() != "bearer" or not token.strip():
            raise HTTPException(401, {"code": "unauthenticated", "message": "Missing bearer token."},
                                headers={"WWW-Authenticate": "Bearer"})
        try:
            return request.app.state.jwt.verify(token.strip())
        except AuthError:
            raise HTTPException(401, {"code": "unauthenticated", "message": "Invalid or expired token."},
                                headers={"WWW-Authenticate": "Bearer"})
    raise HTTPException(401, {"code": "unauthenticated", "message": "Authentication is not configured."})


def rate_limited(bucket: str):
    """Dependency factory: authenticate, then enforce the per-user limit for `bucket` (429 + Retry-After)."""
    def dep(request: Request, owner_id: str = Depends(current_user)) -> str:
        wait = request.app.state.limiter.check(owner_id, bucket)
        if wait is not None:
            raise HTTPException(429, {"code": "rate_limited", "message": "Too many requests. Please slow down."},
                                headers={"Retry-After": str(int(wait) + 1)})
        return owner_id
    return dep
