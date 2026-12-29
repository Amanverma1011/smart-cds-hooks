"""SMART on FHIR app: EHR/standalone launch, OAuth callback and the patient dashboard.

Every launch gets its own view, address and cookie. Two patients open in two tabs therefore stay
apart; with one shared cookie, reloading the first tab would show the second patient.

Created On 6 November 2026
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import re
import secrets
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from . import views
from .clinical import IncompleteData
from .config import Settings
from .engine import fetch, is_safe_id, run
from .fhir import FhirReader
from .services import for_hook
from .services.base import ALLERGIES, CONDITIONS, PATIENT, Query
from .smart import SmartError, authorize_url, discover, exchange_code, pkce_pair
from .storage import Vault

logger = logging.getLogger("smartcds.app")
router = APIRouter(prefix="/app", tags=["SMART app"])
LAUNCH_TTL_SECONDS = 600
MEDICATIONS = Query("MedicationRequest?patient={{context.patientId}}&_count=100")
OBSERVATIONS = Query("Observation?patient={{context.patientId}}&_sort=-date&_count=100", newest_only=True)


def _html(request: Request, content: str, status: int = 200) -> HTMLResponse:
    ancestors = " ".join(request.app.state.settings.frame_ancestors) or "'none'"
    return HTMLResponse(content, status_code=status, headers={
        "Cache-Control": "no-store",
        "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; "
                                   f"base-uri 'none'; frame-ancestors {ancestors}",
        "Referrer-Policy": "no-referrer",
    })


def _error(request: Request, message: str, status: int) -> HTMLResponse:
    return _html(request, views.error_page(message), status)


def _set_cookie(response: Response, settings: Settings, name: str, value: str, path: str, ttl: int) -> None:
    # inside a frame of the ehr a browser only sends cookies marked samesite=none.
    response.set_cookie(name, value, httponly=True, secure=settings.secure_cookies, max_age=ttl, path=path,
                        samesite="none" if settings.frame_ancestors else "lax")


def _launch_cookie(state: str) -> str:
    return f"smart_launch_{hashlib.sha256(state.encode()).hexdigest()[:12]}"


@router.get("/launch", summary="SMART launch (EHR launch with iss+launch, or standalone with iss)")
async def launch(request: Request, iss: str, launch: str | None = None) -> Response:
    settings: Settings = request.app.state.settings
    vault: Vault = request.app.state.vault
    if not settings.fhir_server_allowed(iss):
        return _error(request, "This FHIR server is not allowed for this app.", 400)
    try:
        config = await discover(request.app.state.http, iss, https_only=settings.production)
    except SmartError as exc:
        return _error(request, str(exc), 502)

    verifier, challenge = pkce_pair()
    state, browser = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    await vault.put("launch", state, {"iss": iss.rstrip("/"), "verifier": verifier, "browser": browser,
                                      "token_endpoint": config.token_endpoint}, LAUNCH_TTL_SECONDS)
    response = RedirectResponse(authorize_url(config, settings, iss, state, challenge, launch), status_code=302)
    _set_cookie(response, settings, _launch_cookie(state), browser, "/app/callback", LAUNCH_TTL_SECONDS)
    return response


@router.get("/callback", summary="OAuth 2.0 redirect URI")
async def callback(request: Request, code: str | None = None, state: str | None = None,
                   error: str | None = None) -> Response:
    settings: Settings = request.app.state.settings
    vault: Vault = request.app.state.vault
    started = await vault.pop("launch", state) if state else None  # one-time use
    if error:
        return _error(request, f"Authorization was not granted ({error[:100]}).", 400)
    # the cookie proves that this browser started the launch, and not somebody who sent a link.
    browser = request.cookies.get(_launch_cookie(state)) if state else None
    same_browser = browser and started and hmac.compare_digest(browser.encode(), started["browser"].encode())
    if not state or not code or not started or not same_browser:
        return _error(request, "This sign-in is not valid or has expired. Please launch the app again.", 400)
    try:
        token = await exchange_code(request.app.state.http, started["token_endpoint"], settings, code,
                                    started["verifier"])
    except SmartError as exc:
        return _error(request, str(exc), 502)

    ttl = settings.session_ttl_seconds
    if isinstance(expires := token.get("expires_in"), int) and expires > 0:
        ttl = min(ttl, expires)
    view, secret = secrets.token_hex(8), secrets.token_urlsafe(32)
    session = {"iss": started["iss"], "patient": token.get("patient"), "access_token": token["access_token"],
               "token_type": token.get("token_type")}
    await vault.put("session", f"{view}.{secret}", session, ttl)
    response = RedirectResponse(f"/app/view/{view}", status_code=303)
    _set_cookie(response, settings, "smart_session", secret, f"/app/view/{view}", ttl)
    response.delete_cookie(_launch_cookie(state), path="/app/callback")
    return response


@router.get("", include_in_schema=False)
async def no_view(request: Request) -> Response:
    return _error(request, "Not signed in. Launch the app from your EHR or a SMART launcher.", 401)


def _session_key(request: Request, view: str) -> str | None:
    secret = request.cookies.get("smart_session")
    return f"{view}.{secret}" if secret and re.fullmatch(r"[0-9a-f]{16}", view) else None


@router.get("/view/{view}", summary="Patient dashboard with CDS cards")
async def dashboard(request: Request, view: str) -> Response:
    settings: Settings = request.app.state.settings
    key = _session_key(request, view)
    session: dict[str, Any] | None = await request.app.state.vault.get("session", key) if key else None
    if session is None:
        return await no_view(request)
    if not is_safe_id(session["patient"]):
        return _error(request, "No patient was selected during launch (needs launch/patient scope).", 400)

    token_type = str(session["token_type"] or "Bearer")
    token_type = "Bearer" if token_type.lower() == "bearer" else token_type
    context = {"patientId": session["patient"]}
    queries = {"patient": PATIENT, "conditions": CONDITIONS, "medications": MEDICATIONS, "allergies": ALLERGIES,
               "observations": OBSERVATIONS}
    try:
        reader = FhirReader(request.app.state.http, session["iss"], f"{token_type} {session['access_token']}")
        loaded = await asyncio.gather(*(fetch(reader, q, context) for q in queries.values()))
    except IncompleteData as exc:
        # part of a record is worse than none: a missing list looks like an empty one.
        return _error(request, f"The patient record could not be loaded completely: {exc}.", 502)
    data = dict(zip(queries, loaded, strict=True))

    # the same patient-view services an ehr would call, with the data that is already here.
    outcomes = await asyncio.gather(*(
        run(service, context, None, reader, settings.cds_deadline_seconds,
            known={k: v for k, v in data.items() if k in service.prefetch})
        for service in for_hook("patient-view")))
    cards = [card for outcome in outcomes for card in outcome.cards]
    try:
        page = views.dashboard(data["patient"][0], data["conditions"], data["medications"], data["allergies"],
                               data["observations"], cards, session["iss"], view)
    except Exception as exc:  # a record in a shape nobody expected
        logger.error("dashboard failed: %s", type(exc).__name__)
        return _error(request, "The patient record could not be displayed.", 502)
    return _html(request, page)


@router.post("/view/{view}/logout")
async def logout(request: Request, view: str) -> Response:
    if key := _session_key(request, view):
        await request.app.state.vault.pop("session", key)
    response = RedirectResponse("/", status_code=303)
    response.delete_cookie("smart_session", path=f"/app/view/{view}")
    return response
