"""Builders for synthetic FHIR test data. Dates are relative to today so tests never go stale.

Created On 6 November 2026
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

ICD10CM = "http://hl7.org/fhir/sid/icd-10-cm"
SNOMED = "http://snomed.info/sct"
LOINC = "http://loinc.org"
RXNORM = "http://www.nlm.nih.gov/research/umls/rxnorm"


def today() -> date:
    return datetime.now(UTC).date()


def days_ago(n: int) -> str:
    return (today() - timedelta(days=n)).isoformat()


def born(age: int) -> str:
    return date(today().year - age, 1, 1).isoformat()  # birthday already passed this year


def patient(pid: str = "p1", gender: str = "female", age: int = 70, given: str = "Asha",
            family: str = "Rao") -> dict[str, Any]:
    return {
        "resourceType": "Patient", "id": pid, "gender": gender, "birthDate": born(age),
        "name": [{"given": [given], "family": family}],
        "identifier": [{"type": {"coding": [{"code": "MR"}]}, "value": "MRN-001"}],
    }


def condition(code: str, display: str = "", system: str = ICD10CM, clinical: str | None = "active",
              verification: str | None = None) -> dict[str, Any]:
    resource: dict[str, Any] = {"resourceType": "Condition",
                                "code": {"coding": [{"system": system, "code": code, "display": display}]}}
    if clinical:
        resource["clinicalStatus"] = {"coding": [{"code": clinical}]}
    if verification:
        resource["verificationStatus"] = {"coding": [{"code": verification}]}
    return resource


def text_condition(text: str) -> dict[str, Any]:
    return {"resourceType": "Condition", "code": {"text": text}}


def med(text: str, rxnorm: str | None = None, status: str = "active", rid: str | None = None) -> dict[str, Any]:
    concept: dict[str, Any] = {"text": text}
    if rxnorm:
        concept["coding"] = [{"system": RXNORM, "code": rxnorm, "display": text}]
    resource: dict[str, Any] = {"resourceType": "MedicationRequest", "status": status, "intent": "order",
                                "medicationCodeableConcept": concept, "subject": {"reference": "Patient/p1"}}
    if rid:
        resource["id"] = rid
    return resource


def allergy(text: str, rxnorm: str | None = None, criticality: str | None = "high", reaction: str | None = None,
            clinical: str | None = "active", verification: str | None = None) -> dict[str, Any]:
    concept: dict[str, Any] = {"text": text}
    if rxnorm:
        concept["coding"] = [{"system": RXNORM, "code": rxnorm, "display": text}]
    resource: dict[str, Any] = {"resourceType": "AllergyIntolerance", "code": concept,
                                "patient": {"reference": "Patient/p1"}}
    if criticality:
        resource["criticality"] = criticality
    if reaction:
        resource["reaction"] = [{"manifestation": [{"text": reaction}]}]
    if clinical:
        resource["clinicalStatus"] = {"coding": [{"code": clinical}]}
    if verification:
        resource["verificationStatus"] = {"coding": [{"code": verification}]}
    return resource


def obs(loinc: str, value: float | None = None, unit: str = "", when: str | None = None,
        display: str = "") -> dict[str, Any]:
    resource: dict[str, Any] = {
        "resourceType": "Observation", "status": "final",
        "code": {"coding": [{"system": LOINC, "code": loinc, "display": display or loinc}]},
        "effectiveDateTime": when or days_ago(10),
    }
    if value is not None:
        resource["valueQuantity"] = {"value": value, "unit": unit}
    return resource


def bp(systolic: float, diastolic: float, when: str | None = None) -> dict[str, Any]:
    def component(code: str, value: float) -> dict[str, Any]:
        return {"code": {"coding": [{"system": LOINC, "code": code}]},
                "valueQuantity": {"value": value, "unit": "mmHg"}}

    return {
        "resourceType": "Observation", "status": "final",
        "code": {"coding": [{"system": LOINC, "code": "85354-9", "display": "Blood pressure panel"}]},
        "effectiveDateTime": when or days_ago(10),
        "component": [component("8480-6", systolic), component("8462-4", diastolic)],
    }


def bundle(*items: dict[str, Any]) -> dict[str, Any]:
    return {"resourceType": "Bundle", "type": "searchset", "entry": [{"resource": r} for r in items]}
