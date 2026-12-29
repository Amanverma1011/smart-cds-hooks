"""Tests of the FHIR reader and paging.

Created On 6 November 2026
"""

import asyncio

import httpx
import pytest
from factories import bundle, condition

from smartcds.fhir import FhirError, FhirReader, resources

BASE = "https://fhir.test/r4"


def paged_handler(next_url):
    def handler(request: httpx.Request) -> httpx.Response:
        if "_getpages" in str(request.url) or "page=2" in str(request.url):
            return httpx.Response(200, json=bundle(condition("I10")))
        page = bundle(condition("E11.9"))
        page["link"] = [{"relation": "next", "url": next_url}]
        return httpx.Response(200, json=page)
    return handler


async def search(next_url):
    async with httpx.AsyncClient(transport=httpx.MockTransport(paged_handler(next_url))) as client:
        return await FhirReader(client, BASE).search("Condition?patient=p1")


@pytest.mark.parametrize("next_url", [
    f"{BASE}/Condition?patient=p1&page=2",
    f"{BASE}?_getpages=abc&_getpagesoffset=50",   # hapi-style paging link (seen on the smart sandbox)
])
def test_follows_paging_links_on_same_server(next_url):
    assert len(asyncio.run(search(next_url))) == 2


@pytest.mark.parametrize("next_url", [
    "https://evil.test/r4?_getpages=abc",
    "https://fhir.test/r4-other/Condition?page=2",
    "http://fhir.test/r4/Condition?page=2",
])
def test_refuses_paging_links_to_other_servers(next_url):
    with pytest.raises(FhirError):
        asyncio.run(search(next_url))


def test_resources_skips_outcomes_and_handles_single_resources():
    data = bundle(condition("I10"))
    data["entry"].append({"resource": {"resourceType": "OperationOutcome"}, "search": {"mode": "outcome"}})
    assert [r["resourceType"] for r in resources(data)] == ["Condition"]
    assert resources({"resourceType": "Patient", "id": "p1"})[0]["id"] == "p1"
    assert resources(None) == []
