"""A check that could not be done must never look like a check that found nothing.

Created On 29 December 2026
"""

import asyncio
import json
import logging

import httpx
import pytest
from conftest import FHIR_BASE
from factories import allergy, bundle, condition, days_ago, med, obs, patient, text_condition, today
from fastapi.testclient import TestClient

from smartcds.app import create_app
from smartcds.config import Settings
from smartcds.fhir import FhirError, FhirReader
from smartcds.services import SERVICES, EvaluationContext


def run(service_id, data, *orders):
    context = {"patientId": "p1", "draftOrders": bundle(*orders)}
    return SERVICES[service_id].evaluate(EvaluationContext(SERVICES[service_id].hook, context, data, today()))


def sign(client, *orders, prefetch=None, service="drug-allergy-check", **extra):
    body = {"hook": "order-sign", "hookInstance": "h-1", **extra,
            "context": {"userId": "Practitioner/u1", "patientId": "p1", "draftOrders": bundle(*orders)}}
    if prefetch is not None:
        body["prefetch"] = prefetch
    return client.post(f"/cds-services/{service}", json=body)


AMOX = med("Amoxicillin 500 MG", status="draft", rid="m1")


def assert_not_checked(response):
    """The clinician sees a warning, not an empty list."""
    assert response.status_code == 200, response.text
    (card,) = response.json()["cards"]
    assert card["indicator"] == "warning"
    assert "not completed" in card["summary"].lower()


@pytest.fixture
def client(servers):
    with TestClient(create_app(Settings(public_base_url="http://testserver"), servers.transport)) as c:
        yield c


# ------------------------------------------------------------------ the fhir server does not answer properly

@pytest.mark.parametrize("status", [401, 403, 404, 410, 429, 500, 503])
def test_failed_allergy_lookup_warns(client, servers, status):
    servers.fail_fhir_with = status
    assert_not_checked(sign(client, AMOX, fhirServer=FHIR_BASE))


@pytest.mark.parametrize("answer", [
    {"resourceType": "OperationOutcome", "issue": [{"severity": "error", "code": "exception"}]},
    {"resourceType": "Patient", "id": "p1"},
    ["not", "a", "bundle"],
    {"resourceType": "Bundle", "type": "searchset", "entry": [
        {"resource": {"resourceType": "OperationOutcome", "issue": [{"severity": "error", "code": "timeout"}]},
         "search": {"mode": "outcome"}}]},
    {"resourceType": "Bundle", "type": "searchset", "entry": "oops"},
])
def test_unusable_prefetch_or_answer_is_not_an_empty_list(client, answer):
    assert_not_checked(sign(client, AMOX, prefetch={"allergies": answer}))

    async def fetch():
        transport = httpx.MockTransport(lambda _: httpx.Response(200, json=answer))
        async with httpx.AsyncClient(transport=transport) as http:
            return await FhirReader(http, FHIR_BASE).search("AllergyIntolerance?patient=p1")
    with pytest.raises(FhirError):
        asyncio.run(fetch())


def test_prefetch_with_more_pages_and_no_way_to_get_them_warns(client):
    page = bundle(allergy("Peanuts"))
    page["link"] = [{"relation": "next", "url": f"{FHIR_BASE}?_getpages=x"}]
    assert_not_checked(sign(client, AMOX, prefetch={"allergies": page}))


def test_endless_paging_is_reported():
    def handler(_):
        page = bundle(allergy("Peanuts"))
        page["link"] = [{"relation": "next", "url": f"{FHIR_BASE}?_getpages=x"}]
        return httpx.Response(200, json=page)

    async def fetch():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            return await FhirReader(http, FHIR_BASE).search("AllergyIntolerance?patient=p1")
    with pytest.raises(FhirError):
        asyncio.run(fetch())


def test_data_of_another_patient_is_never_used(client):
    other = allergy("Peanuts")
    other["patient"] = {"reference": "Patient/somebody-else"}
    assert_not_checked(sign(client, AMOX, prefetch={"allergies": bundle(other)}))


def test_malformed_record_warns_instead_of_crashing(client):
    broken = allergy("Penicillin")
    broken["reaction"] = [{"manifestation": 7}]
    assert_not_checked(sign(client, AMOX, prefetch={"allergies": bundle(broken)}))


