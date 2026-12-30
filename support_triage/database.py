import os
from datetime import datetime
from functools import lru_cache
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Engine,
    ForeignKey,
    ForeignKeyConstraint,
    Text,
    UniqueConstraint,
    create_engine,
    func,
    make_url,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker


class Base(DeclarativeBase):
    type_annotation_map = {str: Text, datetime: DateTime(timezone=True)}


class Ticket(Base):
    __tablename__ = "tickets"
    __table_args__ = (
        CheckConstraint("policy IN ('standard', 'community')", name="ck_tickets_policy"),
        CheckConstraint("version >= 1", name="ck_tickets_version"),
        CheckConstraint(
            "routing_state IN ('pending', 'routed', 'failed')", name="ck_tickets_routing_state"
        ),
        # Exactly the pending tickets have an attempt that may complete them.
        CheckConstraint(
            "(routing_state = 'pending') = (attempt_id IS NOT NULL)"
            " AND (attempt_id IS NULL) = (lease_expires_at IS NULL)",
            name="ck_tickets_pending_attempt",
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    policy: Mapped[str]
    version: Mapped[int]
    current_queue: Mapped[str | None]
    routing_state: Mapped[str]
    attempt_id: Mapped[UUID | None]
    lease_expires_at: Mapped[datetime | None]
    request_key: Mapped[str] = mapped_column(unique=True)
    request_fingerprint: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class Message(Base):
    __tablename__ = "messages"
    __table_args__ = (
        UniqueConstraint("ticket_id", "request_key", name="uq_messages_ticket_request_key"),
        CheckConstraint("sequence >= 1", name="ck_messages_sequence"),
    )

    ticket_id: Mapped[UUID] = mapped_column(ForeignKey("tickets.id"), primary_key=True)
    sequence: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    # The ticket version this message created. Later staff actions may also
    # advance the version, so it is not always equal to the sequence.
    ticket_version: Mapped[int]
    body: Mapped[str]
    # Null on the first message, whose key is stored on the ticket.
    request_key: Mapped[str | None]
    request_fingerprint: Mapped[str | None]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class RoutingDecision(Base):
    """An applied routing change, made by the model or by a staff reviewer."""

    __tablename__ = "routing_decisions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["ticket_id", "reviewed_version"],
            ["routing_decisions.ticket_id", "routing_decisions.version"],
            name="fk_routing_decisions_reviewed",
        ),
        CheckConstraint(
            "(source = 'model' AND num_nulls(active_issue, draft_reply, model, prompt_version) = 0"
            " AND num_nonnulls(reviewer, reviewer_reason, reviewed_version) = 0)"
            " OR (source = 'staff' AND num_nulls(reviewer, reviewer_reason) = 0"
            " AND num_nonnulls(active_issue, draft_reply, model, prompt_version) = 0)",
            name="ck_routing_decisions_source",
        ),
    )

    # The primary key allows at most one applied decision per ticket version.
    ticket_id: Mapped[UUID] = mapped_column(ForeignKey("tickets.id"), primary_key=True)
    version: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    previous_queue: Mapped[str | None]
    assigned_queue: Mapped[str]
    category: Mapped[str]
    active_issue: Mapped[str | None]
    evidence: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    draft_reply: Mapped[str | None]
    language: Mapped[str | None]
    review_reasons: Mapped[list[str]] = mapped_column(JSONB)
    source: Mapped[str]
    model: Mapped[str | None]
    prompt_version: Mapped[str | None]
    # Staff reviews only. reviewed_version is the decision that was reviewed, if any.
    reviewer: Mapped[str | None]
    reviewer_reason: Mapped[str | None]
    reviewed_version: Mapped[int | None]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


def database_url() -> str:
    """Return DATABASE_URL for the installed driver, or "" when it is not set."""
    raw_url = os.getenv("DATABASE_URL", "").strip()
    if not raw_url:
        return ""
    url = make_url(raw_url).set(drivername="postgresql+psycopg")
    return url.render_as_string(hide_password=False)


@lru_cache(maxsize=1)
def _engine(url: str) -> Engine:
    # hide_parameters keeps customer text out of SQLAlchemy errors and logs.
    return create_engine(url, hide_parameters=True, pool_pre_ping=True)


def session_factory() -> sessionmaker[Session] | None:
    url = database_url()
    return sessionmaker(_engine(url), expire_on_commit=False) if url else None
