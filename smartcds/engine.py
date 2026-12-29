"""Run one CDS service: collect its data, evaluate the rule, and say so if it could not be done.

The rule for everything here: an empty list of cards means "checked, nothing found". In every other
case the clinician gets a card that says the check was not completed.

Created On 6 November 2026
"""

from __future__ import annotations

import asyncio
import logging
import re
import traceback
from dataclasses import dataclass
from typing import Any

from .cards import Card, not_completed
from .clinical import IncompleteData, Resource, check_patient, read_bundle
from .fhir import FhirReader
from .services import CdsService, EvaluationContext
from .services.base import Query

logger = logging.getLogger("smartcds.engine")

_TOKEN = re.compile(r"\{\{\s*([A-Za-z0-9_.]+)\s*\}\}")
_SAFE_ID = re.compile(r"[A-Za-z0-9\-.]{1,64}")  # fhir id rules; also blocks url injection
_USER_TOKENS = {
    "userPractitionerId": "Practitioner",
    "userPractitionerRoleId": "PractitionerRole",
    "userPatientId": "Patient",
    "userRelatedPersonId": "RelatedPerson",
}


class PrefetchUnavailable(Exception):
    """Required data was not prefetched and there is no FHIR server to fetch it from."""


class TemplateError(ValueError):
    """The request itself is wrong. Trying again will not help."""


@dataclass(frozen=True)
class Outcome:
    cards: list[Card]
    problem: str | None = None
    """Why the check was not completed. Contains no patient data."""


def is_safe_id(value: Any) -> bool:
    return isinstance(value, str) and _SAFE_ID.fullmatch(value) is not None


def render_template(template: str, context: dict[str, Any]) -> str:
    def replace(match: re.Match[str]) -> str:
        token = match.group(1)
        if token.startswith("context."):
            value = context.get(token.removeprefix("context."))
        elif token in _USER_TOKENS:
            kind, _, ident = str(context.get("userId", "")).partition("/")
            value = ident if kind == _USER_TOKENS[token] else None
        else:
            raise TemplateError(f"Unknown prefetch token {token}")
        if not is_safe_id(value):
            raise TemplateError(f"Prefetch token {token} is missing or not a valid FHIR id")
        return str(value)

    return _TOKEN.sub(replace, template)


async def fetch(reader: FhirReader, query: Query, context: dict[str, Any]) -> list[Resource]:
    path = render_template(query.template, context)
    items = await reader.search(path, query.newest_only) if query.is_search else [await reader.read(path)]
    check_patient(items, context["patientId"])
    return items


def _read_prefetch(query: Query, value: Any, patient_id: str) -> list[Resource]:
    if query.is_search:
        items, next_url = read_bundle(value)
        total = value.get("total")
        if not query.newest_only and (next_url or (isinstance(total, int) and total > len(items))):
            raise IncompleteData("the EHR sent only part of the data")
    elif isinstance(value, dict) and value.get("resourceType") == query.resource_type:
        items = [value]
    else:
        raise IncompleteData("the EHR sent something else than was asked for")
    check_patient(items, patient_id)
    return items


async def gather_data(queries: dict[str, Query], context: dict[str, Any], prefetch: dict[str, Any] | None,
                      reader: FhirReader | None) -> dict[str, list[Resource]]:
    """Use what the EHR sent. Fetch what is missing or not usable."""
    prefetch = prefetch or {}

    async def load(key: str, query: Query) -> list[Resource]:
        value = prefetch.get(key)
        if value is not None:
            try:
                return _read_prefetch(query, value, context["patientId"])
            except IncompleteData:
                if reader is None:
                    raise
        if reader is None:
            raise PrefetchUnavailable(key)
        return await fetch(reader, query, context)

    results = await asyncio.gather(*(load(key, query) for key, query in queries.items()))
    return dict(zip(queries, results, strict=True))


async def run(service: CdsService, context: dict[str, Any], prefetch: dict[str, Any] | None,
              reader: FhirReader | None, deadline_seconds: float,
              known: dict[str, list[Resource]] | None = None) -> Outcome:
    """`known` is data that was already loaded and checked, for the SMART app."""
    if not is_safe_id(context.get("patientId")):
        raise TemplateError("context.patientId is missing or not a valid FHIR id")
    orders = context.get("draftOrders")
    if service.hook == "order-sign" and not (isinstance(orders, dict) and orders.get("resourceType") == "Bundle"):
        raise TemplateError("context.draftOrders must be a Bundle")
    known = known or {}
    queries = {key: query for key, query in service.prefetch.items() if key not in known}
    try:
        if not service.applies(EvaluationContext(service.hook, context)):
            return Outcome([])
        async with asyncio.timeout(deadline_seconds):
            data = await gather_data(queries, context, prefetch, reader)
        return Outcome(service.evaluate(EvaluationContext(service.hook, context, {**known, **data})))
    except (TemplateError, PrefetchUnavailable):
        raise
    except IncompleteData as exc:
        problem = str(exc)
    except TimeoutError:
        problem = f"no answer within {deadline_seconds:g} seconds"
    except Exception as exc:
        # a record in a shape nobody expected. its content could be patient data, so only the
        # type and place of the error are logged.
        place = traceback.extract_tb(exc.__traceback__)[-1]
        problem = "a record could not be read"
        logger.error("service=%s failed: %s at %s:%s", service.id, type(exc).__name__, place.name, place.lineno)
    logger.warning("service=%s not completed: %s", service.id, problem)
    return Outcome([not_completed(service.title, f"Reason: {problem}.")], problem)
