"""What clinicians did with the cards. Shows which rules are ignored, and so need work.

Free-text comments are not stored: they tend to contain patient data.

Created On 29 December 2026
"""

from __future__ import annotations

from datetime import UTC, datetime
from importlib import resources
from typing import Any, Literal

from alembic import command
from alembic.config import Config
from pydantic import AwareDatetime, BaseModel, Field
from sqlalchemy import Column, DateTime, Engine, MetaData, String, Table, create_engine, func, select
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.pool import StaticPool

metadata = MetaData()
feedback = Table(
    "feedback", metadata,
    Column("card", String(100), primary_key=True),
    Column("outcome_at", DateTime(timezone=True), primary_key=True),
    Column("service", String(100), nullable=False, index=True),
    Column("outcome", String(20), nullable=False),
    Column("override_code", String(100)),
    Column("received_at", DateTime(timezone=True), nullable=False),
)


class ReasonCode(BaseModel):
    code: str = Field(max_length=100)


class OverrideReason(BaseModel):
    reason: ReasonCode | None = None


class FeedbackItem(BaseModel):
    card: str = Field(min_length=1, max_length=100)
    outcome: Literal["accepted", "overridden"]
    outcomeTimestamp: AwareDatetime
    overrideReason: OverrideReason | None = None


def make_engine(url: str | None) -> Engine:
    if url is None:
        engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
        metadata.create_all(engine)
        return engine
    if url.startswith("sqlite"):
        return create_engine(url)
    return create_engine(url, pool_pre_ping=True, connect_args={"connect_timeout": 3})


def migrate(engine: Engine) -> None:
    config = Config()
    config.set_main_option("script_location", str(resources.files("smartcds") / "migrations"))
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "head")


def record(engine: Engine, service: str, items: list[FeedbackItem]) -> int:
    """Store feedback and return how many were new. An EHR may send the same feedback again."""
    now = datetime.now(UTC)
    rows: list[dict[str, Any]] = [{
        "card": i.card, "outcome_at": i.outcomeTimestamp, "service": service, "outcome": i.outcome,
        "override_code": i.overrideReason.reason.code if i.overrideReason and i.overrideReason.reason else None,
        "received_at": now,
    } for i in items]
    dialect = postgresql if engine.dialect.name == "postgresql" else sqlite
    with engine.begin() as connection:
        insert = dialect.insert(feedback).on_conflict_do_nothing().returning(feedback.c.card)
        return sum(len(connection.execute(insert.values(row)).all()) for row in rows)


def report(engine: Engine) -> list[dict[str, Any]]:
    """Per service: how many cards were accepted and overridden."""
    query = select(
        feedback.c.service, func.count().label("total"),
        func.count().filter(feedback.c.outcome == "overridden").label("overridden"),
    ).group_by(feedback.c.service).order_by(feedback.c.service)
    with engine.connect() as connection:
        return [dict(row) for row in connection.execute(query).mappings()]


def ping(engine: Engine) -> None:
    with engine.connect() as connection:
        connection.execute(select(feedback.c.card).limit(1))
