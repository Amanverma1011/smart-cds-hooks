"""Tests of the CDS Hooks endpoints.

Created On 6 November 2026
"""

import pytest
from conftest import FHIR_BASE
from factories import allergy, bundle, condition, med, patient
from fastapi.testclient import TestClient

from smartcds.app import create_app
from smartcds.config import Settings
from smartcds.engine import TemplateError, render_template
from smartcds.feedback import report


def client(servers, **settings):
    return TestClient(create_app(Settings(public_base_url="http://testserver", **settings), servers.transport))


def hook_body(hook="patient-view", context=None, prefetch=None, **extra):
    body = {"hook": hook, "hookInstance": "d1577c69-dfbe-44ad-ba6d-3e05e953b2ea",
            "context": context or {"userId": "Practitioner/u1", "patientId": "p1"}, **extra}
    if prefetch is not None:
        body["prefetch"] = prefetch
    return body


def test_discovery_lists_services_with_prefetch(servers):
    with client(servers) as c:
        services = {s["id"]: s for s in c.get("/cds-services").json()["services"]}
    assert set(services) == {"cha2ds2-vasc", "care-gaps", "drug-allergy-check", "renal-dosing-check"}
    assert services["cha2ds2-vasc"]["hook"] == "patient-view"
    assert services["drug-allergy-check"]["hook"] == "order-sign"
    assert services["cha2ds2-vasc"]["prefetch"]["patient"] == "Patient/{{context.patientId}}"


def test_invoke_with_prefetch(servers):
    prefetch = {"patient": patient(gender="female", age=80),
                "conditions": bundle(condition("I48.0"), condition("I10")),
                "medications": bundle()}
    with client(servers) as c:
        response = c.post("/cds-services/cha2ds2-vasc", json=hook_body(prefetch=prefetch))
    assert response.status_code == 200
    (card,) = response.json()["cards"]
    assert card["indicator"] == "warning"
    assert servers.fhir_requests() == []  # nothing fetched when everything was prefetched


def test_missing_prefetch_is_fetched_with_the_ehr_token(servers):
    servers.patients["p1"] = patient(gender="male", age=80)
    servers.fhir["Condition"] = [condition("I48.0")]
    servers.fhir["MedicationRequest"] = []
    body = hook_body(fhirServer=FHIR_BASE, fhirAuthorization={"access_token": "abc", "token_type": "Bearer",
                                                              "expires_in": 300, "scope": "patient/*.read",
                                                              "subject": "cds-service"},
                     prefetch={"patient": None})
    with client(servers) as c:
        response = c.post("/cds-services/cha2ds2-vasc", json=body)
    assert response.status_code == 200
    assert response.json()["cards"][0]["summary"].startswith("CHA2DS2-VASc 2")
    requests = servers.fhir_requests()
    assert {r.url.path.split("/")[-1] for r in requests} == {"p1", "Condition", "MedicationRequest"}
    assert all(r.headers["authorization"] == "Bearer abc" for r in requests)
    assert any(r.url.params.get("patient") == "p1" for r in requests)


def test_order_sign_end_to_end(servers):
    body = hook_body(
        hook="order-sign",
        context={"userId": "Practitioner/u1", "patientId": "p1",
                 "draftOrders": bundle(med("Amoxicillin 875 MG", status="draft", rid="mr9"))},
        prefetch={"allergies": bundle(allergy("Penicillin", reaction="Anaphylaxis"))},
    )
    with client(servers) as c:
        (card,) = c.post("/cds-services/drug-allergy-check", json=body).json()["cards"]
    assert card["indicator"] == "critical"
    assert card["suggestions"][0]["actions"][0]["resourceId"] == ["MedicationRequest/mr9"]


def test_412_when_prefetch_missing_and_no_fhir_server(servers):
    with client(servers) as c:
        response = c.post("/cds-services/care-gaps", json=hook_body(prefetch={}))
    assert response.status_code == 412


def test_wrong_hook_and_unknown_service(servers):
    with client(servers) as c:
        assert c.post("/cds-services/cha2ds2-vasc", json=hook_body(hook="order-sign")).status_code == 400
        assert c.post("/cds-services/nope", json=hook_body()).status_code == 404
        assert c.post("/cds-services/care-gaps", json={"hook": "patient-view"}).status_code == 422


def test_fhir_authorization_requires_server(servers):
    body = hook_body(fhirAuthorization={"access_token": "x"})
    with client(servers) as c:
        assert c.post("/cds-services/care-gaps", json=body).status_code == 400


def test_fhir_server_allowlist(servers):
    body = hook_body(fhirServer="https://evil.test/fhir")
    with client(servers, allowed_fhir_servers=(FHIR_BASE,)) as c:
        response = c.post("/cds-services/care-gaps", json=body)
    assert response.status_code == 400
    assert servers.requests == []


def test_fhir_server_error_is_shown_to_the_clinician(servers):
    servers.fail_fhir_with = 500
    with client(servers) as c:
        response = c.post("/cds-services/care-gaps", json=hook_body(fhirServer=FHIR_BASE))
    assert response.status_code == 200
    assert "not completed" in response.json()["cards"][0]["summary"]


def test_malicious_context_id_is_rejected(servers):
    body = hook_body(context={"patientId": "p1&_include=*"}, fhirServer=FHIR_BASE)
    with client(servers) as c:
        assert c.post("/cds-services/care-gaps", json=body).status_code == 400
    assert servers.fhir_requests() == []


def test_feedback(servers):
    feedback = {"feedback": [{"card": "abc", "outcome": "overridden", "outcomeTimestamp": "2026-11-06T10:00:00Z",
                              "overrideReason": {"reason": {"code": "benefit-outweighs-risk"}}}]}
    with client(servers) as c:
        assert c.post("/cds-services/drug-allergy-check/feedback", json=feedback).status_code == 200
        assert c.post("/cds-services/drug-allergy-check/feedback", json={"feedback": []}).status_code == 422
        assert c.post("/cds-services/drug-allergy-check/feedback", json=feedback).status_code == 200  # sent again
        assert report(c.app.state.database) == [{"service": "drug-allergy-check", "total": 1, "overridden": 1}]


def test_cors_preflight(servers):
    with client(servers) as c:
        response = c.options("/cds-services/care-gaps", headers={
            "Origin": "https://sandbox.example", "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization,content-type"})
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "*"


@pytest.mark.parametrize(("template", "context", "expected"), [
    ("Patient/{{context.patientId}}", {"patientId": "p1"}, "Patient/p1"),
    ("Practitioner/{{userPractitionerId}}", {"userId": "Practitioner/u-9"}, "Practitioner/u-9"),
    ("Encounter/{{ context.encounterId }}", {"encounterId": "e.1"}, "Encounter/e.1"),
])
def test_render_template(template, context, expected):
    assert render_template(template, context) == expected


@pytest.mark.parametrize(("template", "context"), [
    ("Patient/{{context.patientId}}", {}),
    ("Patient/{{context.patientId}}", {"patientId": "a/../b"}),
    ("Practitioner/{{userPractitionerId}}", {"userId": "Patient/u1"}),
    ("X/{{somethingElse}}", {}),
])
def test_render_template_rejects(template, context):
    with pytest.raises(TemplateError):
        render_template(template, context)
