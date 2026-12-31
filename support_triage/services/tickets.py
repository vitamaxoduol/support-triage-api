"""Stored conversations: save the message, analyze it, then apply the result.

The provider is called between two short transactions, never inside one. A result
is applied only while its ticket version and attempt are still current.
"""

import hashlib
import json
from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, sessionmaker

from support_triage.models import Message, RoutingDecision, Ticket
from support_triage.providers.base import TriageError, TriageProvider
from support_triage.providers.prompts import COMMUNITY_PROMPT_VERSION, CONVERSATION_PROMPT_VERSION
from support_triage.schemas import (
    COMMUNITY_QUEUES,
    DRAFT_RISKS,
    QUEUES,
    CustomerMessage,
    DecisionRecord,
    StoredMessage,
    TicketDetail,
    TicketResult,
)
from support_triage.services.drafts import draft_risks
from support_triage.services.redaction import redact
from support_triage.services.triage import triage_community, triage_conversation

# Longer than the provider timeout. After this, a retry may take over an attempt
# that never finished, for example because the server stopped.
LEASE_SECONDS = 60

Sessions = sessionmaker[Session]


class TicketNotFound(Exception):
    pass


class IdempotencyConflict(Exception):
    pass


class StaleReview(Exception):
    """The ticket changed after the reviewer read it."""


class CategoryNotInPolicy(Exception):
    pass


class AnalysisFailed(Exception):
    """The message is saved, but analyzing it failed with a safe public error."""

    def __init__(self, error: TriageError, ticket_id: UUID, message_id: int):
        super().__init__(error.detail)
        self.status_code = error.status_code
        self.detail = error.detail
        self.ticket_id = ticket_id
        self.message_id = message_id


@dataclass(frozen=True)
class Attempt:
    """One claim on analyzing one ticket version."""

    attempt_id: UUID
    ticket_version: int
    policy: str
    messages: list[CustomerMessage]


@dataclass(frozen=True)
class Accepted:
    """A saved or replayed message. attempt is None when nothing needs analysis."""

    ticket_id: UUID
    message_id: int
    message_version: int
    created: bool
    attempt: Attempt | None


def create_ticket(
    sessions: Sessions, provider: TriageProvider, message: str, policy: str, key: str
) -> tuple[TicketResult, bool]:
    """Return the ticket's state and whether this request created it."""
    accepted = _accept_ticket(sessions, message, policy, key)
    return _analyze(sessions, provider, accepted), accepted.created


def add_message(
    sessions: Sessions, provider: TriageProvider, ticket_id: UUID, message: str, key: str
) -> tuple[TicketResult, bool]:
    """Return the ticket's state and whether this request added the message."""
    accepted = _accept_message(sessions, ticket_id, message, key)
    return _analyze(sessions, provider, accepted), accepted.created


def get_ticket(sessions: Sessions, ticket_id: UUID) -> TicketDetail:
    with sessions.begin() as session:
        # One snapshot, so the messages, decisions and state always agree.
        session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        ticket = session.get(Ticket, ticket_id)
        if ticket is None:
            raise TicketNotFound
        return _detail(session, ticket)


def review_ticket(
    sessions: Sessions,
    ticket_id: UUID,
    expected_version: int,
    category: str,
    reason: str,
    reviewer: str,
) -> TicketDetail:
    """Apply a staff decision as a new version, so any running analysis becomes stale."""
    with sessions.begin() as session:
        ticket = session.get(Ticket, ticket_id, with_for_update=True)
        if ticket is None:
            raise TicketNotFound
        if ticket.version != expected_version:
            raise StaleReview
        queues = COMMUNITY_QUEUES if ticket.policy == "community" else QUEUES
        if category not in queues:
            raise CategoryNotInPolicy
        reviewed_version = session.scalar(
            select(func.max(RoutingDecision.version)).where(
                RoutingDecision.ticket_id == ticket_id
            )
        )
        ticket.version += 1
        session.add(
            RoutingDecision(
                ticket_id=ticket_id,
                version=ticket.version,
                previous_queue=ticket.current_queue,
                assigned_queue=queues[category],
                category=category,
                evidence=[],
                review_reasons=[],
                source="staff",
                reviewer=reviewer,
                reviewer_reason=redact(reason),
                reviewed_version=reviewed_version,
            )
        )
        ticket.current_queue = queues[category]
        _finish(ticket, "routed")
        session.flush()
        return _detail(session, ticket)


