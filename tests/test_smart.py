"""Tests of the SMART launch and dashboard.

Created On 6 November 2026
"""

import base64
import hashlib
from urllib.parse import parse_qs, urlparse

import pytest
from conftest import AUTH_BASE, FHIR_BASE
from factories import allergy, bp, condition, med, obs, patient
from fastapi.testclient import TestClient

from smartcds.app import create_app
from smartcds.config import Settings


@pytest.fixture
def app_client(servers):
    settings = Settings(public_base_url="http://testserver", smart_client_id="demo-client")
    with TestClient(create_app(settings, servers.transport), follow_redirects=False) as client:
        yield client


def launch(client, launch_token="xyz"):
    response = client.get("/app/launch", params={"iss": FHIR_BASE, "launch": launch_token})
    assert response.status_code == 302
    return parse_qs(urlparse(response.headers["location"]).query), response


def sign_in(client, params):
    """Finish the launch and return the address of the view."""
    response = client.get("/app/callback", params={"code": "c", "state": params["state"][0]})
    assert response.status_code == 303
    return response.headers["location"]


def test_launch_redirects_to_authorize_with_pkce(app_client):
    params, response = launch(app_client)
    location = response.headers["location"]
    assert location.startswith(f"{AUTH_BASE}/authorize?")
    assert params["response_type"] == ["code"]
    assert params["client_id"] == ["demo-client"]
    assert params["redirect_uri"] == ["http://testserver/app/callback"]
    assert params["aud"] == [FHIR_BASE]
    assert params["launch"] == ["xyz"]
    assert params["code_challenge_method"] == ["S256"]
    assert len(params["state"][0]) >= 32
    assert "launch/patient" in params["scope"][0]
    cookie = response.headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=lax" in cookie and "Path=/app/callback" in cookie


def test_full_launch_flow_renders_dashboard(app_client, servers):
    servers.patients["p1"] = patient(gender="female", age=78, given="Asha", family="Rao")
    servers.fhir["Condition"] = [condition("I48.0", "Atrial fibrillation"), condition("E11.9", "Type 2 diabetes")]
    servers.fhir["MedicationRequest"] = [med("Metformin 500 MG Oral Tablet")]
    servers.fhir["AllergyIntolerance"] = [allergy("Penicillin")]
    servers.fhir["Observation"] = [bp(150, 92), obs("4548-4", 8.2, "%", display="Hemoglobin A1c")]

    params, _ = launch(app_client)
    response = app_client.get("/app/callback", params={"code": "auth-code", "state": params["state"][0]})
    assert response.status_code == 303 and response.headers["location"].startswith("/app/view/")

    form = servers.token_forms[0]
    assert form["grant_type"] == ["authorization_code"]
    assert form["code"] == ["auth-code"]
    assert form["redirect_uri"] == ["http://testserver/app/callback"]
    verifier = form["code_verifier"][0]
    expected_challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    assert params["code_challenge"] == [expected_challenge]

    page = app_client.get(response.headers["location"])
    assert page.status_code == 200
    html = page.text
    assert "Asha Rao" in html
    assert "Atrial fibrillation" in html and "Metformin 500 MG Oral Tablet" in html and "Penicillin" in html
    assert "150/92 mmHg" in html
    assert "oral anticoagulation recommended" in html       # cha2ds2-vasc card
    assert "last BP" not in html or "Hypertension" in html  # no hypertension condition -> no bp card
    assert "secret-token" not in html                       # token stays server-side
    assert page.headers["cache-control"] == "no-store"
    fhir_calls = servers.fhir_requests()
    assert fhir_calls and all(r.headers["authorization"] == "Bearer secret-token" for r in fhir_calls)


def test_dashboard_escapes_fhir_data(app_client, servers):
    servers.patients["p1"] = patient(given="<script>alert(1)</script>", family="X")
    params, _ = launch(app_client)
    html = app_client.get(sign_in(app_client, params)).text
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;" in html


def test_state_mismatch_is_rejected(app_client, servers):
    launch(app_client)
    response = app_client.get("/app/callback", params={"code": "c", "state": "forged"})
    assert response.status_code == 400
    assert servers.token_forms == []


def test_state_is_single_use(app_client):
    params, _ = launch(app_client)
    state = params["state"][0]
    assert app_client.get("/app/callback", params={"code": "c", "state": state}).status_code == 303
    assert app_client.get("/app/callback", params={"code": "c", "state": state}).status_code == 400


