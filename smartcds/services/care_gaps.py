"""Diabetes and hypertension care gaps (patient-view)."""

from __future__ import annotations

from .. import terminology as vs
from ..cards import Card, card, link, source, suggestion
from ..clinical import (
    LOINC,
    Resource,
    component_value,
    days_since,
    has_code,
    is_active,
    numeric_value,
    observation_time,
    observations_with,
)
from .base import CONDITIONS, PATIENT, CdsService, EvaluationContext

ADA = "https://diabetesjournals.org/care/issue/48/Supplement_1"
AHA_BP = "https://www.ahajournals.org/doi/10.1161/HYP.0000000000000065"
HBA1C_INTERVAL_DAYS = 180   # at least twice a year when at goal (ADA Standards of Care)
HBA1C_HIGH = 9.0            # commonly used "poor control" threshold
BP_LOOKBACK_DAYS = 365
BP_SYSTOLIC_LIMIT = 140     # stage 2 / uncontrolled thresholds
BP_DIASTOLIC_LIMIT = 90

OBSERVATIONS = (
    "Observation?patient={{context.patientId}}&code="
    + ",".join(f"{LOINC}|{code}" for code in sorted({*vs.HBA1C, vs.BP_PANEL, vs.SYSTOLIC, vs.DIASTOLIC}))
    + "&_sort=-date&_count=50"
)


def latest_blood_pressure(observations: list[Resource]) -> tuple[float | None, float | None, Resource | None]:
    """Return (systolic, diastolic, observation) from the newest BP panel or standalone reading."""
    candidates = observations_with(observations, {vs.BP_PANEL, vs.SYSTOLIC})
    if not candidates:
        return None, None, None
    newest = candidates[0]
    if has_code(newest.get("code"), {vs.BP_PANEL}):
        return component_value(newest, vs.SYSTOLIC), component_value(newest, vs.DIASTOLIC), newest
    diastolic = next(
        (numeric_value(o) for o in observations_with(observations, {vs.DIASTOLIC})
         if observation_time(o) == observation_time(newest)),
        None,
    )
    return numeric_value(newest), diastolic, newest


class CareGapsService(CdsService):
    id = "care-gaps"
    hook = "patient-view"
    title = "Diabetes and hypertension care gaps"
    description = "Flags overdue or high HbA1c for patients with diabetes and uncontrolled or missing blood pressure."
    prefetch = {"patient": PATIENT, "conditions": CONDITIONS, "observations": OBSERVATIONS}

    def evaluate(self, ctx: EvaluationContext) -> list[Card]:
        conditions = [c for c in ctx.get("conditions", "Condition") if is_active(c)]
        observations = ctx.get("observations", "Observation")
        cards: list[Card] = []
        if any(vs.DIABETES.matches(c.get("code")) for c in conditions):
            cards += self._diabetes(ctx, observations)
        if any(vs.HYPERTENSION.matches(c.get("code")) for c in conditions):
            cards += self._hypertension(ctx, observations)
        return cards

    def _diabetes(self, ctx: EvaluationContext, observations: list[Resource]) -> list[Card]:
        src = source("ADA Standards of Care in Diabetes", ADA)
        results = observations_with(observations, vs.HBA1C)
        latest = results[0] if results else None
        when = observation_time(latest) if latest else None
        value = numeric_value(latest) if latest else None

        if when is None or days_since(when, ctx.today) > HBA1C_INTERVAL_DAYS:
            last = f"Last HbA1c: {value}% on {when.date().isoformat()}." if when and value is not None else (
                "No HbA1c result on file.")
            order = {
                "type": "create",
                "description": "Order HbA1c",
                "resource": {
                    "resourceType": "ServiceRequest",
                    "status": "draft",
                    "intent": "proposal",
                    "code": {"coding": [{"system": LOINC, "code": "4548-4",
                                         "display": "Hemoglobin A1c/Hemoglobin.total in Blood"}]},
                    "subject": {"reference": f"Patient/{ctx.patient_id}"},
                },
            }
            return [card(
                "Diabetes: HbA1c overdue (none in the last 6 months)", "warning", src,
                f"{last} HbA1c should be checked at least every 6 months.",
                suggestions=[suggestion("Order HbA1c", [order], recommended=True)],
                links=[link("ADA Standards of Care", ADA)],
            )]
        if value is not None and value >= HBA1C_HIGH:
            return [card(
                f"Diabetes: last HbA1c {value}% is above {HBA1C_HIGH:g}%", "warning", src,
                f"HbA1c {value}% on {when.date().isoformat()}. Review the treatment plan.",
                links=[link("ADA Standards of Care", ADA)],
            )]
        return []

    def _hypertension(self, ctx: EvaluationContext, observations: list[Resource]) -> list[Card]:
        src = source("2017 ACC/AHA High Blood Pressure Guideline", AHA_BP)
        systolic, diastolic, obs = latest_blood_pressure(observations)
        when = observation_time(obs) if obs else None
        if when is None or systolic is None or days_since(when, ctx.today) > BP_LOOKBACK_DAYS:
            return [card("Hypertension: no blood pressure recorded in the last 12 months", "info", src)]
        if systolic >= BP_SYSTOLIC_LIMIT or (diastolic is not None and diastolic >= BP_DIASTOLIC_LIMIT):
            reading = f"{systolic:g}/{diastolic:g}" if diastolic is not None else f"{systolic:g}/?"
            return [card(
                f"Hypertension: last BP {reading} mmHg is above goal", "warning", src,
                f"Reading from {when.date().isoformat()}. Consider repeating the measurement and adjusting "
                "therapy.",
                links=[link("ACC/AHA BP guideline", AHA_BP)],
            )]
        return []
