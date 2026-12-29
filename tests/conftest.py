"""Shared fixtures and helpers for the tests.

Created On 6 November 2026
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from factories import bundle

FHIR_BASE = "https://fhir.test/r4"
AUTH_BASE = "https://auth.test"


class FakeServers:
    """One mock transport playing the FHIR server, the SMART auth server and an EHR's JWKS endpoint."""

    def __init__(self) -> None:
        self.fhir: dict[str, list[dict[str, Any]]] = {}  # resource type -> resources
        self.patients: dict[str, dict[str, Any]] = {}
        self.requests: list[httpx.Request] = []
        self.token_forms: list[dict[str, list[str]]] = []
        self.token_response: dict[str, Any] = {"access_token": "secret-token", "token_type": "bearer",
                                               "patient": "p1", "scope": "launch/patient patient/*.read"}
        self.smart_config: dict[str, Any] = {
            "authorization_endpoint": f"{AUTH_BASE}/authorize",
            "token_endpoint": f"{AUTH_BASE}/token",
            "code_challenge_methods_supported": ["S256"],
        }
        self.jwks: dict[str, Any] = {"keys": []}
        self.fail_fhir_with: int | None = None

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        url = str(request.url)
        if url == f"{FHIR_BASE}/.well-known/smart-configuration":
            return httpx.Response(200, json=self.smart_config)
        if url == f"{AUTH_BASE}/token":
            self.token_forms.append(parse_qs(request.content.decode()))
            return httpx.Response(200, json=self.token_response)
        if url == "https://ehr.test/jwks.json":
            return httpx.Response(200, json=self.jwks)
        if url.startswith(FHIR_BASE + "/"):
            if self.fail_fhir_with:
                return httpx.Response(self.fail_fhir_with)
            parsed = urlparse(url)
            path = parsed.path.removeprefix(urlparse(FHIR_BASE).path + "/")
            if path.startswith("Patient/"):
                found = self.patients.get(path.split("/", 1)[1])
                return httpx.Response(200, json=found) if found else httpx.Response(404)
            return httpx.Response(200, json=bundle(*self.fhir.get(path, [])))
        return httpx.Response(404, json={"error": f"unexpected URL {url}"})

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handler)

    def fhir_requests(self) -> list[httpx.Request]:
        return [r for r in self.requests if str(r.url).startswith(FHIR_BASE + "/") and "well-known" not in str(r.url)]


@pytest.fixture
def servers() -> FakeServers:
    return FakeServers()


@pytest.fixture
def as_json() -> Callable[[httpx.Response], Any]:
    return lambda response: json.loads(response.content)
