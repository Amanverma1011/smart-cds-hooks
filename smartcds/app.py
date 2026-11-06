"""FastAPI application: CDS Hooks service + SMART app in one deployable."""

from __future__ import annotations

from collections import Counter
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse

from . import __version__, views
from .config import Settings
from .routes_app import router as app_router
from .routes_cds import router as cds_router
from .security import JwtVerifier
from .smart import SessionStore


def create_app(settings: Settings | None = None, transport: httpx.AsyncBaseTransport | None = None) -> FastAPI:
    """``transport`` lets tests replace all outbound HTTP (FHIR, OAuth, JWKS) with a mock."""
    settings = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.http = httpx.AsyncClient(timeout=settings.http_timeout_seconds, transport=transport,
                                           follow_redirects=False)
        yield
        await app.state.http.aclose()

    app = FastAPI(
        title="SMART on FHIR + CDS Hooks",
        version=__version__,
        description="CDS Hooks 2.0 decision support service and a SMART App Launch (PKCE) patient app.",
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.sessions = SessionStore(settings.session_ttl_seconds)
    app.state.jwt_verifier = JwtVerifier(settings.cds_trusted_issuers)
    app.state.metrics = Counter()
    app.state.feedback = []

    # CDS Hooks clients often run in the browser (e.g. the CDS Hooks sandbox), so CORS is required.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.cors_origins),
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type"],
    )
    app.include_router(cds_router)
    app.include_router(app_router)

    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    async def home() -> str:
        return views.home(settings.public_base_url)

    @app.get("/health", tags=["Ops"])
    async def health() -> dict[str, Any]:
        return {"status": "ok", "version": __version__, "jwt_required": settings.cds_require_jwt}

    @app.get("/metrics", tags=["Ops"])
    async def metrics() -> dict[str, int]:
        return dict(app.state.metrics)

    return app
