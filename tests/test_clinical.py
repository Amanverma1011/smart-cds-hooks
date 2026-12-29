"""Tests of value sets, dates and statuses.

Created On 6 November 2026
"""

from datetime import date

import pytest
from factories import SNOMED, allergy, condition, med, text_condition

from smartcds import terminology as vs
from smartcds.clinical import age_years, is_active, is_recorded, medication_concept, parse_datetime


@pytest.mark.parametrize(("resource", "expected"), [
    (condition("I48.91"), True),
    (condition("I4891"), True),
    (condition("49436004", system=SNOMED), True),
    (condition("I50.9"), False),
    (text_condition("Paroxysmal atrial fibrillation"), True),
    (text_condition("Atrial flutter"), False),
])
def test_atrial_fibrillation_value_set(resource, expected):
    assert vs.ATRIAL_FIBRILLATION.matches(resource["code"]) is expected


def test_codes_take_precedence_over_text():
    concept = {"text": "hypertension", "coding": [{"system": "http://hl7.org/fhir/sid/icd-10-cm", "code": "I27.0"}]}
    assert vs.HYPERTENSION.matches(concept) is False


def test_text_excludes():
    assert vs.HYPERTENSION.matches({"text": "Pulmonary hypertension"}) is False
    assert vs.HYPERTENSION.matches({"text": "Essential hypertension"}) is True


def test_icd_prefix_with_dot():
    assert vs.VASCULAR_DISEASE.matches(condition("I25.2")["code"])
    assert not vs.VASCULAR_DISEASE.matches(condition("I25.10")["code"])


@pytest.mark.parametrize(("resource", "drug_class", "expected"), [
    (med("Amoxicillin 500 MG Oral Capsule", "308182"), vs.PENICILLINS, True),
    (med("Something", "723"), vs.PENICILLINS, True),
    (med("Cephalexin 500 MG"), vs.CEPHALOSPORINS, True),
    (med("Ceftriaxone 1 g injection"), vs.CEPHALOSPORINS, True),
    (med("Cephalexin 500 MG"), vs.PENICILLINS, False),
    (med("Metformin hydrochloride 500 MG"), vs.METFORMIN, True),
    (med("Apixaban 5 MG"), vs.ANTICOAGULANTS, True),
    (med("Ibuprofen 400 MG"), vs.NSAIDS, True),
    (med("Paracetamol 500 MG"), vs.NSAIDS, False),
])
def test_drug_classes(resource, drug_class, expected):
    assert drug_class.matches(medication_concept(resource)) is expected


def test_medication_reference_display_is_used():
    concept = medication_concept({"medicationReference": {"display": "Warfarin 5 MG"}})
    assert vs.ANTICOAGULANTS.matches(concept)


@pytest.mark.parametrize(("value", "expected"), [
    ("2026", "2026-01-01"), ("2026-05", "2026-05-01"), ("2026-05-17", "2026-05-17"),
    ("2026-05-17T10:30:00Z", "2026-05-17"), ("2026-05-17T23:30:00+05:30", "2026-05-17"),
    ("not a date", None), (None, None),
])
def test_parse_datetime(value, expected):
    parsed = parse_datetime(value)
    assert (parsed.date().isoformat() if parsed else None) == expected


def test_age_years():
    assert age_years("1950-11-07", date(2026, 11, 6)) == 75
    assert age_years("1950-11-06", date(2026, 11, 6)) == 76
    assert age_years(None, date(2026, 11, 6)) is None


def test_statuses():
    assert is_active(condition("I10"))
    assert not is_active(condition("I10", clinical="resolved"))
    assert is_recorded(condition("I63.9", clinical="resolved"))
    assert not is_recorded(condition("I63.9", verification="refuted"))
    assert is_active(allergy("Penicillin", clinical=None))
    assert not is_active(allergy("Penicillin", verification="entered-in-error"))
