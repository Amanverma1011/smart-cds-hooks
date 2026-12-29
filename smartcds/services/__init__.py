"""Registry of the CDS services this server exposes.

Created On 6 November 2026
"""

from __future__ import annotations

from .base import CdsService, EvaluationContext
from .care_gaps import CareGapsService
from .cha2ds2vasc import Cha2ds2VascService
from .drug_allergy import DrugAllergyService
from .renal_dosing import RenalDosingService

SERVICES: dict[str, CdsService] = {
    s.id: s for s in (Cha2ds2VascService(), CareGapsService(), DrugAllergyService(), RenalDosingService())
}


def for_hook(hook: str) -> list[CdsService]:
    return [s for s in SERVICES.values() if s.hook == hook]


__all__ = ["SERVICES", "CdsService", "EvaluationContext", "for_hook"]
