"""Drug-allergy interaction check when an order is signed (order-sign).

Created On 6 November 2026
"""

from __future__ import annotations

import re

from .. import terminology as vs
from ..cards import Card, card, not_completed, override_reason, source, suggestion
from ..clinical import (
    RXNORM,
    SNOMED,
    Resource,
    codings,
    concept_text,
    has_code,
    ingredient_words,
    is_active,
    is_identified,
    medication_concept,
    searchable_text,
)
from .base import ALLERGIES, CdsService, EvaluationContext

SOURCE = source("Drug-allergy checker (demo rules)")
ALLERGY_CLASSES = (
    vs.PENICILLINS, vs.CEPHALOSPORINS, vs.CARBAPENEMS, vs.SULFONAMIDES, vs.FLUOROQUINOLONES, vs.MACROLIDES,
    vs.TETRACYCLINES, vs.NSAIDS, vs.COXIBS, vs.ASPIRIN,
)
# classes with known but lower cross-reactivity, in both directions.
CROSS_REACTIVE = {
    frozenset({vs.PENICILLINS.name, vs.CEPHALOSPORINS.name}),
    frozenset({vs.ASPIRIN.name, vs.NSAIDS.name}),
    frozenset({vs.ASPIRIN.name, vs.COXIBS.name}),
    frozenset({vs.NSAIDS.name, vs.COXIBS.name}),
}
NO_KNOWN_ALLERGY = frozenset({"716186003", "409137002"})  # snomed: no known allergy, no known drug allergy
OVERRIDE_REASONS = [
    override_reason("tolerated-previously", "Patient has tolerated this drug before"),
    override_reason("benefit-outweighs-risk", "Benefit outweighs risk"),
    override_reason("allergy-not-confirmed", "Allergy history not confirmed"),
]


def _rxnorm_codes(concept: dict) -> set[str]:
    return {str(c.get("code")) for c in codings(concept) if c.get("system") == RXNORM and c.get("code")}


def _is_an_allergy(allergy: Resource) -> bool:
    """False for records that say there is none, such as "No known drug allergies"."""
    code = allergy.get("code")
    return not has_code(code, NO_KNOWN_ALLERGY, SNOMED) and not re.match(
        r"\s*(no known|no allerg|no drug allerg|nkd?a\b)", searchable_text(code))


def _is_known(concept: dict) -> bool:
    return is_identified(concept) or any(c.matches(concept) for c in ALLERGY_CLASSES)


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
    prefetch = {"allergies": ALLERGIES}

    def applies(self, ctx: EvaluationContext) -> bool:
        return bool(ctx.draft_orders("MedicationRequest"))

    def evaluate(self, ctx: EvaluationContext) -> list[Card]:
        allergies = [a for a in ctx.get("allergies", "AllergyIntolerance") if is_active(a) and _is_an_allergy(a)]
        if not allergies:
            return []
        cards: list[Card] = []
        unclear = []
        if not all(_is_known(a.get("code") or {}) for a in allergies):
            unclear.append("A recorded allergy has no readable name.")
        for order in ctx.draft_orders("MedicationRequest"):
            drug = medication_concept(order)
            match = self._find_match(drug, allergies)
            if match:
                cards.append(self._card(order, drug, *match))
            elif not _is_known(drug):
                unclear.append("An ordered medication has no readable name.")
        if unclear:
            cards.append(not_completed("Drug allergies", " ".join(dict.fromkeys(unclear)), SOURCE))
        return cards

    @staticmethod
    def _find_match(drug: dict, allergies: list[Resource]) -> tuple[Resource, str, str] | None:
        """Return (allergy, indicator, reason) for the most serious match."""
        best: tuple[Resource, str, str] | None = None
        for allergy in allergies:
            allergen = allergy.get("code") or {}
            # allergies are usually coded by ingredient and orders by product, so names are compared too.
            if _rxnorm_codes(drug) & _rxnorm_codes(allergen) or ingredient_words(drug) & ingredient_words(allergen):
                return allergy, "critical", "same medication"
            for cls in ALLERGY_CLASSES:
                if not cls.matches(allergen):
                    continue
                if cls.matches(drug):
                    return allergy, "critical", f"both are {cls.name}s"
                for other in ALLERGY_CLASSES:
                    if frozenset({cls.name, other.name}) in CROSS_REACTIVE and other.matches(drug) and best is None:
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
