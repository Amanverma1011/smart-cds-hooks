"""Verify the JWT that CDS Hooks clients (EHRs) send in the Authorization header.

Follows the CDS Hooks security model: the EHR signs a short-lived JWT with its private key, the
service checks the signature against the issuer's published JWKS, plus aud, exp, iat and jti.
Only issuers configured in CDS_TRUSTED_ISSUERS are accepted, and their JWKS URL comes from our
config, never from the token itself.

Created On 6 November 2026
"""

from __future__ import annotations

import asyncio
import hashlib
import time
from typing import Any

import httpx
import jwt

from .storage import Store

ALGORITHMS = ["ES384", "RS384", "ES256", "RS256", "ES512", "RS512"]  # never "none" or hmac
JWKS_CACHE_SECONDS = 600
JWKS_STALE_SECONDS = 3600  # how long known keys are used when the issuer cannot be reached
JWKS_RETRY_SECONDS = 30  # an unknown key id must not make us call the issuer every time
LEEWAY_SECONDS = 30
MAX_LIFETIME_SECONDS = 3600


class AuthError(Exception):
    pass


class JwtVerifier:
    def __init__(self, trusted_issuers: dict[str, str], store: Store) -> None:
        self.trusted_issuers = trusted_issuers
        self.store = store
        self._jwks: dict[str, tuple[float, jwt.PyJWKSet]] = {}
        self._lock = asyncio.Lock()

    async def _key_set(self, url: str, http: httpx.AsyncClient, refresh: bool = False) -> jwt.PyJWKSet:
        async with self._lock:  # many requests at once must cause one call, not many
            cached = self._jwks.get(url)
            age = time.monotonic() - cached[0] if cached else 0
            if cached and age < (JWKS_RETRY_SECONDS if refresh else JWKS_CACHE_SECONDS):
                return cached[1]
            try:
                response = await http.get(url, headers={"Accept": "application/json"})
                response.raise_for_status()
                key_set = jwt.PyJWKSet.from_dict(response.json())
            except (httpx.HTTPError, ValueError, AttributeError, jwt.PyJWTError) as exc:
                if cached and age < JWKS_STALE_SECONDS:
                    return cached[1]
                raise AuthError("Could not load the issuer's JWKS") from exc
            self._jwks[url] = (time.monotonic(), key_set)
            return key_set

    async def _signing_key(self, url: str, kid: str | None, http: httpx.AsyncClient) -> Any:
        for refresh in (False, True):  # refetch once in case the issuer rotated keys
            keys = (await self._key_set(url, http, refresh)).keys
            if kid:
                match = next((k for k in keys if k.key_id == kid), None)
            else:
                match = keys[0] if len(keys) == 1 else None
            if match is not None:
                return match.key
        raise AuthError("No matching signing key in the issuer's JWKS")

    async def verify(self, token: str, audience: str, http: httpx.AsyncClient) -> dict[str, Any]:
        try:
            header = jwt.get_unverified_header(token)
            unverified = jwt.decode(token, options={"verify_signature": False})
        except jwt.PyJWTError as exc:
            raise AuthError("Malformed JWT") from exc
        issuer = unverified.get("iss")
        jwks_url = self.trusted_issuers.get(issuer) if isinstance(issuer, str) else None
        if not jwks_url:
            raise AuthError("Untrusted issuer")
        if header.get("alg") not in ALGORITHMS:
            raise AuthError("Unsupported signing algorithm")

        key = await self._signing_key(jwks_url, header.get("kid"), http)
        try:
            claims = jwt.decode(
                token, key, algorithms=ALGORITHMS, audience=audience, issuer=issuer, leeway=LEEWAY_SECONDS,
                options={"require": ["iss", "aud", "exp", "iat", "jti"]},
            )
        except jwt.PyJWTError as exc:
            raise AuthError(f"Invalid JWT ({type(exc).__name__})") from exc

        remaining = int(claims["exp"] - time.time()) + LEEWAY_SECONDS + 1
        if remaining > MAX_LIFETIME_SECONDS + 2 * LEEWAY_SECONDS:
            raise AuthError("JWT is valid for too long")
        used = hashlib.sha256(f"{issuer}|{claims['jti']}".encode()).hexdigest()
        if not await self.store.add(f"jti:{used}", b"1", max(remaining, 1)):
            raise AuthError("JWT already used (jti replay)")
        return claims
