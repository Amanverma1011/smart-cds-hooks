"""FastAPI application: CDS Hooks service + SMART app in one deployable.

Created On 6 November 2026
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx
from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse
from sqlalchemy.exc import SQLAlchemyError

from . import __version__, feedback, views
from .config import Settings
from .observability import RequestMiddleware, quiet_libraries
from .routes_app import router as app_router
from .routes_cds import router as cds_router
from .security import JwtVerifier
from .storage import MemoryStore, RedisStore, StorageError, Store, Vault

logger = logging.getLogger("smartcds")


def create_app(settings: Settings | None = None, transport: httpx.AsyncBaseTransport | None = None) -> FastAPI:
    """``transport`` lets tests replace all outbound HTTP (FHIR, OAuth, JWKS) with a mock."""
    settings = settings or Settings.from_env()
    quiet_libraries()
    store: Store = RedisStore(settings.redis_url) if settings.redis_url else MemoryStore()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.http = httpx.AsyncClient(timeout=settings.http_timeout_seconds, transport=transport,
                                           follow_redirects=False, trust_env=transport is None)
        yield
        await app.state.http.aclose()
        await store.close()
        app.state.database.dispose()

    app = FastAPI(
        title="SMART on FHIR + CDS Hooks",
        version=__version__,
        description="CDS Hooks 2.0 decision support service and a SMART App Launch (PKCE) patient app.",
        lifespan=lifespan,
        docs_url=None if settings.production else "/docs",
        redoc_url=None,
        openapi_url=None if settings.production else "/openapi.json",
    )
    app.state.settings = settings
    app.state.vault = Vault(store, settings.session_keys)
    app.state.jwt_verifier = JwtVerifier(settings.cds_trusted_issuers, store)
    app.state.database = feedback.make_engine(settings.database_url)

    # cds hooks clients can run in the browser (e.g. the cds hooks sandbox), so cors is supported.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.cors_origins),
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type"],
    )
    app.add_middleware(RequestMiddleware, max_body_bytes=settings.max_body_bytes, https=settings.secure_cookies)
    app.include_router(cds_router)
    app.include_router(app_router)

    @app.exception_handler(StorageError)
    async def storage_down(_: Request, exc: StorageError) -> JSONResponse:
        # without the store a used token cannot be recognised, so the request is refused.
        logger.error("shared storage is not available: %s", exc)
        return JSONResponse({"error": "Temporarily unavailable"}, 503, headers={"Retry-After": "5"})

    @app.exception_handler(RequestValidationError)
    async def invalid(_: Request, exc: RequestValidationError) -> JSONResponse:
        # say where, but do not send the value back: it may be patient data.
        problems = [{"at": ".".join(map(str, e["loc"])), "problem": e["type"]} for e in exc.errors()[:10]]
        return JSONResponse({"error": "Invalid request", "problems": problems}, 422)

    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    async def home() -> str:
        return views.home(settings.public_base_url, docs=not settings.production)

    @app.get("/health", include_in_schema=False)  # the former address
    @app.get("/livez", tags=["Ops"])
    async def livez() -> dict[str, Any]:
        """Is the process alive? Looks at nothing else: a restart does not repair Redis."""
        return {"status": "ok", "version": __version__}

    @app.get("/readyz", tags=["Ops"])
    async def readyz() -> JSONResponse:
        """Can it do its work? The database only takes feedback, so it does not make this fail."""
        checks = {"storage": "ok", "database": "ok"}
        try:
            await store.ping()
        except StorageError:
            checks["storage"] = "down"
        try:
            await run_in_threadpool(feedback.ping, app.state.database)
        except SQLAlchemyError:
            checks["database"] = "down"
        return JSONResponse(checks, 200 if checks["storage"] == "ok" else 503)

    return app
