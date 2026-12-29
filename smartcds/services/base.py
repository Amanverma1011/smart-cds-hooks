"""Base types for CDS services.

Created On 6 November 2026
"""

from __future__ import annotations

import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

from ..cards import Card
from ..clinical import IncompleteData, Resource, resources


@dataclass(frozen=True)
class Query:
    """A CDS Hooks prefetch template. By default every page is needed. With `newest_only` the
    first page of a newest-first search is enough."""

    template: str
    newest_only: bool = False

    @property
    def resource_type(self) -> str:
        return re.split(r"[/?]", self.template, maxsplit=1)[0]

    @property
    def is_search(self) -> bool:
        return "?" in self.template


PATIENT = Query("Patient/{{context.patientId}}")
CONDITIONS = Query("Condition?patient={{context.patientId}}&_count=100")
ACTIVE_MEDICATIONS = Query("MedicationRequest?patient={{context.patientId}}&status=active&_count=100")
ALLERGIES = Query("AllergyIntolerance?patient={{context.patientId}}&_count=100")


@dataclass
class EvaluationContext:
    hook: str
    context: dict[str, Any]
    data: dict[str, list[Resource]] = field(default_factory=dict)
    today: date = field(default_factory=lambda: datetime.now(UTC).date())

    def get(self, key: str, resource_type: str | None = None) -> list[Resource]:
        if key not in self.data:
            raise IncompleteData(f"{key} was not loaded")
        items = self.data[key]
        return [r for r in items if resource_type is None or r.get("resourceType") == resource_type]

    def first(self, key: str, resource_type: str | None = None) -> Resource | None:
        items = self.get(key, resource_type)
        return items[0] if items else None

    @property
    def patient_id(self) -> str:
        return str(self.context["patientId"])

    def draft_orders(self, resource_type: str = "MedicationRequest") -> list[Resource]:
        return [r for r in resources(self.context.get("draftOrders"))
                if r.get("resourceType") == resource_type and not r.get("doNotPerform")]


class CdsService(ABC):
    id: str
    hook: str
    title: str
    description: str
    prefetch: dict[str, Query]

    def definition(self) -> dict[str, Any]:
        return {
            "hook": self.hook,
            "id": self.id,
            "title": self.title,
            "description": self.description,
            "prefetch": {key: query.template for key, query in self.prefetch.items()},
        }

    def applies(self, ctx: EvaluationContext) -> bool:
        """Is there anything to check? Decided from the request alone, before any data is loaded, so
        that a slow FHIR server never causes a warning about an order this service has no opinion on."""
        return True

    @abstractmethod
    def evaluate(self, ctx: EvaluationContext) -> list[Card]:
        """Return CDS cards. Must be a pure function of the context so it is easy to test."""
