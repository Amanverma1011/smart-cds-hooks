"""CHA2DS2-VASc stroke risk score for patients with atrial fibrillation (patient-view).

Created On 6 November 2026
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from .. import terminology as vs
from ..cards import Card, card, link, source
from ..clinical import Resource, age_years, concept_text, is_active_medication, is_recorded, medication_concept
from .base import ACTIVE_MEDICATIONS, CONDITIONS, PATIENT, CdsService, EvaluationContext

GUIDELINE = "https://www.ahajournals.org/doi/10.1161/CIR.0000000000001193"
SOURCE = source("2023 ACC/AHA/ACCP/HRS Atrial Fibrillation Guideline", GUIDELINE)


@dataclass
class Score:
    points: int
    factors: list[tuple[str, int]]

    @property
    def points_without_sex(self) -> int:
        return self.points - sum(p for label, p in self.factors if label == "Female sex")


def calculate(patient: Resource, conditions: list[Resource], today: date) -> Score:
    factors: list[tuple[str, int]] = []
    age = age_years(patient.get("birthDate"), today)
    if age is not None and age >= 75:
        factors.append(("Age 75 or older", 2))
    elif age is not None and age >= 65:
        factors.append(("Age 65-74", 1))
    if patient.get("gender") == "female":
        factors.append(("Female sex", 1))
    recorded = [c for c in conditions if is_recorded(c)]
    for value_set, points in (
        (vs.HEART_FAILURE, 1),
        (vs.HYPERTENSION, 1),
        (vs.DIABETES, 1),
        (vs.STROKE_TIA_THROMBOEMBOLISM, 2),
        (vs.VASCULAR_DISEASE, 1),
    ):
        if any(value_set.matches(c.get("code")) for c in recorded):
            factors.append((value_set.name, points))
    return Score(sum(p for _, p in factors), factors)


class Cha2ds2VascService(CdsService):
    id = "cha2ds2-vasc"
    hook = "patient-view"
    title = "CHA2DS2-VASc stroke risk in atrial fibrillation"
    description = (
        "Calculates the CHA2DS2-VASc score for patients with atrial fibrillation and flags when oral "
        "anticoagulation is recommended but not prescribed."
    )
    prefetch = {"patient": PATIENT, "conditions": CONDITIONS, "medications": ACTIVE_MEDICATIONS}

    def evaluate(self, ctx: EvaluationContext) -> list[Card]:
        patient = ctx.first("patient", "Patient")
        conditions = [c for c in ctx.get("conditions", "Condition") if is_recorded(c)]
        if patient is None or not any(vs.ATRIAL_FIBRILLATION.matches(c.get("code")) for c in conditions):
            return []

        score = calculate(patient, conditions, ctx.today)
        breakdown = "\n".join(f"- {label}: +{points}" for label, points in score.factors) or "- No risk factors"
        detail = f"**CHA2DS2-VASc = {score.points}**\n\n{breakdown}"
        anticoagulants = [
            concept_text(medication_concept(m)) for m in ctx.get("medications", "MedicationRequest")
            if is_active_medication(m) and vs.ANTICOAGULANTS.matches(medication_concept(m))
        ]
        links = [link("AF guideline (2023)", GUIDELINE)]
        age_known = age_years(patient.get("birthDate"), ctx.today) is not None
        if not age_known:
            detail += "\n\nDate of birth is missing: age may add up to 2 points."

        if anticoagulants:
            return [card(
                f"CHA2DS2-VASc {score.points}: on anticoagulation ({anticoagulants[0]})",
                "info", SOURCE, detail + "\n\nPatient already has an active oral anticoagulant.", links=links,
            )]
        # thresholds: men >= 2 / women >= 3 (i.e. >= 2 points excluding sex) -> recommended;
        # men 1 / women 2 -> reasonable to consider.
        if score.points_without_sex >= 2:
            return [card(
                f"CHA2DS2-VASc {score.points}: oral anticoagulation recommended, none prescribed",
                "warning", SOURCE,
                detail + "\n\nAnticoagulation is recommended to reduce stroke risk unless contraindicated. "
                "Assess bleeding risk before starting.",
                links=links,
            )]
        if not age_known:
            return [card(
                f"CHA2DS2-VASc at least {score.points}: date of birth missing, score is incomplete",
                "warning", SOURCE, detail, links=links,
            )]
        if score.points_without_sex == 1:
            return [card(
                f"CHA2DS2-VASc {score.points}: consider oral anticoagulation",
                "info", SOURCE, detail + "\n\nAnticoagulation is reasonable to consider (shared decision).",
                links=links,
            )]
        return [card(
            f"CHA2DS2-VASc {score.points}: low stroke risk", "info", SOURCE,
            detail + "\n\nAnticoagulation is not routinely recommended at this score.", links=links,
        )]
