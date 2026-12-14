"""Clerk sign-in for approvals (API side).

Off unless CLERK_JWKS_URL is set; then approve and reject need `Authorization: Bearer <Clerk
session JWT>`. The token is verified with PyJWT against Clerk's JWKS (keys cached), and the
approver is the signed-in person, never a name typed into the request body.

- CLERK_JWKS_URL            e.g. https://<your-app>.clerk.accounts.dev/.well-known/jwks.json
- CLERK_ISSUER              optional: the token's `iss` must match (your Clerk frontend API URL)
- CLERK_AUTHORIZED_PARTIES  optional, comma separated: the token's `azp` (the web origin that
                            asked for it) must be one of these

The approver name comes from the token's claims: name, full_name, first_name + last_name, email,
primary_email_address, then the user id (`sub`). Default Clerk session tokens carry only `sub`;
add name and email to the session token template to show people's names in the audit log.
Tokens are never logged.
"""

from __future__ import annotations

import logging
import os
import threading

import jwt

log = logging.getLogger("klinto.auth")

ALGORITHMS = ["RS256"]
LEEWAY_S = 10
JWKS_LIFESPAN_S = 600

_lock = threading.Lock()
_clients: dict[str, jwt.PyJWKClient] = {}


class AuthError(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status, self.detail = status, detail


def enabled() -> bool:
    return bool(os.environ.get("CLERK_JWKS_URL", "").strip())


def jwks_client(url: str) -> jwt.PyJWKClient:
    """One cached client per JWKS URL: the key set is cached for JWKS_LIFESPAN_S and signing keys
    by kid."""
    with _lock:
        if url not in _clients:
            _clients[url] = jwt.PyJWKClient(
                url, cache_keys=True, lifespan=JWKS_LIFESPAN_S, timeout=10
            )
        return _clients[url]


def _bearer(authorization: str | None) -> str:
    scheme, _, token = (authorization or "").strip().partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise AuthError(401, "sign in to approve: missing bearer token")
    return token.strip()


def verify(authorization: str | None) -> dict:
    """Verify a Clerk session token and return its claims. Raises AuthError (401 or 503)."""
    token = _bearer(authorization)
    url = os.environ["CLERK_JWKS_URL"].strip()
    issuer = os.environ.get("CLERK_ISSUER", "").strip() or None
    try:
        key = jwks_client(url).get_signing_key_from_jwt(token)
    except jwt.PyJWKClientConnectionError as e:
        log.warning("Clerk: could not fetch the JWKS (%s)", type(e).__name__)
        raise AuthError(503, "could not check the sign-in right now") from e
    except (jwt.PyJWKClientError, jwt.InvalidTokenError) as e:
        raise AuthError(401, "invalid sign-in token") from e
    try:
        claims = jwt.decode(
            token,
            key.key,
            algorithms=ALGORITHMS,
            issuer=issuer,
            leeway=LEEWAY_S,
            options={
                "require": ["exp", "sub"],
                "verify_iss": issuer is not None,
                "verify_aud": False,  # Clerk session tokens use azp, checked below
            },
        )
    except jwt.ExpiredSignatureError as e:
        raise AuthError(401, "sign-in token expired") from e
    except jwt.InvalidTokenError as e:
        raise AuthError(401, "invalid sign-in token") from e
    parties = [
        p.strip().rstrip("/")
        for p in os.environ.get("CLERK_AUTHORIZED_PARTIES", "").split(",")
        if p.strip()
    ]
    if parties and str(claims.get("azp", "")).rstrip("/") not in parties:
        raise AuthError(401, "sign-in token is for another site")
    return claims


def approver_name(claims: dict) -> str:
    def s(k: str) -> str:
        v = claims.get(k)
        return v.strip() if isinstance(v, str) else ""

    full = " ".join(x for x in (s("first_name"), s("last_name")) if x)
    for name in (s("name"), s("full_name"), full, s("email"), s("primary_email_address")):
        if name:
            return name[:80]
    return s("sub")[:80]


def approver(authorization: str | None) -> str:
    """The signed-in person's name for the audit log. Raises AuthError."""
    return approver_name(verify(authorization))