def test_callback_without_session(servers):
    with TestClient(create_app(Settings(public_base_url="http://testserver"), servers.transport)) as client:
        assert client.get("/app/callback", params={"code": "c", "state": "s"}).status_code == 400


def test_authorization_denied(app_client):
    launch(app_client)
    response = app_client.get("/app/callback", params={"error": "access_denied", "state": "x"})
    assert response.status_code == 400
    assert "access_denied" in response.text


def test_dashboard_requires_login(app_client):
    assert app_client.get("/app").status_code == 401


def test_token_without_patient(app_client, servers):
    servers.token_response = {"access_token": "t", "token_type": "Bearer"}
    params, _ = launch(app_client)
    assert app_client.get(sign_in(app_client, params)).status_code == 400


def test_disallowed_iss(servers):
    settings = Settings(public_base_url="http://testserver", allowed_fhir_servers=("https://other.test/fhir",))
    with TestClient(create_app(settings, servers.transport), follow_redirects=False) as client:
        assert client.get("/app/launch", params={"iss": FHIR_BASE}).status_code == 400
    assert servers.requests == []


def test_server_without_s256_is_rejected(app_client, servers):
    servers.smart_config["code_challenge_methods_supported"] = ["plain"]
    assert app_client.get("/app/launch", params={"iss": FHIR_BASE}).status_code == 502


def test_logout_clears_session(app_client):
    params, _ = launch(app_client)
    view = sign_in(app_client, params)
    cookie = app_client.cookies.get("smart_session")
    assert app_client.post(f"{view}/logout").status_code == 303
    assert app_client.get(view, headers={"cookie": f"smart_session={cookie}"}).status_code == 401  # gone on the server


def test_home_and_health(app_client):
    assert "cds-services" in app_client.get("/").text
    assert app_client.get("/health").json()["status"] == "ok"


def test_two_patients_in_two_tabs_stay_apart(app_client, servers):
    views = {}
    for pid, name in (("p1", "Asha"), ("p2", "Bala")):
        servers.patients[pid] = patient(pid, given=name)
        servers.token_response = {"access_token": f"t-{pid}", "token_type": "Bearer", "patient": pid}
        params, _ = launch(app_client)
        views[name] = sign_in(app_client, params)
    for name, other in (("Asha", "Bala"), ("Bala", "Asha")):
        html = app_client.get(views[name]).text
        assert name in html and other not in html


def test_two_launches_at_once_both_finish(app_client):
    first, _ = launch(app_client)
    second, _ = launch(app_client)
    assert sign_in(app_client, first) != sign_in(app_client, second)


def test_callback_link_from_another_browser_is_rejected(app_client, servers):
    params, _ = launch(app_client)
    app_client.cookies.clear()
    response = app_client.get("/app/callback", params={"code": "c", "state": params["state"][0]})
    assert response.status_code == 400
    assert servers.token_forms == []


def test_session_ends_with_the_token(app_client, servers):
    servers.token_response["expires_in"] = 120
    params, _ = launch(app_client)
    response = app_client.get("/app/callback", params={"code": "c", "state": params["state"][0]})
    assert "Max-Age=120" in response.headers["set-cookie"]


def test_incomplete_record_is_not_shown(app_client, servers):
    params, _ = launch(app_client)
    view = sign_in(app_client, params)
    servers.fail_fhir_with = 500
    page = app_client.get(view)
    assert page.status_code == 502
    assert "could not be loaded completely" in page.text


def test_framing_only_where_allowed(servers):
    base = {"public_base_url": "https://testserver"}
    for extra, csp, cookie in (({}, "frame-ancestors 'none'", "SameSite=lax"),
                               ({"frame_ancestors": ("https://ehr.test",)}, "frame-ancestors https://ehr.test",
                                "SameSite=none")):
        with TestClient(create_app(Settings(**base, **extra), servers.transport), follow_redirects=False,
                        base_url="https://testserver") as client:
            assert csp in client.get("/app").headers["content-security-policy"]
            _, response = launch(client)
            assert cookie in response.headers["set-cookie"] and "Secure" in response.headers["set-cookie"]


def test_server_that_does_not_announce_pkce_is_rejected(app_client, servers):
    del servers.smart_config["code_challenge_methods_supported"]
    assert app_client.get("/app/launch", params={"iss": FHIR_BASE}).status_code == 502
