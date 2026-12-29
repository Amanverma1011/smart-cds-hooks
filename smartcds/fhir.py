"""Async FHIR R4 reader. Every answer that is not clearly complete is an error.

Created On 6 November 2026
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlsplit

import httpx

from .clinical import IncompleteData, Resource, read_bundle, resources

__all__ = ["FhirError", "FhirReader", "Resource", "is_plain_url", "resources"]

_HEADER_SAFE = re.compile(r"[\x21-\x7e]+( [\x21-\x7e]+)?")


class FhirError(IncompleteData):
    pass


def is_plain_url(url: str) -> bool:
    """A base URL that means what it looks like: no dot segments, escapes, credentials or query."""
    try:
        parts = urlsplit(url)
        _ = parts.port
    except ValueError:
        return False
    return (parts.scheme in ("http", "https") and bool(parts.hostname) and "@" not in parts.netloc
            and re.fullmatch(r"[A-Za-z0-9:/._~\[\]-]+", url) is not None
            and not {".", ".."} & set(parts.path.split("/")))


class FhirReader:
    def __init__(self, client: httpx.AsyncClient, base_url: str, authorization: str | None = None,
                 max_pages: int = 10) -> None:
        self.client = client
        self.base_url = base_url.rstrip("/")
        self.headers = {"Accept": "application/fhir+json"}
        if authorization:
            if not _HEADER_SAFE.fullmatch(authorization):
                raise FhirError("The access token is not valid")
            self.headers["Authorization"] = authorization
        self.max_pages = max_pages

    def _url(self, path: str) -> str:
        if path.startswith(("http://", "https://")):
            # paging links may look like "https://host/fhir/..." or "https://host/fhir?_getpages=...".
            base, link = urlsplit(self.base_url), urlsplit(path)
            base_path = base.path.rstrip("/")
            same_server = (link.scheme, link.netloc) == (base.scheme, base.netloc)
            inside = link.path.rstrip("/") == base_path or link.path.startswith(base_path + "/")
            if not same_server or not inside or not is_plain_url(f"{link.scheme}://{link.netloc}{link.path}"):
                raise FhirError("Refusing to follow a link outside the FHIR server")
            return path
        return f"{self.base_url}/{path.lstrip('/')}"

    async def _get(self, path: str) -> Any:
        kind = re.split(r"[/?]", path, maxsplit=1)[0] if not path.startswith("http") else "next page"
        try:
            response = await self.client.get(self._url(path), headers=self.headers)
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            raise FhirError(f"FHIR server unreachable ({type(exc).__name__})") from exc
        if response.status_code != 200:
            raise FhirError(f"FHIR request for {kind} failed (HTTP {response.status_code})")
        try:
            return response.json()
        except ValueError as exc:
            raise FhirError("FHIR server returned invalid JSON") from exc

    async def read(self, path: str) -> Resource:
        """Read one resource, such as "Patient/123"."""
        data = await self._get(path)
        if not isinstance(data, dict) or data.get("resourceType") != path.split("/")[0]:
            raise FhirError("FHIR server returned something else than was asked for")
        return data

    async def search(self, path: str, newest_only: bool = False) -> list[Resource]:
        """Search and follow paging links. Raises rather than return part of the results, unless
        `newest_only` says that the first page is enough."""
        found: list[Resource] = []
        next_url: str | None = path
        for _ in range(self.max_pages):
            assert next_url is not None
            try:
                page, next_url = read_bundle(await self._get(next_url))
            except FhirError:
                raise
            except IncompleteData as exc:
                raise FhirError(str(exc)) from exc
            found += page
            if newest_only or next_url is None:
                return found
        raise FhirError(f"More than {self.max_pages} pages of results")
