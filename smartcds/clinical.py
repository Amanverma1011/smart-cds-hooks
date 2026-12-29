"""Helpers for reading clinical meaning out of FHIR resources. No network, no settings.

Created On 6 November 2026
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

Resource = dict[str, Any]

LOINC = "http://loinc.org"
SNOMED = "http://snomed.info/sct"
RXNORM = "http://www.nlm.nih.gov/research/umls/rxnorm"
ICD10 = frozenset({"http://hl7.org/fhir/sid/icd-10", "http://hl7.org/fhir/sid/icd-10-cm"})


class IncompleteData(Exception):
    """The data cannot be relied on to be all there is. The message never contains patient data."""


def resources(data: Any) -> list[Resource]:
    """Flatten a Bundle, a single resource or None into a list of resources. Lenient: use
    `read_bundle` for anything where a missing record matters."""
    if not isinstance(data, dict):
        return []
    if data.get("resourceType") == "Bundle":
        entries = [e for e in data.get("entry") or [] if isinstance(e, dict)]
        return [e["resource"] for e in entries
                if isinstance(e.get("resource"), dict) and (e.get("search") or {}).get("mode") != "outcome"]
    return [data] if "resourceType" in data else []


def read_bundle(data: Any) -> tuple[list[Resource], str | None]:
    """Return (resources, link to the next page) of a search result, or raise IncompleteData.

    An error answer must never look like "this patient has no allergies".
    """
    if not isinstance(data, dict) or data.get("resourceType") != "Bundle":
        raise IncompleteData("the answer is not a search result")
    entries = data.get("entry") or []
    if not isinstance(entries, list):
        raise IncompleteData("the search result is malformed")
    found = []
    for entry in entries:
        resource = entry.get("resource") if isinstance(entry, dict) else None
        if not isinstance(resource, dict):
            raise IncompleteData("the search result has an entry without a resource")
        if resource.get("resourceType") == "OperationOutcome":
            if any(i.get("severity") in ("fatal", "error") for i in resource.get("issue") or []):
                raise IncompleteData("the search result reports an error")
            continue
        found.append(resource)
    links = [link for link in data.get("link") or [] if isinstance(link, dict)]
    return found, next((str(link["url"]) for link in links if link.get("relation") == "next" and link.get("url")), None)


def check_patient(items: list[Resource], patient_id: str) -> None:
    """Raise if any record says it belongs to somebody else."""
    for item in items:
        if item.get("resourceType") == "Patient":
            owner = item.get("id")
        else:
            reference = (item.get("patient") or item.get("subject") or {}).get("reference")
            match = re.search(r"(?:^|/)Patient/([^/]+)", str(reference or ""))
            owner = match.group(1) if match else None
        if owner is not None and owner != patient_id:
            raise IncompleteData("the data contains records of a different patient")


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
    """SNOMED codes, ICD-10 prefixes and text terms.

    ICD-10 is a hierarchy, so its codes decide. The SNOMED lists are short: a code that is not on
    them says nothing, and the name decides.
    """

    name: str
    snomed: frozenset[str]
    icd10_prefixes: tuple[str, ...]
    text_terms: tuple[str, ...]
    text_excludes: tuple[str, ...] = ()

    def matches(self, concept: Any) -> bool:
        if any(c.get("system") == SNOMED and str(c.get("code")) in self.snomed for c in codings(concept)):
            return True
        icd10 = [str(c.get("code") or "").upper().replace(".", "")
                 for c in codings(concept) if c.get("system") in ICD10]
        if icd10:
            return any(code.startswith(p.replace(".", "")) for code in icd10 for p in self.icd10_prefixes)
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
    """Condition/AllergyIntolerance that is not refuted and not over. An unfamiliar status counts as active."""
    return is_recorded(resource) and not status_codes(resource.get("clinicalStatus")) & {
        "inactive", "remission", "resolved"}


def medication_concept(med: Resource) -> dict[str, Any]:
    """The ordered drug, also when it sits in a contained Medication. Empty text if it cannot be found."""
    concept = med.get("medicationCodeableConcept")
    if isinstance(concept, dict):
        return concept
    reference = med.get("medicationReference") or {}
    text, coded = str(reference.get("display") or ""), []
    for item in med.get("contained") or []:
        if item.get("resourceType") == "Medication" and reference.get("reference") == f"#{item.get('id')}":
            ingredients = [i.get("itemCodeableConcept") for i in item.get("ingredient") or []]
            for part in (item.get("code"), *ingredients):
                coded += codings(part)
                if isinstance(part, dict) and part.get("text"):
                    text = f"{text} {part['text']}".strip()
    return {"text": text, "coding": coded}


def is_active_medication(med: Resource) -> bool:
    return (med.get("resourceType") == "MedicationRequest" and med.get("status", "active") == "active"
            and not med.get("doNotPerform"))


def is_identified(concept: Any) -> bool:
    """Can a rule tell what this is? A code without a name means nothing to the name patterns."""
    return bool(searchable_text(concept).strip())


# salts, forms, units and filler: words that two unrelated drugs may share.
_NOT_AN_INGREDIENT = frozenset({
    "acetate", "acid", "allergic", "allergy", "besylate", "bromide", "calcium", "capsule", "capsules", "carbonate",
    "chloride", "citrate", "cream", "delayed", "drops", "drug", "drugs", "extended", "fumarate", "human",
    "hydrobromide", "hydrochloride", "inhaler", "injectable", "injection", "intolerance", "lotion", "magnesium",
    "maleate", "medication", "mesylate", "nasal", "ophthalmic", "oral", "phosphate", "potassium", "powder",
    "prefilled", "product", "products", "reaction", "release", "sodium", "solution", "spray", "succinate", "sulfate",
    "sulphate", "suspension", "syringe", "syrup", "tablet", "tablets", "tartrate", "topical", "vitamin", "with", "zinc",
})


def ingredient_words(concept: Any) -> set[str]:
    return set(re.findall(r"[a-z]{4,}", searchable_text(concept))) - _NOT_AN_INGREDIENT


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
        (when, o) for o in observations
        if o.get("resourceType") == "Observation"
        and o.get("status", "final") not in ("entered-in-error", "cancelled")
        and has_code(o.get("code"), codes)
        and (when := observation_time(o)) is not None
    ]
    return [o for _, o in sorted(usable, key=lambda pair: pair[0], reverse=True)]


def numeric_value(obs: Resource) -> float | None:
    quantity = obs.get("valueQuantity") or {}
    value = quantity.get("value")
    if not isinstance(value, int | float) or isinstance(value, bool):
        return None
    # "<30" is below 30, so it must not compare as equal to it.
    return math.nextafter(value, -math.inf) if quantity.get("comparator") == "<" else float(value)


def newest_value(observations: list[Resource], codes: set[str] | frozenset[str],
                 today: date) -> tuple[Resource, float, datetime] | None:
    """The newest result that has a number and is not from the future (one day of slack for time zones)."""
    for obs in observations_with(observations, codes):
        value, when = numeric_value(obs), observation_time(obs)
        if value is not None and when is not None and days_since(when, today) >= -1:
            return obs, value, when
    return None


def component_value(obs: Resource, code: str) -> float | None:
    for component in obs.get("component") or []:
        if has_code(component.get("code"), {code}):
            return numeric_value(component)
    return None


def unit(obs: Resource) -> str:
    quantity = obs.get("valueQuantity") or {}
    return str(quantity.get("unit") or quantity.get("code") or "")
