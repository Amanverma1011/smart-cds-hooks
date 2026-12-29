"""SMART App Launch (OAuth 2.0 authorization code flow with PKCE).

Created On 6 November 2026
"""

from __future__ import annotations

import base64
import hashlib
import secrets
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

import httpx

from .config import Settings


class SmartError(Exception):
    pass


@dataclass(frozen=True)
class SmartConfiguration:
    authorization_endpoint: str
    token_endpoint: str
    code_challenge_methods: tuple[str, ...]


def _endpoint(value: Any, https_only: bool) -> str:
    schemes = ("https://",) if https_only else ("http://", "https://")
    if not isinstance(value, str) or not value.startswith(schemes):
        raise SmartError("SMART configuration has an invalid endpoint")
    return value


async def discover(http: httpx.AsyncClient, iss: str, https_only: bool) -> SmartConfiguration:
    """Read {iss}/.well-known/smart-configuration."""
    url = f"{iss.rstrip('/')}/.well-known/smart-configuration"
    try:
        response = await http.get(url, headers={"Accept": "application/json"})
        response.raise_for_status()
        data = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise SmartError("Could not read the FHIR server's SMART configuration") from exc
    if not isinstance(data, dict):
        raise SmartError("The FHIR server's SMART configuration is not valid")
    methods = tuple(data.get("code_challenge_methods_supported") or ())
    if "S256" not in methods:
        raise SmartError("Authorization server does not support PKCE S256")
    return SmartConfiguration(
        authorization_endpoint=_endpoint(data.get("authorization_endpoint"), https_only),
        token_endpoint=_endpoint(data.get("token_endpoint"), https_only),
        code_challenge_methods=methods,
    )


def pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def authorize_url(config: SmartConfiguration, settings: Settings, iss: str, state: str, challenge: str,
                  launch: str | None) -> str:
    params = {
        "response_type": "code",
        "client_id": settings.smart_client_id,
        "redirect_uri": settings.redirect_uri,
        "scope": settings.smart_scopes,
        "state": state,
        "aud": iss,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    if launch:
        params["launch"] = launch
    separator = "&" if "?" in config.authorization_endpoint else "?"
    return f"{config.authorization_endpoint}{separator}{urlencode(params)}"


async def exchange_code(http: httpx.AsyncClient, token_endpoint: str, settings: Settings, code: str,
                        verifier: str) -> dict[str, Any]:
    form = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": settings.redirect_uri,
        "client_id": settings.smart_client_id,
        "code_verifier": verifier,
    }
    secret = settings.smart_client_secret
    auth = httpx.BasicAuth(settings.smart_client_id, secret) if secret else httpx.Auth()
    try:
        response = await http.post(token_endpoint, data=form, auth=auth, headers={"Accept": "application/json"})
    except httpx.HTTPError as exc:
        raise SmartError("Token endpoint unreachable") from exc
    if response.status_code >= 400:
        raise SmartError(f"Token request failed (HTTP {response.status_code})")
    try:
        token = response.json()
    except ValueError as exc:
        raise SmartError("Token endpoint returned invalid JSON") from exc
    if not isinstance(token, dict) or not token.get("access_token"):
        raise SmartError("Token response has no access_token")
    return token
