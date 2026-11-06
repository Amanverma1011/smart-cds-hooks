"""Verify the JWT that CDS Hooks clients (EHRs) send in the Authorization header.

Follows the CDS Hooks security model: the EHR signs a short-lived JWT with its private key, the
service checks the signature against the issuer's published JWKS, plus aud, exp, iat and jti.
Only issuers configured in CDS_TRUSTED_ISSUERS are accepted, and their JWKS URL comes from our
config, never from the token itself.
"""

from __future__ import annotations

import time
from typing import Any

import httpx
import jwt

ALGORITHMS = ["ES384", "RS384", "ES256", "RS256", "ES512", "RS512"]  # never "none" or HMAC
JWKS_CACHE_SECONDS = 600
LEEWAY_SECONDS = 30


class AuthError(Exception):
    pass


class JwtVerifier:
    def __init__(self, trusted_issuers: dict[str, str]) -> None:
        self.trusted_issuers = trusted_issuers
        self._jwks: dict[str, tuple[float, jwt.PyJWKSet]] = {}
        self._seen_jti: dict[str, float] = {}

    async def _key_set(self, url: str, http: httpx.AsyncClient, refresh: bool = False) -> jwt.PyJWKSet:
        cached = self._jwks.get(url)
        if cached and not refresh and time.monotonic() - cached[0] < JWKS_CACHE_SECONDS:
            return cached[1]
        try:
            response = await http.get(url, headers={"Accept": "application/json"})
            response.raise_for_status()
            key_set = jwt.PyJWKSet.from_dict(response.json())
        except (httpx.HTTPError, ValueError, jwt.PyJWTError) as exc:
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

        now = time.time()
        self._seen_jti = {j: exp for j, exp in self._seen_jti.items() if exp > now}
        replay_key = f"{issuer}|{claims['jti']}"
        if replay_key in self._seen_jti:
            raise AuthError("JWT already used (jti replay)")
        self._seen_jti[replay_key] = float(claims["exp"]) + LEEWAY_SECONDS
        return claims
