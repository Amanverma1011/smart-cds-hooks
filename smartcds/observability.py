"""Metrics, logs, and the middleware every request passes through.

Created On 29 December 2026
"""

from __future__ import annotations

import contextvars
import json
import logging
import re
import time
import uuid
from datetime import UTC, datetime
from typing import Any

from prometheus_client import Counter, Histogram
from starlette.datastructures import Headers, MutableHeaders
from starlette.exceptions import HTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

CHECKS = Counter("smartcds_checks_total", "CDS service calls", ["service", "result"])  # completed, not_completed
CARDS = Counter("smartcds_cards_total", "Cards returned", ["service", "indicator"])
FEEDBACK = Counter("smartcds_feedback_total", "Feedback received", ["service", "outcome"])
AUTH_FAILURES = Counter("smartcds_auth_failures_total", "Rejected CDS Hooks tokens")
LATENCY = Histogram("smartcds_request_seconds", "Request time", ["method", "route", "status"],
                    buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10))

request_id: contextvars.ContextVar[str | None] = contextvars.ContextVar("request_id", default=None)
logger = logging.getLogger("smartcds.http")


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, Any] = {
            "at": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname, "logger": record.name, "message": record.getMessage(),
        }
        if rid := request_id.get():
            entry["request_id"] = rid
        if record.exc_info and record.exc_info[0]:
            # the text of an exception can contain patient data. its type and place cannot.
            entry["exception"] = record.exc_info[0].__name__
            trace, places = record.exc_info[2], []
            while trace:
                places.append(f"{trace.tb_frame.f_code.co_filename}:{trace.tb_lineno}")
                trace = trace.tb_next
            entry["trace"] = places[-8:]
        return json.dumps(entry)


def quiet_libraries() -> None:
    """httpx logs every address it calls, and a FHIR address contains the patient's id."""
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)


def configure_logging(level: str) -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    logging.basicConfig(level=level.upper(), handlers=[handler], force=True)
    quiet_libraries()


class RequestMiddleware:
    """Request id, size limit, security headers, one log line and one measurement per request.

    The log line has the route, never the address: the address of the OAuth callback contains the
    authorization code.
    """

    def __init__(self, app: ASGIApp, max_body_bytes: int, https: bool) -> None:
        self.app, self.max_body_bytes, self.https = app, max_body_bytes, https

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        given = Headers(scope=scope).get("x-request-id", "")
        rid = given if re.fullmatch(r"[A-Za-z0-9-]{8,64}", given) else uuid.uuid4().hex
        token = request_id.set(rid)
        began, status, size = time.perf_counter(), 500, 0

        async def limited() -> Message:
            nonlocal size
            message = await receive()
            size += len(message.get("body", b""))
            if size > self.max_body_bytes:
                raise HTTPException(413, "Request is too large")
            return message

        async def with_headers(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                headers = MutableHeaders(scope=message)
                headers["X-Request-Id"] = rid
                headers.setdefault("Cache-Control", "no-store")
                headers.setdefault("X-Content-Type-Options", "nosniff")
                if self.https:
                    headers["Strict-Transport-Security"] = "max-age=31536000"
            await send(message)

        try:
            await self.app(scope, limited, with_headers)
        finally:
            seconds = time.perf_counter() - began
            route = getattr(scope.get("route"), "path", "none")
            LATENCY.labels(scope["method"], route, status).observe(seconds)
            logger.info("%s %s %s %.0fms", scope["method"], route, status, seconds * 1000)
            request_id.reset(token)
