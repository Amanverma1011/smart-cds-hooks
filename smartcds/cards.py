"""Builders for CDS Hooks 2.0 cards, suggestions and links.

Created On 6 November 2026
"""

from __future__ import annotations

import uuid
from typing import Any

Card = dict[str, Any]

OVERRIDE_SYSTEM = "https://github.com/Amanverma1011/smart-cds-hooks/override-reason"


def source(label: str, url: str | None = None) -> dict[str, str]:
    result = {"label": label}
    if url:
        result["url"] = url
    return result


def link(label: str, url: str) -> dict[str, str]:
    return {"label": label, "url": url, "type": "absolute"}


def suggestion(label: str, actions: list[dict[str, Any]], recommended: bool = False) -> dict[str, Any]:
    return {"label": label, "uuid": str(uuid.uuid4()), "isRecommended": recommended, "actions": actions}


def override_reason(code: str, display: str) -> dict[str, str]:
    return {"system": OVERRIDE_SYSTEM, "code": code, "display": display}


def not_completed(title: str, reason: str, src: dict[str, str] | None = None) -> Card:
    """Shown when a check could not be done. Silence would read as "nothing found"."""
    return card(f"{title}: check not completed", "warning", src or source("smart-cds-hooks"),
                f"{reason} This is not an all-clear. Please check manually.")


def card(
    summary: str,
    indicator: str,
    src: dict[str, str],
    detail: str = "",
    suggestions: list[dict[str, Any]] | None = None,
    links: list[dict[str, str]] | None = None,
    override_reasons: list[dict[str, str]] | None = None,
) -> Card:
    if indicator not in ("info", "warning", "critical"):
        raise ValueError(f"invalid indicator {indicator}")
    result: Card = {
        "uuid": str(uuid.uuid4()),
        "summary": summary if len(summary) < 140 else summary[:139] + "…",  # spec: under 140 characters
        "indicator": indicator,
        "source": src,
    }
    if detail:
        result["detail"] = detail
    if suggestions:
        result["suggestions"] = suggestions
        result["selectionBehavior"] = "at-most-one"
    if override_reasons:
        result["overrideReasons"] = override_reasons
    if links:
        result["links"] = links
    return result
