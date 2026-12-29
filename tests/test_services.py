"""Tests of the clinical rules.

Created On 6 November 2026
"""

import pytest
from factories import (
    allergy,
    bp,
    bundle,
    condition,
    days_ago,
    med,
    obs,
    patient,
    text_condition,
    today,
)

from smartcds.services import SERVICES, EvaluationContext
from smartcds.services.cha2ds2vasc import calculate

AF = condition("I48.91", "Atrial fibrillation")


def run(service_id, data, context=None, hook=None):
    service = SERVICES[service_id]
    ctx = EvaluationContext(hook or service.hook, context or {"patientId": "p1"}, data, today())
    return service.evaluate(ctx)


# ----------------------------------------------------------------------------- cha2ds2-vasc

@pytest.mark.parametrize(("pt", "conditions", "expected"), [
    (patient(gender="male", age=50), [AF], 0),
    (patient(gender="female", age=50), [AF], 1),
    (patient(gender="male", age=70), [AF], 1),
    (patient(gender="male", age=80), [AF], 2),
    (patient(gender="female", age=80), [AF, condition("I50.9"), condition("I10"), condition("E11.9"),
                                        condition("I63.9", clinical="resolved"), condition("I21.4")], 9),
    (patient(gender="male", age=50), [AF, condition("I10", verification="refuted")], 0),
])
def test_cha2ds2vasc_score(pt, conditions, expected):
    assert calculate(pt, conditions, today()).points == expected


def test_no_card_without_atrial_fibrillation():
    assert run("cha2ds2-vasc", {"patient": [patient()], "conditions": [condition("I10")], "medications": []}) == []


def test_high_score_without_anticoagulant_warns():
    (card,) = run("cha2ds2-vasc", {"patient": [patient(gender="female", age=78)],
                                   "conditions": [AF, condition("I10")], "medications": []})
    assert card["indicator"] == "warning"
    assert card["summary"].startswith("CHA2DS2-VASc 4: oral anticoagulation recommended")
    assert "Age 75 or older: +2" in card["detail"]
    assert card["links"][0]["url"].startswith("https://")


def test_high_score_on_anticoagulant_is_info():
    (card,) = run("cha2ds2-vasc", {"patient": [patient(gender="male", age=78)], "conditions": [AF],
                                   "medications": [med("Apixaban 5 MG Oral Tablet")]})
    assert card["indicator"] == "info"
    assert "on anticoagulation (Apixaban 5 MG Oral Tablet)" in card["summary"]


def test_stopped_anticoagulant_does_not_count():
    (card,) = run("cha2ds2-vasc", {"patient": [patient(gender="male", age=78)], "conditions": [AF],
                                   "medications": [med("Warfarin 5 MG", status="stopped")]})
    assert card["indicator"] == "warning"


@pytest.mark.parametrize(("gender", "age", "summary"), [
    ("female", 70, "consider oral anticoagulation"),   # 2 points incl. sex -> consider
    ("male", 70, "consider oral anticoagulation"),     # 1 point -> consider
    ("female", 50, "low stroke risk"),                 # sex only -> low
])
def test_sex_adjusted_thresholds(gender, age, summary):
    (card,) = run("cha2ds2-vasc", {"patient": [patient(gender=gender, age=age)], "conditions": [AF], "medications": []})
    assert summary in card["summary"]
    assert card["indicator"] == "info"


# ----------------------------------------------------------------------------- care gaps

def test_diabetes_without_hba1c_suggests_order():
    (card,) = run("care-gaps", {"conditions": [condition("E11.9")], "hba1c": [], "blood_pressure": []})
    assert card["indicator"] == "warning"
    assert "HbA1c overdue" in card["summary"]
    action = card["suggestions"][0]["actions"][0]
    assert action["type"] == "create"
    assert action["resource"]["resourceType"] == "ServiceRequest"
    assert action["resource"]["subject"] == {"reference": "Patient/p1"}
    assert card["selectionBehavior"] == "at-most-one"


def test_old_hba1c_is_overdue():
    data = {"conditions": [condition("E11.9")], "blood_pressure": [], "hba1c": [obs("4548-4", 7.1, "%", days_ago(200))]}
    (card,) = run("care-gaps", data)
    assert "Last HbA1c: 7.1%" in card["detail"]


def test_recent_controlled_hba1c_no_card():
    data = {"conditions": [condition("E11.9")], "blood_pressure": [], "hba1c": [obs("4548-4", 6.8, "%", days_ago(30))]}
    assert run("care-gaps", data) == []


def test_recent_high_hba1c_warns():
    data = {"conditions": [condition("E11.9")], "blood_pressure": [], "hba1c": [obs("4548-4", 9.6, "%", days_ago(30))]}
    (card,) = run("care-gaps", data)
    assert card["summary"] == "Diabetes: last HbA1c 9.6% is 9% or higher"


def test_resolved_diabetes_is_ignored():
    data = {"conditions": [condition("E11.9", clinical="resolved")], "hba1c": [], "blood_pressure": []}
    assert run("care-gaps", data) == []


