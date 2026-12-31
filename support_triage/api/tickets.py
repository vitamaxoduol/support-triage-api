"""Stored tickets, for staff only."""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response

from support_triage.api.dependencies import (
    Embedder,
    IdempotencyKey,
    Provider,
    Reviewer,
    Sessions,
    require_staff,
)
from support_triage.schemas import (
    CreateTicketRequest,
    PolicyReply,
    ReplyRequest,
    ReviewRequest,
    TicketDetail,
    TicketResult,
)
from support_triage.services import tickets
from support_triage.services.policies import PoliciesNotIndexed
from support_triage.services.policy_replies import NoPoliciesForTicket, suggest_reply

KEY_REUSED = "Idempotency-Key was already used with a different request."
NOT_FOUND = "Ticket not found."

router = APIRouter(prefix="/tickets", dependencies=[Depends(require_staff)])


@router.post("", status_code=201)
def create_ticket(
    body: CreateTicketRequest,
    idempotency_key: IdempotencyKey,
    sessions: Sessions,
    provider: Provider,
    response: Response,
) -> TicketResult:
    try:
        result, created = tickets.create_ticket(
            sessions, provider, body.message, body.policy, idempotency_key
        )
    except tickets.IdempotencyConflict:
        raise HTTPException(409, KEY_REUSED) from None
    response.status_code = 201 if created else 200
    return result


# The uuid converter keeps /tickets/triage from matching a ticket ID.
@router.post("/{ticket_id:uuid}/messages", status_code=201)
def add_message(
    ticket_id: UUID,
    body: ReplyRequest,
    idempotency_key: IdempotencyKey,
    sessions: Sessions,
    provider: Provider,
    response: Response,
) -> TicketResult:
    try:
        result, created = tickets.add_message(
            sessions, provider, ticket_id, body.message, idempotency_key
        )
    except tickets.TicketNotFound:
        raise HTTPException(404, NOT_FOUND) from None
    except tickets.IdempotencyConflict:
        raise HTTPException(409, KEY_REUSED) from None
    response.status_code = 201 if created else 200
    return result


@router.get("/{ticket_id:uuid}")
def get_ticket(ticket_id: UUID, sessions: Sessions) -> TicketDetail:
    try:
        return tickets.get_ticket(sessions, ticket_id)
    except tickets.TicketNotFound:
        raise HTTPException(404, NOT_FOUND) from None


@router.post("/{ticket_id:uuid}/review")
def review_ticket(
    ticket_id: UUID, body: ReviewRequest, reviewer: Reviewer, sessions: Sessions
) -> TicketDetail:
    try:
        return tickets.review_ticket(
            sessions, ticket_id, body.expected_version, body.category, body.reason, reviewer
        )
    except tickets.TicketNotFound:
        raise HTTPException(404, NOT_FOUND) from None
    except tickets.StaleReview:
        raise HTTPException(409, "The ticket has changed. Read it again before reviewing.") from None
    except tickets.CategoryNotInPolicy:
        raise HTTPException(422, "The category is not part of this ticket's policy.") from None


@router.post("/{ticket_id:uuid}/policy-reply")
def suggest_policy_reply(
    ticket_id: UUID, sessions: Sessions, provider: Provider, embedder: Embedder
) -> PolicyReply:
    """Suggest a reply that cites policy. Nothing is stored or sent."""
    try:
        return suggest_reply(sessions, provider, embedder, ticket_id)
    except tickets.TicketNotFound:
        raise HTTPException(404, NOT_FOUND) from None
    except NoPoliciesForTicket:
        raise HTTPException(422, "Policies cover community tickets only.") from None
    except PoliciesNotIndexed:
        raise HTTPException(503, "The policy search index is empty.") from None
