"""Drug-allergy interaction check when an order is signed (order-sign)."""

from __future__ import annotations

from .. import terminology as vs
from ..cards import Card, card, override_reason, source, suggestion
from ..clinical import RXNORM, Resource, codings, concept_text, is_active, medication_concept
from .base import CdsService, EvaluationContext

SOURCE = source("Drug-allergy checker (demo rules)")
ALLERGY_CLASSES = (vs.PENICILLINS, vs.CEPHALOSPORINS, vs.NSAIDS)
# (allergy class, ordered class) pairs with known but lower cross-reactivity.
CROSS_REACTIVE = {(vs.PENICILLINS.name, vs.CEPHALOSPORINS.name)}
OVERRIDE_REASONS = [
    override_reason("tolerated-previously", "Patient has tolerated this drug before"),
    override_reason("benefit-outweighs-risk", "Benefit outweighs risk"),
    override_reason("allergy-not-confirmed", "Allergy history not confirmed"),
]


def _rxnorm_codes(concept: dict) -> set[str]:
    return {str(c.get("code")) for c in codings(concept) if c.get("system") == RXNORM and c.get("code")}


def _reaction_text(allergy: Resource) -> str:
    texts = [
        concept_text(m)
        for reaction in allergy.get("reaction") or []
        for m in reaction.get("manifestation") or []
    ]
    return ", ".join(t for t in texts if t != "Unknown")


class DrugAllergyService(CdsService):
    id = "drug-allergy-check"
    hook = "order-sign"
    title = "Drug-allergy interaction check"
    description = "Warns when a medication being signed matches, or may cross-react with, a recorded allergy."
    prefetch = {"allergies": "AllergyIntolerance?patient={{context.patientId}}&_count=100"}

    def evaluate(self, ctx: EvaluationContext) -> list[Card]:
        allergies = [a for a in ctx.get("allergies", "AllergyIntolerance") if is_active(a)]
        if not allergies:
            return []
        cards: list[Card] = []
        for order in ctx.draft_orders("MedicationRequest"):
            drug = medication_concept(order)
            match = self._find_match(drug, allergies)
            if match:
                cards.append(self._card(order, drug, *match))
        return cards

    @staticmethod
    def _find_match(drug: dict, allergies: list[Resource]) -> tuple[Resource, str, str] | None:
        """Return (allergy, indicator, reason) for the most serious match."""
        best: tuple[Resource, str, str] | None = None
        drug_codes = _rxnorm_codes(drug)
        for allergy in allergies:
            allergen = allergy.get("code")
            if drug_codes & _rxnorm_codes(allergen):
                return allergy, "critical", "same medication"
            for cls in ALLERGY_CLASSES:
                if not cls.matches(allergen):
                    continue
                if cls.matches(drug):
                    return allergy, "critical", f"both are {cls.name}s"
                for other in ALLERGY_CLASSES:
                    if (cls.name, other.name) in CROSS_REACTIVE and other.matches(drug) and best is None:
                        best = (allergy, "warning", f"possible {cls.name}/{other.name} cross-reactivity")
        return best

    @staticmethod
    def _card(order: Resource, drug: dict, allergy: Resource, indicator: str, reason: str) -> Card:
        drug_name = concept_text(drug)
        allergen = concept_text(allergy.get("code"))
        lines = [f"Ordered: **{drug_name}**", f"Recorded allergy: **{allergen}** ({reason})"]
        if reaction := _reaction_text(allergy):
            lines.append(f"Reaction: {reaction}")
        if criticality := allergy.get("criticality"):
            lines.append(f"Criticality: {criticality}")
        suggestions = []
        if order.get("id"):
            suggestions.append(suggestion(
                f"Remove {drug_name} order",
                [{"type": "delete", "description": f"Remove the {drug_name} order",
                  "resourceId": [f"MedicationRequest/{order['id']}"]}],
                recommended=indicator == "critical",
            ))
        prefix = "Allergy" if indicator == "critical" else "Possible allergy"
        return card(
            f"{prefix}: {drug_name} ordered for patient allergic to {allergen}",
            indicator, SOURCE, "\n\n".join(lines),
            suggestions=suggestions or None, override_reasons=OVERRIDE_REASONS,
        )
