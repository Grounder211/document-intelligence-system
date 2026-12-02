"""Supabase-compatible JWT verification.

Supabase issues access tokens whose `sub` is the user's UUID. Two signing setups exist:
  * legacy shared secret (HS256)           -> DOCINT_JWT_SECRET
  * asymmetric keys published as a JWKS    -> DOCINT_JWT_JWKS_URL (ES256/RS256)
The algorithm allow-list is fixed by configuration, never read from the token header, which prevents
"alg=none" and HS/RS key-confusion attacks. exp, aud and (optionally) iss are required.
"""
from __future__ import annotations

import re
from typing import Callable

import jwt

from app.config import Settings

_SUB = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


class AuthError(Exception):
    pass


class JwtVerifier:
    def __init__(self, settings: Settings, key_resolver: Callable[[str], object] | None = None):
        self.audience, self.issuer = settings.jwt_audience, settings.jwt_issuer
        if settings.jwt_jwks_url:
            self.algorithms = ["ES256", "RS256"]
            client = jwt.PyJWKClient(settings.jwt_jwks_url, cache_keys=True, lifespan=3600)
            self._key = key_resolver or (lambda token: client.get_signing_key_from_jwt(token).key)
        elif settings.jwt_secret:
            self.algorithms = ["HS256"]
            secret = settings.jwt_secret.get_secret_value()
            if len(secret) < 32:
                raise RuntimeError("DOCINT_JWT_SECRET must be at least 32 characters")
            self._key = key_resolver or (lambda token: secret)
        else:
            raise RuntimeError("auth_mode=jwt requires DOCINT_JWT_SECRET or DOCINT_JWT_JWKS_URL")

    def verify(self, token: str) -> str:
        try:
            claims = jwt.decode(
                token, self._key(token), algorithms=self.algorithms, audience=self.audience, issuer=self.issuer,
                options={"require": ["exp", "sub"], "verify_iss": self.issuer is not None}, leeway=10)
        except Exception as exc:  # any failure -> same opaque 401; never echo token or reason to the client
            raise AuthError(type(exc).__name__) from None
        sub = claims.get("sub")
        if not isinstance(sub, str) or not _SUB.match(sub):
            raise AuthError("bad_sub")
        return sub
