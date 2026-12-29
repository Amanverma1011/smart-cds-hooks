"""CDS Hooks 2.0 endpoints: discovery, service invocation and feedback.

Created On 6 November 2026
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import SQLAlchemyError

from . import feedback as feedback_store
from .config import Settings
from .engine import PrefetchUnavailable, TemplateError, run
from .fhir import FhirError, FhirReader
from .observability import AUTH_FAILURES, CARDS, CHECKS, FEEDBACK
from .security import AuthError, JwtVerifier
from .services import SERVICES

logger = logging.getLogger("smartcds.cds")
router = APIRouter(tags=["CDS Hooks"])


class FhirAuthorization(BaseModel):
    access_token: str = Field(repr=False)
    token_type: str = "Bearer"
    expires_in: int | None = None
    scope: str | None = None
    subject: str | None = None


class HookRequest(BaseModel):
    model_config = ConfigDict(extra="allow")
    hook: str
    hookInstance: str = Field(min_length=1, max_length=200)
    context: dict[str, Any]
    fhirServer: str | None = None
    fhirAuthorization: FhirAuthorization | None = None
    prefetch: dict[str, Any] | None = None


class FeedbackRequest(BaseModel):
    feedback: list[feedback_store.FeedbackItem] = Field(min_length=1, max_length=100)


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
        AUTH_FAILURES.inc()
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
        try:
            reader = FhirReader(request.app.state.http, body.fhirServer,
                                f"{token_type} {auth.access_token}" if auth else None)
        except FhirError as exc:
            return _error(400, str(exc))

    try:
        outcome = await run(service, body.context, body.prefetch, reader, settings.cds_deadline_seconds)
    except PrefetchUnavailable as exc:
        return _error(412, f"Prefetch '{exc}' missing and no fhirServer to fetch it from")
    except TemplateError as exc:
        return _error(400, str(exc))
    CHECKS.labels(service_id, "not_completed" if outcome.problem else "completed").inc()
    for card in outcome.cards:
        CARDS.labels(service_id, card["indicator"]).inc()
    return JSONResponse({"cards": outcome.cards})


@router.post("/cds-services/{service_id}/feedback", summary="Receive card feedback (accepted/overridden)")
async def feedback(service_id: str, body: FeedbackRequest, request: Request) -> JSONResponse:
    if service_id not in SERVICES:
        return _error(404, f"Unknown CDS service '{service_id}'")
    if (denied := await _authenticate(request)) is not None:
        return denied
    try:
        await run_in_threadpool(feedback_store.record, request.app.state.database, service_id, body.feedback)
    except SQLAlchemyError as exc:
        logger.error("feedback was not stored: %s", type(exc).__name__)
        return _error(503, "Feedback could not be stored, please send it again")
    for item in body.feedback:
        FEEDBACK.labels(service_id, item.outcome).inc()
    return JSONResponse({}, status_code=200)