def test_order_sign_without_orders_is_an_error(client):
    body = {"hook": "order-sign", "hookInstance": "h", "context": {"userId": "Practitioner/u", "patientId": "p1"},
            "prefetch": {"allergies": bundle()}}
    assert client.post("/cds-services/drug-allergy-check", json=body).status_code == 400


# ------------------------------------------------------------------ allergies that were missed

@pytest.mark.parametrize(("allergen", "drug"), [
    (allergy("Codeine", "2670"), med("Codeine sulfate 30 MG Oral Tablet", "997170")),  # ingredient vs product code
    (allergy("Aspirin"), med("Aspirin 81 MG")),                                        # no codes at all
    (allergy("Penicillin"), med("Flucloxacillin 500 MG")),
    (allergy("Penicillin"), med("Cloxacillin 250 MG")),
    (allergy("Penicillin"), med("Co-amoxiclav 625 MG")),
    (allergy("Sulfa drugs"), med("Co-trimoxazole 960 MG")),
    (allergy("Ciprofloxacin"), med("Levofloxacin 500 MG")),
    (allergy("Ibuprofen"), med("Aceclofenac 100 MG")),
])
def test_allergy_is_found(allergen, drug):
    (card,) = run("drug-allergy-check", {"allergies": [allergen]}, drug)
    assert card["indicator"] == "critical"


@pytest.mark.parametrize(("allergen", "drug"), [
    (allergy("Cephalexin"), med("Amoxicillin 500 MG")),
    (allergy("Aspirin"), med("Ibuprofen 400 MG")),
    (allergy("Ibuprofen"), med("Aspirin 81 MG")),
    (allergy("Ibuprofen"), med("Celecoxib 200 MG")),
])
def test_cross_reactivity_works_both_ways(allergen, drug):
    (card,) = run("drug-allergy-check", {"allergies": [allergen]}, drug)
    assert card["indicator"] == "warning"


@pytest.mark.parametrize(("allergen", "drug"), [
    ("Peanuts", "Amoxicillin 500 MG Oral Tablet"),
    ("Latex", "Paracetamol 500 MG Oral Tablet"),
    ("Oral contrast", "Metformin 500 MG Oral Tablet"),
    ("Potassium iodide", "Potassium chloride 20 MEQ"),
    ("No known drug allergies", "Amoxicillin 500 MG"),
    ("Sulfite preservative", "Morphine sulfate 10 MG"),
])
def test_name_matching_does_not_cry_wolf(allergen, drug):
    assert run("drug-allergy-check", {"allergies": [allergy(allergen)]}, med(drug)) == []


def test_drug_in_a_contained_medication_is_checked():
    order = {"resourceType": "MedicationRequest", "id": "m1", "status": "draft",
             "medicationReference": {"reference": "#d"},
             "contained": [{"resourceType": "Medication", "id": "d", "code": {"text": "Amoxicillin 500 MG"}}]}
    (card,) = run("drug-allergy-check", {"allergies": [allergy("Penicillin")]}, order)
    assert card["indicator"] == "critical"


def test_order_or_allergy_without_a_name_is_reported():
    nameless = {"resourceType": "MedicationRequest", "status": "draft",
                "medicationReference": {"reference": "Medication/77"}}
    for service, data in (("drug-allergy-check", {"allergies": [allergy("Penicillin")]}),
                          ("renal-dosing-check", {"egfr": []})):
        (card,) = run(service, data, nameless)
        assert "not completed" in card["summary"].lower()
    unnamed = allergy("x")
    unnamed["code"] = {"coding": [{"system": "http://snomed.info/sct", "code": "91936005"}]}
    (card,) = run("drug-allergy-check", {"allergies": [unnamed]}, AMOX)
    assert "not completed" in card["summary"].lower()


def test_unfamiliar_clinical_status_still_counts():
    assert run("drug-allergy-check", {"allergies": [allergy("Penicillin", clinical="unconfirmed-local")]}, AMOX)


# ------------------------------------------------------------------ scores and lab values