@pytest.mark.parametrize(("readings", "expected"), [
    ([bp(152, 94)], "Hypertension: last BP 152/94 mmHg is above goal"),
    ([bp(128, 92)], "Hypertension: last BP 128/92 mmHg is above goal"),
    ([bp(160, 100, days_ago(40)), bp(124, 78, days_ago(5))], None),
    ([bp(124, 78, days_ago(400))], "Hypertension: no blood pressure recorded in the last 12 months"),
    ([], "Hypertension: no blood pressure recorded in the last 12 months"),
    ([obs("8480-6", 150, "mmHg"), obs("8462-4", 85, "mmHg")], "Hypertension: last BP 150/85 mmHg is above goal"),
])
def test_blood_pressure(readings, expected):
    cards = run("care-gaps", {"conditions": [text_condition("Essential hypertension")], "hba1c": [],
                              "blood_pressure": readings})
    assert [c["summary"] for c in cards] == ([expected] if expected else [])


# ----------------------------------------------------------------------------- drug-allergy

def order_sign(*orders):
    return {"patientId": "p1", "draftOrders": bundle(*orders)}


def test_same_class_allergy_is_critical_with_delete_suggestion():
    cards = run("drug-allergy-check", {"allergies": [allergy("Penicillin G", "7980", reaction="Hives")]},
                order_sign(med("Amoxicillin 500 MG Oral Capsule", "308182", status="draft", rid="mr1")))
    (card,) = cards
    assert card["indicator"] == "critical"
    assert "patient allergic to Penicillin G" in card["summary"]
    assert "Reaction: Hives" in card["detail"]
    action = card["suggestions"][0]["actions"][0]
    assert action == {"type": "delete", "description": "Remove the Amoxicillin 500 MG Oral Capsule order",
                      "resourceId": ["MedicationRequest/mr1"]}
    assert card["suggestions"][0]["isRecommended"] is True
    assert {r["code"] for r in card["overrideReasons"]} >= {"benefit-outweighs-risk"}


def test_cross_reactivity_is_warning():
    (card,) = run("drug-allergy-check", {"allergies": [allergy("Penicillin")]},
                  order_sign(med("Cephalexin 500 MG", status="draft", rid="mr2")))
    assert card["indicator"] == "warning"
    assert card["summary"].startswith("Possible allergy")


def test_identical_rxnorm_code_is_critical():
    (card,) = run("drug-allergy-check", {"allergies": [allergy("Sulfa drug X", "999")]},
                  order_sign(med("Product with ingredient X", "999", status="draft")))
    assert card["indicator"] == "critical"
    assert "suggestions" not in card  # no order id -> nothing to delete


@pytest.mark.parametrize("bad_allergy", [
    allergy("Penicillin", verification="refuted"),
    allergy("Penicillin", clinical="inactive"),
    allergy("Peanuts"),
])
def test_no_card_for_irrelevant_allergies(bad_allergy):
    assert run("drug-allergy-check", {"allergies": [bad_allergy]},
               order_sign(med("Amoxicillin 500 MG", status="draft"))) == []


def test_multiple_orders_one_card_each():
    cards = run("drug-allergy-check", {"allergies": [allergy("Penicillin"), allergy("Ibuprofen")]},
                order_sign(med("Amoxicillin", status="draft"), med("Naproxen 250 MG", status="draft"),
                           med("Paracetamol", status="draft")))
    assert len(cards) == 2


# ----------------------------------------------------------------------------- renal dosing

def egfr(value, age_days=10):
    return obs("98979-8", value, "mL/min/{1.73_m2}", days_ago(age_days))


def test_metformin_contraindicated_below_30():
    (card,) = run("renal-dosing-check", {"egfr": [egfr(25)]},
                  order_sign(med("Metformin 500 MG", "6809", status="draft", rid="m1")))
    assert card["indicator"] == "critical"
    assert card["summary"] == "Metformin contraindicated: eGFR 25 (below 30)"
    assert card["suggestions"][0]["actions"][0]["type"] == "delete"


def test_metformin_30_to_44_warns():
    (card,) = run("renal-dosing-check", {"egfr": [egfr(38)]}, order_sign(med("Metformin 500 MG", status="draft")))
    assert card["indicator"] == "warning"


def test_metformin_normal_kidneys_no_card():
    assert run("renal-dosing-check", {"egfr": [egfr(72)]}, order_sign(med("Metformin 500 MG", status="draft"))) == []


def test_uses_newest_egfr():
    data = {"egfr": [egfr(20, age_days=60), egfr(55, age_days=5)]}
    assert run("renal-dosing-check", data, order_sign(med("Metformin", status="draft"))) == []


def test_missing_or_old_egfr_is_info():
    for data in ({"egfr": []}, {"egfr": [egfr(50, age_days=120)]}):
        (card,) = run("renal-dosing-check", data, order_sign(med("Ibuprofen 400 MG", status="draft")))
        assert card["indicator"] == "info"
        assert "No usable eGFR in the last 90 days" in card["summary"]


def test_nsaid_in_severe_ckd_warns():
    (card,) = run("renal-dosing-check", {"egfr": [egfr(22)]}, order_sign(med("Ibuprofen 400 MG", status="draft")))
    assert card["summary"] == "Avoid Ibuprofen 400 MG: eGFR 22 (severe CKD)"


def test_unrelated_orders_are_ignored():
    assert run("renal-dosing-check", {"egfr": []}, order_sign(med("Atorvastatin 20 MG", status="draft"))) == []


def test_all_cards_are_spec_shaped():
    cards = run("drug-allergy-check", {"allergies": [allergy("Penicillin")]},
                order_sign(med("Amoxicillin", status="draft", rid="x")))
    for card in cards:
        assert {"uuid", "summary", "indicator", "source"} <= card.keys()
        assert len(card["summary"]) < 140
        assert card["source"]["label"]
