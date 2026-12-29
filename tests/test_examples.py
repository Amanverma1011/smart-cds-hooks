"""The request files in examples/ are used in the README; make sure they keep producing cards.

Created On 6 November 2026
"""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from smartcds.app import create_app
from smartcds.config import Settings

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"
SERVICE_FOR = {
    "patient-view-cha2ds2-vasc.json": ("cha2ds2-vasc", "warning"),
    "patient-view-care-gaps.json": ("care-gaps", "warning"),
    "order-sign-drug-allergy.json": ("drug-allergy-check", "critical"),
    "order-sign-renal.json": ("renal-dosing-check", None),  # egfr date ages: critical, later info
}


@pytest.mark.parametrize("name", sorted(SERVICE_FOR))
def test_example_requests_return_cards(name):
    service, indicator = SERVICE_FOR[name]
    body = json.loads((EXAMPLES / name).read_text(encoding="utf-8"))
    with TestClient(create_app(Settings())) as client:
        response = client.post(f"/cds-services/{service}", json=body)
    assert response.status_code == 200
    cards = response.json()["cards"]
    assert cards
    if indicator:
        assert indicator in {c["indicator"] for c in cards}
