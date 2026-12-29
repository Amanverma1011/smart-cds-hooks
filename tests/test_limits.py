"""Limits, logs, metrics, and the separation of layers.

Created On 29 December 2026
"""


import ast
import asyncio
import json
import logging
import re
from pathlib import Path

import httpx
from conftest import FHIR_BASE
from factories import allergy, bundle, med
from fastapi.testclient import TestClient
from test_jwt import BODY
from test_smart import launch

from smartcds.app import create_app
from smartcds.config import Settings
from smartcds.observability import JsonFormatter

# ------------------------------------------------------------------ limits, logs, metrics

def test_too_large_request(servers):
    with TestClient(create_app(Settings(max_body_bytes=1000), servers.transport)) as client:
        huge = json.dumps({**BODY, "extra": "x" * 2000}).encode()
        assert client.post("/cds-services/care-gaps", content=huge).status_code == 413
        assert client.post("/cds-services/care-gaps", content=iter([huge[:900], huge[900:]])).status_code == 413


def test_slow_fhir_server_is_reported_in_time():
    async def slow(_):
        await asyncio.sleep(5)
        return httpx.Response(200, json=bundle())
    app = create_app(Settings(cds_deadline_seconds=0.2), httpx.MockTransport(slow))
    body = {"hook": "order-sign", "hookInstance": "h", "fhirServer": FHIR_BASE,
            "context": {"patientId": "p1", "draftOrders": bundle(med("Amoxicillin", status="draft"))}}
    with TestClient(app) as client:
        response = client.post("/cds-services/drug-allergy-check", json=body)
        assert response.elapsed.total_seconds() < 2
        assert "not completed" in response.json()["cards"][0]["summary"]
        # an order the kidney check has no opinion on causes no call and no warning.
        assert client.post("/cds-services/renal-dosing-check", json=body).json() == {"cards": []}


def test_invalid_request_does_not_echo_values(servers):
    with TestClient(create_app(Settings(), servers.transport)) as client:
        response = client.post("/cds-services/care-gaps", json={"hook": "patient-view", "context": "Asha Rao"})
    assert response.status_code == 422 and "Asha" not in response.text


def test_token_with_a_line_break_is_rejected(servers):
    body = {**BODY, "fhirServer": FHIR_BASE, "fhirAuthorization": {"access_token": "a\r\nX-Evil: 1"}}
    with TestClient(create_app(Settings(), servers.transport)) as client:
        assert client.post("/cds-services/cha2ds2-vasc", json=body).status_code == 400


def test_logs_have_no_login_secrets_and_no_exception_text(servers, caplog):
    caplog.set_level(logging.DEBUG)
    with TestClient(create_app(Settings(public_base_url="http://testserver"), servers.transport),
                    follow_redirects=False) as client:
        params, _ = launch(client, "launch-secret")
        client.get("/app/callback", params={"code": "code-secret", "state": params["state"][0]})
    logged = "\n".join(r.getMessage() for r in caplog.records if r.name.startswith("smartcds"))
    assert "/app/callback" in logged
    assert not [s for s in ("launch-secret", "code-secret", params["state"][0], "secret-token") if s in logged]
    try:
        raise ValueError("Asha Rao")
    except ValueError as error:
        record = logging.LogRecord("x", logging.ERROR, "", 0, "failed", (), (ValueError, error, error.__traceback__))
    entry = json.loads(JsonFormatter().format(record))
    assert entry["exception"] == "ValueError" and "Asha" not in json.dumps(entry)


def test_metrics_and_request_id(servers):
    from prometheus_client import REGISTRY

    def count():
        labels = {"service": "drug-allergy-check", "result": "completed"}
        return REGISTRY.get_sample_value("smartcds_checks_total", labels) or 0
    before = count()
    body = {"hook": "order-sign", "hookInstance": "h", "prefetch": {"allergies": bundle(allergy("Penicillin"))},
            "context": {"patientId": "p1", "draftOrders": bundle(med("Amoxicillin", status="draft"))}}
    with TestClient(create_app(Settings(), servers.transport)) as client:
        response = client.post("/cds-services/drug-allergy-check", json=body, headers={"X-Request-Id": "abc-12345"})
        assert client.get("/metrics").status_code == 404  # only on the separate metrics port
        replaced = client.get("/livez", headers={"X-Request-Id": "a\tb"}).headers["x-request-id"]
        assert re.fullmatch("[0-9a-f]{32}", replaced)
    assert response.headers["x-request-id"] == "abc-12345"
    assert count() == before + 1


# ------------------------------------------------------------------ architecture

def test_clinical_rules_do_not_know_about_the_network_or_storage():
    """The rules stay pure functions: data in, cards out."""
    package = Path(__file__).parent.parent / "smartcds"
    services = list((package / "services").glob("*.py"))
    shared = ["cards", "clinical", "terminology"]
    allowed = {"", *shared, *(p.stem for p in services)}
    for path in [*(package / f"{name}.py" for name in shared), *services]:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names = [node.module or ""] if isinstance(node, ast.ImportFrom) and node.level else []
            names += [a.name for a in node.names if a.name in {"httpx", "fastapi", "redis", "sqlalchemy"}] \
                if isinstance(node, ast.Import) else []
            assert set(names) <= allowed, f"{path.name} imports {names}"
