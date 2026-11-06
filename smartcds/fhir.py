"""Small async FHIR R4 reader used by both the CDS service (prefetch fallback) and the SMART app."""

from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

import httpx

Resource = dict[str, Any]


class FhirError(Exception):
    pass


def resources(data: Any) -> list[Resource]:
    """Flatten a Bundle, a single resource or None into a list of resources."""
    if not isinstance(data, dict):
        return []
    if data.get("resourceType") == "Bundle":
        out = []
        for entry in data.get("entry") or []:
            resource = entry.get("resource") if isinstance(entry, dict) else None
            if not isinstance(resource, dict):
                continue
            if (entry.get("search") or {}).get("mode") == "outcome":
                continue
            out.append(resource)
        return out
    return [data] if "resourceType" in data else []


class FhirReader:
    def __init__(self, client: httpx.AsyncClient, base_url: str, authorization: str | None = None,
                 max_pages: int = 5) -> None:
        self.client = client
        self.base_url = base_url.rstrip("/")
        self.headers = {"Accept": "application/fhir+json"}
        if authorization:
            self.headers["Authorization"] = authorization
        self.max_pages = max_pages

    def _url(self, path: str) -> str:
        if path.startswith(("http://", "https://")):
            # Paging links may look like "https://host/fhir/..." or "https://host/fhir?_getpages=...".
            base, link = urlsplit(self.base_url), urlsplit(path)
            base_path = base.path.rstrip("/")
            same_server = (link.scheme, link.netloc) == (base.scheme, base.netloc)
            if not same_server or not (link.path.rstrip("/") == base_path or link.path.startswith(base_path + "/")):
                raise FhirError("Refusing to follow a link outside the FHIR server")
            return path
        return f"{self.base_url}/{path.lstrip('/')}"

    async def read(self, path: str) -> Resource | None:
        try:
            response = await self.client.get(self._url(path), headers=self.headers)
        except httpx.HTTPError as exc:
            raise FhirError(f"FHIR server unreachable ({type(exc).__name__})") from exc
        if response.status_code == 404:
            return None
        if response.status_code >= 400:
            resource_type = path.split("/")[0].split("?")[0]
            raise FhirError(f"FHIR request for {resource_type} failed (HTTP {response.status_code})")
        try:
            return response.json()
        except ValueError as exc:
            raise FhirError("FHIR server returned invalid JSON") from exc

    async def search(self, path: str) -> list[Resource]:
        """Read a resource or search, following Bundle 'next' links up to max_pages."""
        data = await self.read(path)
        found = resources(data)
        pages = 1
        while isinstance(data, dict) and data.get("resourceType") == "Bundle" and pages < self.max_pages:
            next_url = next((link.get("url") for link in data.get("link") or [] if link.get("relation") == "next"),
                            None)
            if not next_url:
                break
            data = await self.read(next_url)
            found += resources(data)
            pages += 1
        return found