def test_missing_birth_date_is_not_low_risk():
    pt = patient(gender="male")
    del pt["birthDate"]
    (card,) = run("cha2ds2-vasc", {"patient": [pt], "conditions": [condition("I48.0")], "medications": []})
    assert "low stroke risk" not in card["summary"]
    assert card["indicator"] == "warning"


@pytest.mark.parametrize("change", [{"status": "on-hold"}, {"doNotPerform": True}])
def test_paused_or_forbidden_anticoagulant_does_not_count(change):
    (card,) = run("cha2ds2-vasc", {"patient": [patient(gender="male", age=80)], "conditions": [condition("I48.0")],
                                   "medications": [{**med("Warfarin 5 MG"), **change}]})
    assert card["indicator"] == "warning"


def test_family_history_is_not_a_stroke():
    conditions = [condition("I48.0"), text_condition("Family history of stroke")]
    (card,) = run("cha2ds2-vasc", {"patient": [patient(gender="male", age=50)], "medications": [],
                                   "conditions": conditions})
    assert card["summary"] == "CHA2DS2-VASc 0: low stroke risk"


def test_unlisted_snomed_code_falls_back_to_its_name():
    af = condition("999000", "Chronic atrial fibrillation", system="http://snomed.info/sct")
    assert run("cha2ds2-vasc", {"patient": [patient()], "conditions": [af], "medications": []})


def test_hba1c_in_mmol_per_mol_is_converted():
    diabetes = [condition("E11.9")]
    normal = [obs("4548-4", 48, "mmol/mol", days_ago(20))]
    assert run("care-gaps", {"conditions": diabetes, "hba1c": normal, "blood_pressure": []}) == []
    (card,) = run("care-gaps", {"conditions": diabetes, "hba1c": [obs("4548-4", 86, "mmol/mol", days_ago(20))],
                                "blood_pressure": []})
    assert "10%" in card["summary"]


def test_many_blood_pressures_do_not_hide_the_hba1c():
    queries = SERVICES["care-gaps"].definition()["prefetch"].values()
    assert not any("4548-4" in q and "8480-6" in q for q in queries)


def test_result_from_the_future_is_not_trusted():
    (card,) = run("renal-dosing-check", {"egfr": [obs("98979-8", 90, when=days_ago(-30))]}, med("Metformin 500 MG"))
    assert "No usable eGFR" in card["summary"]


def test_newest_egfr_without_a_number_does_not_hide_the_older_one():
    results = [obs("98979-8", None, when=days_ago(1)), obs("98979-8", 22, when=days_ago(20))]
    (card,) = run("renal-dosing-check", {"egfr": results}, med("Metformin 500 MG"))
    assert card["indicator"] == "critical"


# ------------------------------------------------------------------ patient data in logs

def test_no_patient_data_in_logs(client, servers, caplog):
    caplog.set_level(logging.DEBUG)
    servers.fhir["AllergyIntolerance"] = [allergy("Penicillin")]
    assert len(sign(client, AMOX, fhirServer=FHIR_BASE).json()["cards"]) == 1
    logged = "\n".join(json.dumps(r.__dict__, default=str) + r.getMessage() for r in caplog.records
                       if not r.name.startswith("asyncio"))
    assert "patient=p1" not in logged and "Penicillin" not in logged and "Amoxicillin" not in logged


# ------------------------------------------------------------------ getting out of the allow-list

@pytest.mark.parametrize("url", [
    f"{FHIR_BASE}/../admin", f"{FHIR_BASE}/%2e%2e/admin", f"{FHIR_BASE}/x?y=", f"{FHIR_BASE}/#", f"{FHIR_BASE}\\..\\x",
    "https://fhir.test@evil.test/r4", "https://fhir.test/r40",
])
def test_allowlist_cannot_be_escaped(servers, url):
    with TestClient(create_app(Settings(allowed_fhir_servers=(FHIR_BASE,)), servers.transport)) as c:
        assert sign(c, AMOX, fhirServer=url).status_code == 400
    assert servers.requests == []


def test_id_with_a_newline_is_rejected(client, servers):
    body = {"hook": "patient-view", "hookInstance": "h", "fhirServer": FHIR_BASE, "context": {"patientId": "p1\n"}}
    assert client.post("/cds-services/care-gaps", json=body).status_code == 400
