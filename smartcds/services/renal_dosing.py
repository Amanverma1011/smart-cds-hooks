"""Kidney-function checks for metformin and NSAID orders (order-sign)."""

from __future__ import annotations

from .. import terminology as vs
from ..cards import Card, card, link, override_reason, source, suggestion
from ..clinical import (
    LOINC,
    Resource,
    concept_text,
    days_since,
    medication_concept,
    numeric_value,
    observation_time,
    observations_with,
)
from .base import CdsService, EvaluationContext

FDA_METFORMIN = "https://www.fda.gov/drugs/drug-safety-and-availability/fda-drug-safety-communication-fda-revises-warnings-regarding-use-diabetes-medicine-metformin-certain"
KDIGO = "https://kdigo.org/guidelines/ckd-evaluation-and-management/"
EGFR_MAX_AGE_DAYS = 90

EGFR_SEARCH = (
    "Observation?patient={{context.patientId}}&code="
    + ",".join(f"{LOINC}|{code}" for code in sorted(vs.EGFR))
    + "&_sort=-date&_count=10"
)


class RenalDosingService(CdsService):
    id = "renal-dosing-check"
    hook = "order-sign"
    title = "Kidney function check for metformin and NSAIDs"
    description = "Uses the latest eGFR to flag metformin and NSAID orders that are contraindicated or need review."
    prefetch = {"egfr": EGFR_SEARCH}

    def evaluate(self, ctx: EvaluationContext) -> list[Card]:
        orders = [
            o for o in ctx.draft_orders("MedicationRequest")
            if vs.METFORMIN.matches(medication_concept(o)) or vs.NSAIDS.matches(medication_concept(o))
        ]
        if not orders:
            return []
        results = observations_with(ctx.get("egfr", "Observation"), vs.EGFR)
        latest: Resource | None = results[0] if results else None
        when = observation_time(latest) if latest else None
        egfr = numeric_value(latest) if latest else None

        if egfr is None or when is None or days_since(when, ctx.today) > EGFR_MAX_AGE_DAYS:
            names = ", ".join(concept_text(medication_concept(o)) for o in orders)
            return [card(
                f"No eGFR in the last {EGFR_MAX_AGE_DAYS} days: check kidney function before signing {names}",
                "info", source("KDIGO CKD guideline", KDIGO),
            )]

        cards = []
        for order in orders:
            drug = medication_concept(order)
            name = concept_text(drug)
            measured = f"eGFR {egfr:g} mL/min/1.73m² on {when.date().isoformat()}"
            if vs.METFORMIN.matches(drug):
                cards += self._metformin(order, name, egfr, measured)
            elif egfr < 30:
                cards.append(card(
                    f"Avoid {name}: eGFR {egfr:g} (severe CKD)", "warning",
                    source("KDIGO CKD guideline", KDIGO),
                    f"{measured}. NSAIDs can worsen kidney function; prefer alternatives.",
                    links=[link("KDIGO CKD guideline", KDIGO)],
                ))
        return cards

    @staticmethod
    def _metformin(order: Resource, name: str, egfr: float, measured: str) -> list[Card]:
        src = source("FDA metformin labeling (2016)", FDA_METFORMIN)
        links = [link("FDA safety communication", FDA_METFORMIN)]
        if egfr < 30:
            suggestions = None
            if order.get("id"):
                suggestions = [suggestion(f"Remove {name} order", [{
                    "type": "delete", "description": f"Remove the {name} order",
                    "resourceId": [f"MedicationRequest/{order['id']}"],
                }], recommended=True)]
            return [card(
                f"Metformin contraindicated: eGFR {egfr:g} (below 30)", "critical", src,
                f"{measured}. Metformin is contraindicated when eGFR is below 30.",
                suggestions=suggestions, links=links,
                override_reasons=[override_reason("benefit-outweighs-risk", "Benefit outweighs risk")],
            )]
        if egfr < 45:
            return [card(
                f"Metformin: eGFR {egfr:g} (30-44), starting is not recommended", "warning", src,
                f"{measured}. Starting metformin is not recommended at eGFR 30-45. If already taking it, "
                "assess benefit and risk and consider a lower dose.",
                links=links,
            )]
        return []
