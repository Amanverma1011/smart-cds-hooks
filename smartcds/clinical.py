"""Helpers for reading clinical meaning out of FHIR resources."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

Resource = dict[str, Any]

LOINC = "http://loinc.org"
SNOMED = "http://snomed.info/sct"
RXNORM = "http://www.nlm.nih.gov/research/umls/rxnorm"
ICD10 = frozenset({"http://hl7.org/fhir/sid/icd-10", "http://hl7.org/fhir/sid/icd-10-cm"})


def codings(concept: Any) -> list[dict[str, Any]]:
    if not isinstance(concept, dict):
        return []
    return [c for c in concept.get("coding") or [] if isinstance(c, dict)]


def concept_text(concept: Any) -> str:
    if isinstance(concept, dict) and concept.get("text"):
        return str(concept["text"])
    for key in ("display", "code"):
        for c in codings(concept):
            if c.get(key):
                return str(c[key])
    return "Unknown"


def searchable_text(concept: Any) -> str:
    parts = [str(concept.get("text") or "")] if isinstance(concept, dict) else []
    parts += [str(c.get("display") or "") for c in codings(concept)]
    return " ".join(parts).lower()


def status_codes(concept: Any) -> set[str]:
    return {str(c.get("code")) for c in codings(concept) if c.get("code")}


@dataclass(frozen=True)
class ValueSet:
    """A demo value set: SNOMED codes, ICD-10 prefixes, and text terms used only for uncoded data."""

    name: str
    snomed: frozenset[str]
    icd10_prefixes: tuple[str, ...]
    text_terms: tuple[str, ...]
    text_excludes: tuple[str, ...] = ()

    def matches(self, concept: Any) -> bool:
        coded = [c for c in codings(concept) if c.get("system") == SNOMED or c.get("system") in ICD10]
        if coded:
            for c in coded:
                code = str(c.get("code") or "").upper().replace(".", "")
                if c["system"] == SNOMED and code in self.snomed:
                    return True
                if c["system"] in ICD10 and any(code.startswith(p.replace(".", "")) for p in self.icd10_prefixes):
                    return True
            return False
        text = searchable_text(concept)
        if any(term in text for term in self.text_excludes):
            return False
        return any(re.search(rf"\b{re.escape(term)}", text) for term in self.text_terms)


@dataclass(frozen=True)
class DrugClass:
    """Ingredient-level RxNorm codes plus name patterns (orders often carry product-level codes)."""

    name: str
    rxnorm: frozenset[str]
    pattern: str

    def matches(self, concept: Any) -> bool:
        if any(c.get("system") == RXNORM and str(c.get("code")) in self.rxnorm for c in codings(concept)):
            return True
        return re.search(self.pattern, searchable_text(concept)) is not None


# ----------------------------------------------------------------------------- dates


def parse_datetime(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        if len(value) == 4:
            return datetime(int(value), 1, 1, tzinfo=UTC)
        if len(value) == 7:
            return datetime(int(value[:4]), int(value[5:7]), 1, tzinfo=UTC)
        if len(value) == 10:
            d = date.fromisoformat(value)
            return datetime(d.year, d.month, d.day, tzinfo=UTC)
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    except ValueError:
        return None


def age_years(birth_date: Any, today: date) -> int | None:
    born = parse_datetime(birth_date)
    if born is None:
        return None
    b = born.date()
    return today.year - b.year - ((today.month, today.day) < (b.month, b.day))


def days_since(moment: datetime, today: date) -> int:
    return (today - moment.date()).days


# ----------------------------------------------------------------------------- statuses


def is_recorded(resource: Resource) -> bool:
    """True unless the record is refuted or entered in error (history still counts)."""
    return not status_codes(resource.get("verificationStatus")) & {"refuted", "entered-in-error"}


def is_active(resource: Resource) -> bool:
    """Condition/AllergyIntolerance that is active (or has no clinical status) and not refuted."""
    clinical = status_codes(resource.get("clinicalStatus"))
    return is_recorded(resource) and (not clinical or bool(clinical & {"active", "recurrence", "relapse"}))


def medication_concept(med: Resource) -> dict[str, Any]:
    concept = med.get("medicationCodeableConcept")
    if isinstance(concept, dict):
        return concept
    reference = med.get("medicationReference") or {}
    return {"text": reference.get("display", "")}


def is_active_medication(med: Resource) -> bool:
    return med.get("resourceType") == "MedicationRequest" and med.get("status", "active") in ("active", "on-hold")


# ----------------------------------------------------------------------------- observations


def observation_time(obs: Resource) -> datetime | None:
    for value in (obs.get("effectiveDateTime"), obs.get("effectiveInstant"),
                  (obs.get("effectivePeriod") or {}).get("start"), obs.get("issued")):
        if parsed := parse_datetime(value):
            return parsed
    return None


def has_code(concept: Any, codes: set[str] | frozenset[str], system: str = LOINC) -> bool:
    return any(c.get("system") == system and str(c.get("code")) in codes for c in codings(concept))


def observations_with(observations: list[Resource], codes: set[str] | frozenset[str]) -> list[Resource]:
    """Usable observations with any of the LOINC codes, newest first."""
    usable = [
        o for o in observations
        if o.get("resourceType") == "Observation"
        and o.get("status", "final") not in ("entered-in-error", "cancelled")
        and has_code(o.get("code"), codes)
        and observation_time(o) is not None
    ]
    return sorted(usable, key=lambda o: observation_time(o), reverse=True)  # type: ignore[arg-type, return-value]


def numeric_value(obs: Resource) -> float | None:
    value = (obs.get("valueQuantity") or {}).get("value")
    return float(value) if isinstance(value, int | float) and not isinstance(value, bool) else None


def component_value(obs: Resource, code: str) -> float | None:
    for component in obs.get("component") or []:
        if has_code(component.get("code"), {code}):
            return numeric_value(component)
    return None


def unit(obs: Resource) -> str:
    quantity = obs.get("valueQuantity") or {}
    return str(quantity.get("unit") or quantity.get("code") or "")
