"""CDS Hooks 2.0 endpoints: discovery, service invocation and feedback."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from .config import Settings
from .engine import PrefetchUnavailable, TemplateError, gather_data
from .fhir import FhirError, FhirReader
from .security import AuthError, JwtVerifier
from .services import SERVICES, EvaluationContext

logger = logging.getLogger("smartcds.cds")
router = APIRouter(tags=["CDS Hooks"])


class FhirAuthorization(BaseModel):
    access_token: str
    token_type: str = "Bearer"
    expires_in: int | None = None
    scope: str | None = None
    subject: str | None = None


class HookRequest(BaseModel):
    model_config = ConfigDict(extra="allow")
    hook: str
    hookInstance: str = Field(min_length=1)
    context: dict[str, Any]
    fhirServer: str | None = None
    fhirAuthorization: FhirAuthorization | None = None
    prefetch: dict[str, Any] | None = None


class FeedbackRequest(BaseModel):
    feedback: list[dict[str, Any]] = Field(min_length=1)


def _error(status: int, message: str) -> JSONResponse:
    return JSONResponse({"error": message}, status_code=status)


async def _authenticate(request: Request) -> JSONResponse | None:
    settings: Settings = request.app.state.settings
    if not settings.cds_require_jwt:
        return None
    header = request.headers.get("authorization", "")
    if not header.lower().startswith("bearer "):
        return JSONResponse({"error": "Missing bearer JWT"}, status_code=401,
                            headers={"WWW-Authenticate": "Bearer"})
    audience = f"{settings.public_base_url}{request.url.path}"
    verifier: JwtVerifier = request.app.state.jwt_verifier
    try:
        await verifier.verify(header[7:].strip(), audience, request.app.state.http)
    except AuthError as exc:
        return JSONResponse({"error": str(exc)}, status_code=401,
                            headers={"WWW-Authenticate": 'Bearer error="invalid_token"'})
    return None


@router.get("/cds-services", summary="CDS Hooks discovery")
async def discovery() -> dict[str, Any]:
    return {"services": [service.definition() for service in SERVICES.values()]}


@router.post("/cds-services/{service_id}", summary="Invoke a CDS service")
async def invoke(service_id: str, body: HookRequest, request: Request) -> JSONResponse:
    service = SERVICES.get(service_id)
    if service is None:
        return _error(404, f"Unknown CDS service '{service_id}'")
    if (denied := await _authenticate(request)) is not None:
        return denied
    if body.hook != service.hook:
        return _error(400, f"Service '{service_id}' handles '{service.hook}', not '{body.hook}'")
    if body.fhirAuthorization and not body.fhirServer:
        return _error(400, "fhirAuthorization requires fhirServer")

    settings: Settings = request.app.state.settings
    reader = None
    if body.fhirServer:
        if not settings.fhir_server_allowed(body.fhirServer):
            return _error(400, "fhirServer is not in ALLOWED_FHIR_SERVERS")
        auth = body.fhirAuthorization
        token_type = "Bearer" if not auth or auth.token_type.lower() == "bearer" else auth.token_type
        reader = FhirReader(request.app.state.http, body.fhirServer,
                            f"{token_type} {auth.access_token}" if auth else None)

    try:
        data = await gather_data(service, body.context, body.prefetch, reader)
    except PrefetchUnavailable as exc:
        return _error(412, f"Prefetch '{exc}' missing and no fhirServer to fetch it from")
    except TemplateError as exc:
        return _error(400, str(exc))
    except FhirError as exc:
        logger.warning("fhir fetch failed service=%s hookInstance=%s: %s", service_id, body.hookInstance, exc)
        return _error(502, str(exc))

    cards = service.evaluate(EvaluationContext(hook=body.hook, context=body.context, data=data))
    metrics = request.app.state.metrics
    metrics[f"invocations.{service_id}"] += 1
    for c in cards:
        metrics[f"cards.{c['indicator']}"] += 1
    logger.info("service=%s hookInstance=%s cards=%d", service_id, body.hookInstance, len(cards))
    return JSONResponse({"cards": cards})


@router.post("/cds-services/{service_id}/feedback", summary="Receive card feedback (accepted/overridden)")
async def feedback(service_id: str, body: FeedbackRequest, request: Request) -> JSONResponse:
    if service_id not in SERVICES:
        return _error(404, f"Unknown CDS service '{service_id}'")
    if (denied := await _authenticate(request)) is not None:
        return denied
    received = datetime.now(UTC).isoformat(timespec="seconds")
    store: list[dict[str, Any]] = request.app.state.feedback
    for item in body.feedback:
        store.append({"service": service_id, "received": received, **item})
        request.app.state.metrics[f"feedback.{item.get('outcome', 'unknown')}"] += 1
    del store[:-1000]  # keep the newest 1000 in memory
    return JSONResponse({}, status_code=200)