def _detail(session: Session, ticket: Ticket) -> TicketDetail:
    decisions = session.scalars(
        select(RoutingDecision)
        .where(RoutingDecision.ticket_id == ticket.id)
        .order_by(RoutingDecision.version)
    )
    return TicketDetail(
        ticket_id=ticket.id,
        policy=ticket.policy,
        version=ticket.version,
        routing_state=ticket.routing_state,
        assigned_queue=ticket.current_queue,
        created_at=ticket.created_at,
        updated_at=ticket.updated_at,
        messages=[
            StoredMessage(message_id=row.sequence, text=row.body, created_at=row.created_at)
            for row in _message_rows(session, ticket.id)
        ],
        decisions=[
            DecisionRecord(
                version=row.version,
                model=row.model,
                prompt_version=row.prompt_version,
                reviewer=row.reviewer,
                reviewer_reason=row.reviewer_reason,
                reviewed_version=row.reviewed_version,
                created_at=row.created_at,
                assigned_queue=row.assigned_queue,
                **_decision_fields(row),
            )
            for row in decisions
        ],
    )


def _fingerprint(**body: str) -> str:
    canonical = json.dumps(body, sort_keys=True).encode()
    return hashlib.sha256(canonical).hexdigest()


def _accept_ticket(sessions: Sessions, message: str, policy: str, key: str) -> Accepted:
    # Redact first: a hash of the original could be used to guess a masked number.
    message = redact(message)
    fingerprint = _fingerprint(message=message, policy=policy)
    with sessions.begin() as session:
        # A concurrent duplicate waits here until the first request commits.
        ticket_id = session.scalar(
            insert(Ticket)
            .values(
                id=uuid4(),
                policy=policy,
                version=1,
                routing_state="pending",
                attempt_id=uuid4(),
                lease_expires_at=_lease_expiry(),
                request_key=key,
                request_fingerprint=fingerprint,
            )
            .on_conflict_do_nothing(index_elements=[Ticket.request_key])
            .returning(Ticket.id)
        )
        ticket = session.scalars(
            select(Ticket).where(Ticket.request_key == key).with_for_update()
        ).one()
        if ticket_id is None:
            if ticket.request_fingerprint != fingerprint:
                raise IdempotencyConflict
            return _replay(session, ticket, message_id=1, message_version=1)
        session.add(Message(ticket_id=ticket_id, sequence=1, ticket_version=1, body=message))
        session.flush()
        return Accepted(ticket_id, 1, 1, True, _claim(session, ticket))


def _accept_message(sessions: Sessions, ticket_id: UUID, message: str, key: str) -> Accepted:
    message = redact(message)
    fingerprint = _fingerprint(message=message)
    with sessions.begin() as session:
        # The row lock puts every write to one ticket in a single order.
        ticket = session.get(Ticket, ticket_id, with_for_update=True)
        if ticket is None:
            raise TicketNotFound
        existing = session.scalar(
            select(Message).where(Message.ticket_id == ticket_id, Message.request_key == key)
        )
        if existing is not None:
            if existing.request_fingerprint != fingerprint:
                raise IdempotencyConflict
            return _replay(session, ticket, existing.sequence, existing.ticket_version)

        last_sequence = session.scalar(
            select(func.max(Message.sequence)).where(Message.ticket_id == ticket_id)
        )
        ticket.version += 1
        row = Message(
            ticket_id=ticket_id,
            sequence=last_sequence + 1,
            ticket_version=ticket.version,
            body=message,
            request_key=key,
            request_fingerprint=fingerprint,
        )
        session.add(row)
        session.flush()
        return Accepted(ticket_id, row.sequence, ticket.version, True, _claim(session, ticket))


def _replay(
    session: Session, ticket: Ticket, message_id: int, message_version: int
) -> Accepted:
    """Retry only the latest message, and only if its analysis failed or was abandoned."""
    abandoned = ticket.routing_state == "pending" and session.scalar(
        select(Ticket.lease_expires_at < func.clock_timestamp()).where(Ticket.id == ticket.id)
    )
    retry = message_version == ticket.version and (
        ticket.routing_state == "failed" or abandoned
    )
    attempt = _claim(session, ticket) if retry else None
    return Accepted(ticket.id, message_id, message_version, False, attempt)


def _lease_expiry() -> Any:
    return func.clock_timestamp() + text(f"interval '{LEASE_SECONDS} seconds'")


def _claim(session: Session, ticket: Ticket) -> Attempt:
    """Mark the locked ticket pending under a new attempt and snapshot its messages."""
    attempt_id = uuid4()
    ticket.routing_state = "pending"
    ticket.attempt_id = attempt_id
    ticket.lease_expires_at = _lease_expiry()
    session.flush()
    messages = [
        CustomerMessage(message_id=row.sequence, text=row.body)
        for row in _message_rows(session, ticket.id)
    ]
    return Attempt(attempt_id, ticket.version, ticket.policy, messages)


