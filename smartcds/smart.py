"""SMART App Launch (OAuth 2.0 authorization code flow with PKCE)."""

from __future__ import annotations

import base64
import hashlib
import secrets
import time
from dataclasses import dataclass, field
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


def _http_url(value: Any) -> str:
    if not isinstance(value, str) or not value.startswith(("http://", "https://")):
        raise SmartError("SMART configuration has an invalid endpoint")
    return value


async def discover(http: httpx.AsyncClient, iss: str) -> SmartConfiguration:
    """Read {iss}/.well-known/smart-configuration."""
    url = f"{iss.rstrip('/')}/.well-known/smart-configuration"
    try:
        response = await http.get(url, headers={"Accept": "application/json"})
        response.raise_for_status()
        data = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise SmartError("Could not read the FHIR server's SMART configuration") from exc
    methods = tuple(data.get("code_challenge_methods_supported") or ())
    if methods and "S256" not in methods:
        raise SmartError("Authorization server does not support PKCE S256")
    return SmartConfiguration(
        authorization_endpoint=_http_url(data.get("authorization_endpoint")),
        token_endpoint=_http_url(data.get("token_endpoint")),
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
    auth = (settings.smart_client_id, settings.smart_client_secret) if settings.smart_client_secret else None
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


# ----------------------------------------------------------------------------- sessions


@dataclass
class Session:
    created: float = field(default_factory=time.monotonic)
    data: dict[str, Any] = field(default_factory=dict)


class SessionStore:
    """Server-side sessions keyed by a random cookie. Tokens never reach the browser.

    In-memory for this demo; use Redis or a database when running more than one instance.
    """

    def __init__(self, ttl_seconds: int, max_sessions: int = 10_000) -> None:
        self.ttl = ttl_seconds
        self.max_sessions = max_sessions
        self._sessions: dict[str, Session] = {}

    def _prune(self) -> None:
        now = time.monotonic()
        self._sessions = {k: s for k, s in self._sessions.items() if now - s.created < self.ttl}
        while len(self._sessions) >= self.max_sessions:
            self._sessions.pop(next(iter(self._sessions)))

    def create(self) -> tuple[str, Session]:
        self._prune()
        session_id = secrets.token_urlsafe(32)
        session = Session()
        self._sessions[session_id] = session
        return session_id, session

    def get(self, session_id: str | None) -> Session | None:
        session = self._sessions.get(session_id or "")
        if session and time.monotonic() - session.created < self.ttl:
            return session
        if session_id:
            self._sessions.pop(session_id, None)
        return None

    def delete(self, session_id: str | None) -> None:
        self._sessions.pop(session_id or "", None)
