"""SMART on FHIR app: EHR/standalone launch, OAuth callback and the patient dashboard."""

from __future__ import annotations

import asyncio
import hmac
import logging
import re
import secrets

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from . import views
from .config import Settings
from .fhir import FhirError, FhirReader
from .services import EvaluationContext, for_hook
from .smart import SessionStore, SmartError, authorize_url, discover, exchange_code, pkce_pair

logger = logging.getLogger("smartcds.app")
router = APIRouter(prefix="/app", tags=["SMART app"])
COOKIE = "smart_session"
_SAFE_ID = re.compile(r"^[A-Za-z0-9\-.]{1,64}$")


def _html(content: str, status: int = 200) -> HTMLResponse:
    return HTMLResponse(content, status_code=status, headers={
        "Cache-Control": "no-store",
        "Content-Security-Policy": "default-src 'self'; style-src 'unsafe-inline'; frame-ancestors *",
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
    })


def _store(request: Request) -> SessionStore:
    return request.app.state.sessions


@router.get("/launch", summary="SMART launch (EHR launch with iss+launch, or standalone with iss)")
async def launch(request: Request, iss: str, launch: str | None = None) -> Response:
    settings: Settings = request.app.state.settings
    if not settings.fhir_server_allowed(iss):
        return _html(views.error_page("This FHIR server is not allowed for this app."), 400)
    try:
        config = await discover(request.app.state.http, iss)
    except SmartError as exc:
        return _html(views.error_page(str(exc)), 502)

    verifier, challenge = pkce_pair()
    state = secrets.token_urlsafe(32)
    session_id, session = _store(request).create()
    session.data.update(iss=iss.rstrip("/"), state=state, verifier=verifier, token_endpoint=config.token_endpoint)

    response = RedirectResponse(authorize_url(config, settings, iss, state, challenge, launch), status_code=302)
    response.set_cookie(COOKIE, session_id, httponly=True, samesite="lax", secure=settings.secure_cookies,
                        max_age=settings.session_ttl_seconds, path="/app")
    return response


@router.get("/callback", summary="OAuth 2.0 redirect URI")
async def callback(request: Request, code: str | None = None, state: str | None = None,
                   error: str | None = None) -> Response:
    session = _store(request).get(request.cookies.get(COOKIE))
    if session is None:
        return _html(views.error_page("Your session expired. Please launch the app again."), 400)
    expected = session.data.pop("state", None)
    verifier = session.data.pop("verifier", None)  # one-time use
    if error:
        return _html(views.error_page(f"Authorization was not granted ({error})."), 400)
    if not code or not state or not expected or not hmac.compare_digest(state, expected):
        return _html(views.error_page("Invalid OAuth state. Please launch the app again."), 400)
    try:
        token = await exchange_code(request.app.state.http, session.data["token_endpoint"],
                                    request.app.state.settings, code, verifier)
    except SmartError as exc:
        return _html(views.error_page(str(exc)), 502)
    session.data["token"] = token
    return RedirectResponse("/app", status_code=303)


@router.get("", summary="Patient dashboard with CDS cards")
async def dashboard(request: Request) -> Response:
    session = _store(request).get(request.cookies.get(COOKIE))
    token = session.data.get("token") if session else None
    if not token:
        return _html(views.error_page("Not signed in. Launch the app from your EHR or a SMART launcher."), 401)
    patient_id = token.get("patient")
    if not isinstance(patient_id, str) or not _SAFE_ID.match(patient_id):
        return _html(views.error_page("No patient was selected during launch (needs launch/patient scope)."), 400)

    token_type = str(token.get("token_type") or "Bearer")
    token_type = "Bearer" if token_type.lower() == "bearer" else token_type
    iss = session.data["iss"]
    reader = FhirReader(request.app.state.http, iss, f"{token_type} {token['access_token']}")
    try:
        patient, conditions, medications, allergies, observations = await asyncio.gather(
            reader.read(f"Patient/{patient_id}"),
            reader.search(f"Condition?patient={patient_id}&_count=100"),
            reader.search(f"MedicationRequest?patient={patient_id}&_count=100"),
            reader.search(f"AllergyIntolerance?patient={patient_id}&_count=100"),
            reader.search(f"Observation?patient={patient_id}&_sort=-date&_count=100"),
        )
    except FhirError as exc:
        return _html(views.error_page(str(exc)), 502)
    if not patient:
        return _html(views.error_page("Patient not found on the FHIR server."), 404)

    # Run the same patient-view CDS services an EHR would call, with the data we already fetched.
    data = {"patient": [patient], "conditions": conditions, "medications": medications,
            "observations": observations, "allergies": allergies}
    context = {"patientId": patient_id}
    cards = [card for service in for_hook("patient-view")
             for card in service.evaluate(EvaluationContext("patient-view", context, data))]
    return _html(views.dashboard(patient, conditions, medications, allergies, observations, cards, iss))


@router.get("/logout")
async def logout(request: Request) -> Response:
    _store(request).delete(request.cookies.get(COOKIE))
    response = RedirectResponse("/", status_code=303)
    response.delete_cookie(COOKIE, path="/app")
    return response
