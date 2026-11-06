"""Resolve prefetch data for a CDS Hooks request: use what the EHR sent, fetch the rest from FHIR."""

from __future__ import annotations

import re
from typing import Any

from .fhir import FhirReader, Resource, resources
from .services import CdsService

_TOKEN = re.compile(r"\{\{\s*([A-Za-z0-9_.]+)\s*\}\}")
_SAFE_ID = re.compile(r"^[A-Za-z0-9\-.]{1,64}$")  # FHIR id rules; also blocks URL injection
_USER_TOKENS = {
    "userPractitionerId": "Practitioner",
    "userPractitionerRoleId": "PractitionerRole",
    "userPatientId": "Patient",
    "userRelatedPersonId": "RelatedPerson",
}


class PrefetchUnavailable(Exception):
    """Required data was not prefetched and there is no FHIR server to fetch it from."""


class TemplateError(ValueError):
    pass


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
        if not isinstance(value, str) or not _SAFE_ID.match(value):
            raise TemplateError(f"Prefetch token {token} is missing or not a valid FHIR id")
        return value

    return _TOKEN.sub(replace, template)


async def gather_data(
    service: CdsService,
    context: dict[str, Any],
    prefetch: dict[str, Any] | None,
    reader: FhirReader | None,
) -> dict[str, list[Resource]]:
    data: dict[str, list[Resource]] = {}
    prefetch = prefetch or {}
    for key, template in service.prefetch.items():
        if prefetch.get(key) is not None:
            data[key] = resources(prefetch[key])
            continue
        if reader is None:
            raise PrefetchUnavailable(key)
        data[key] = await reader.search(render_template(template, context))
    return data
