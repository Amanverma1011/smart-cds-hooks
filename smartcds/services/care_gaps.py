"""Diabetes and hypertension care gaps (patient-view).

Created On 6 November 2026
"""

from __future__ import annotations

from datetime import date, datetime

from .. import terminology as vs
from ..cards import Card, card, link, source, suggestion
from ..clinical import (
    LOINC,
    Resource,
    component_value,
    days_since,
    has_code,
    is_active,
    newest_value,
    numeric_value,
    observation_time,
    observations_with,
    unit,
)
from .base import CONDITIONS, CdsService, EvaluationContext, Query

ADA = "https://diabetesjournals.org/care/issue/48/Supplement_1"
AHA_BP = "https://www.ahajournals.org/doi/10.1161/HYP.0000000000000065"
HBA1C_INTERVAL_DAYS = 180   # at least twice a year when at goal (ada standards of care)
HBA1C_HIGH = 9.0            # commonly used "poor control" threshold
BP_LOOKBACK_DAYS = 365
BP_SYSTOLIC_LIMIT = 140     # stage 2 / uncontrolled thresholds
BP_DIASTOLIC_LIMIT = 90



def _newest(codes: frozenset[str]) -> Query:
    # one search per kind of result: a patient with hundreds of blood pressures must not push the
    # hba1c off the first page.
    listed = ",".join(f"{LOINC}|{code}" for code in sorted(codes))
    return Query(f"Observation?patient={{{{context.patientId}}}}&code={listed}&_sort=-date&_count=20", newest_only=True)


def hba1c_percent(obs: Resource, value: float) -> float:
    """HbA1c in NGSP %. Many laboratories report IFCC mmol/mol; no real percentage is above 20."""
    return round(0.0915 * value + 2.15, 1) if "mol" in unit(obs).lower() or value > 20 else value


def latest_blood_pressure(observations: list[Resource], today: date) -> tuple[float, float | None, datetime] | None:
    """Return (systolic, diastolic, time) of the newest reading that has a systolic value."""
    for obs in observations_with(observations, {vs.BP_PANEL, vs.SYSTOLIC}):
        when = observation_time(obs)
        panel = has_code(obs.get("code"), {vs.BP_PANEL})
        systolic = component_value(obs, vs.SYSTOLIC) if panel else numeric_value(obs)
        if systolic is None or when is None or days_since(when, today) < -1:
            continue
        same_time = [o for o in observations_with(observations, {vs.DIASTOLIC}) if observation_time(o) == when]
        diastolic = component_value(obs, vs.DIASTOLIC) if panel else next(map(numeric_value, same_time), None)
        return systolic, diastolic, when
    return None


class CareGapsService(CdsService):
    id = "care-gaps"
    hook = "patient-view"
    title = "Diabetes and hypertension care gaps"
    description = "Flags overdue or high HbA1c for patients with diabetes and uncontrolled or missing blood pressure."
    prefetch = {
        "conditions": CONDITIONS,
        "hba1c": _newest(vs.HBA1C),
        "blood_pressure": _newest(frozenset({vs.BP_PANEL, vs.SYSTOLIC, vs.DIASTOLIC})),
    }

    def evaluate(self, ctx: EvaluationContext) -> list[Card]:
        conditions = [c for c in ctx.get("conditions", "Condition") if is_active(c)]
        cards: list[Card] = []
        if any(vs.DIABETES.matches(c.get("code")) for c in conditions):
            cards += self._diabetes(ctx, ctx.get("hba1c", "Observation"))
        if any(vs.HYPERTENSION.matches(c.get("code")) for c in conditions):
            cards += self._hypertension(ctx, ctx.get("blood_pressure", "Observation"))
        return cards

    def _diabetes(self, ctx: EvaluationContext, observations: list[Resource]) -> list[Card]:
        src = source("ADA Standards of Care in Diabetes", ADA)
        newest = newest_value(observations, vs.HBA1C, ctx.today)
        if newest is None or days_since(newest[2], ctx.today) > HBA1C_INTERVAL_DAYS:
            last = "No usable HbA1c result on file."
            if newest:
                last = f"Last HbA1c: {hba1c_percent(*newest[:2]):g}% on {newest[2].date().isoformat()}."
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
        value, when = hba1c_percent(*newest[:2]), newest[2]
        if value >= HBA1C_HIGH:
            return [card(
                f"Diabetes: last HbA1c {value:g}% is {HBA1C_HIGH:g}% or higher", "warning", src,
                f"HbA1c {value:g}% on {when.date().isoformat()}. Review the treatment plan.",
                links=[link("ADA Standards of Care", ADA)],
            )]
        return []

    def _hypertension(self, ctx: EvaluationContext, observations: list[Resource]) -> list[Card]:
        src = source("2017 ACC/AHA High Blood Pressure Guideline", AHA_BP)
        latest = latest_blood_pressure(observations, ctx.today)
        if latest is None or days_since(latest[2], ctx.today) > BP_LOOKBACK_DAYS:
            return [card("Hypertension: no blood pressure recorded in the last 12 months", "info", src)]
        systolic, diastolic, when = latest
        if systolic >= BP_SYSTOLIC_LIMIT or (diastolic is not None and diastolic >= BP_DIASTOLIC_LIMIT):
            reading = f"{systolic:g}/{diastolic:g}" if diastolic is not None else f"{systolic:g}/?"
            return [card(
                f"Hypertension: last BP {reading} mmHg is above goal", "warning", src,
                f"Reading from {when.date().isoformat()}. Consider repeating the measurement and adjusting "
                "therapy.",
                links=[link("ACC/AHA BP guideline", AHA_BP)],
            )]
        return []
