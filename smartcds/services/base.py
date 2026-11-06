"""Base types for CDS services."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

from ..cards import Card
from ..fhir import Resource, resources

PATIENT = "Patient/{{context.patientId}}"
CONDITIONS = "Condition?patient={{context.patientId}}&_count=100"
ACTIVE_MEDICATIONS = "MedicationRequest?patient={{context.patientId}}&status=active&_count=100"


@dataclass
class EvaluationContext:
    hook: str
    context: dict[str, Any]
    data: dict[str, list[Resource]] = field(default_factory=dict)
    today: date = field(default_factory=lambda: datetime.now(UTC).date())

    def get(self, key: str, resource_type: str | None = None) -> list[Resource]:
        items = self.data.get(key, [])
        return [r for r in items if resource_type is None or r.get("resourceType") == resource_type]

    def first(self, key: str, resource_type: str | None = None) -> Resource | None:
        items = self.get(key, resource_type)
        return items[0] if items else None

    @property
    def patient_id(self) -> str:
        return str(self.context.get("patientId", ""))

    def draft_orders(self, resource_type: str = "MedicationRequest") -> list[Resource]:
        return [r for r in resources(self.context.get("draftOrders")) if r.get("resourceType") == resource_type]


class CdsService(ABC):
    id: str
    hook: str
    title: str
    description: str
    prefetch: dict[str, str]

    def definition(self) -> dict[str, Any]:
        return {
            "hook": self.hook,
            "id": self.id,
            "title": self.title,
            "description": self.description,
            "prefetch": dict(self.prefetch),
        }

    @abstractmethod
    def evaluate(self, ctx: EvaluationContext) -> list[Card]:
        """Return CDS cards. Must be a pure function of the context so it is easy to test."""