def _message_rows(session: Session, ticket_id: UUID) -> list[Message]:
    return list(
        session.scalars(
            select(Message).where(Message.ticket_id == ticket_id).order_by(Message.sequence)
        )
    )


def _analyze(sessions: Sessions, provider: TriageProvider, accepted: Accepted) -> TicketResult:
    attempt = accepted.attempt
    if attempt is None:
        with sessions.begin() as session:
            return _result(session, accepted)

    try:
        values = _decide(attempt, provider)  # No transaction is open here.
    except TriageError as exc:
        with sessions.begin() as session:
            ticket = _lock_if_current(session, accepted.ticket_id, attempt)
            if ticket is None:
                return _result(session, accepted)  # A late failure changes nothing.
            _finish(ticket, "failed")
        raise AnalysisFailed(exc, accepted.ticket_id, accepted.message_id) from exc

    with sessions.begin() as session:
        ticket = _lock_if_current(session, accepted.ticket_id, attempt)
        if ticket is not None:
            staff_queue = _latest_staff_queue(session, ticket.id)
            if staff_queue not in (None, values["assigned_queue"]):
                values["review_reasons"].append("differs_from_staff_review")
            session.add(
                RoutingDecision(
                    ticket_id=ticket.id,
                    version=ticket.version,
                    previous_queue=ticket.current_queue,
                    source="model",
                    model=provider.model,
                    **values,
                )
            )
            ticket.current_queue = values["assigned_queue"]
            _finish(ticket, "routed")
            session.flush()
        # Otherwise the result is stale: discard it and report the latest state.
        return _result(session, accepted)


def _latest_staff_queue(session: Session, ticket_id: UUID) -> str | None:
    return session.scalar(
        select(RoutingDecision.assigned_queue)
        .where(RoutingDecision.ticket_id == ticket_id, RoutingDecision.source == "staff")
        .order_by(RoutingDecision.version.desc())
        .limit(1)
    )


def _decide(attempt: Attempt, provider: TriageProvider) -> dict[str, Any]:
    if attempt.policy == "community":
        community = triage_community(attempt.messages, provider)
        return {
            "category": community.category,
            "assigned_queue": community.assigned_queue,
            "active_issue": community.summary,
            "evidence": [item.model_dump() for item in community.evidence],
            "draft_reply": community.draft_reply,
            "language": community.language,
            "review_reasons": community.review_reasons,
            "prompt_version": COMMUNITY_PROMPT_VERSION,
        }
    standard = triage_conversation(attempt.messages, provider)
    reasons = ["unclear_request"] if standard.category == "unclear" else []
    return {
        "category": standard.category,
        "assigned_queue": QUEUES[standard.category],
        "active_issue": standard.active_issue,
        "evidence": [item.model_dump() for item in standard.evidence],
        "draft_reply": standard.draft_reply,
        "language": None,
        "review_reasons": reasons + draft_risks(standard.draft_reply),
        "prompt_version": CONVERSATION_PROMPT_VERSION,
    }


def _lock_if_current(session: Session, ticket_id: UUID, attempt: Attempt) -> Ticket | None:
    return session.scalar(
        select(Ticket)
        .where(
            Ticket.id == ticket_id,
            Ticket.version == attempt.ticket_version,
            Ticket.routing_state == "pending",
            Ticket.attempt_id == attempt.attempt_id,
        )
        .with_for_update()
    )


def _finish(ticket: Ticket, routing_state: str) -> None:
    ticket.routing_state = routing_state
    ticket.attempt_id = None
    ticket.lease_expires_at = None


def _decision_fields(row: RoutingDecision) -> dict[str, Any]:
    return {
        "source": row.source,
        "previous_queue": row.previous_queue,
        "category": row.category,
        "active_issue": row.active_issue,
        "evidence": row.evidence,
        "draft_reply": row.draft_reply,
        "draft_withheld": not DRAFT_RISKS.isdisjoint(row.review_reasons),
        "language": row.language,
        "review_required": bool(row.review_reasons),
        "review_reasons": row.review_reasons,
    }


def _result(session: Session, accepted: Accepted) -> TicketResult:
    # The lock keeps an analysis from finishing between these two reads.
    ticket = session.get_one(Ticket, accepted.ticket_id, with_for_update=True)
    decision = session.get(RoutingDecision, (ticket.id, ticket.version))
    fields = _decision_fields(decision) if decision is not None else {}
    if fields.get("draft_withheld"):
        fields["draft_reply"] = None
    return TicketResult(
        ticket_id=ticket.id,
        message_id=accepted.message_id,
        policy=ticket.policy,
        version=ticket.version,
        routing_state=ticket.routing_state,
        superseded=accepted.message_version < ticket.version,
        assigned_queue=ticket.current_queue,
        **fields,
    )
