import logging
import os
import re
from secrets import compare_digest
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from support_triage import tickets
from support_triage.database import session_factory
from support_triage.provider import TriageProvider, get_provider
from support_triage.schemas import (
    CreateTicketRequest,
    ReplyRequest,
    ReviewRequest,
    TicketDetail,
    TicketResult,
)

bearer = HTTPBearer(auto_error=False, description="A staff token")
logger = logging.getLogger(__name__)


def _staff_by_token() -> dict[str, str | None]:
    """Map each configured token to a staff name, or None for the shared token.

    STAFF_TOKENS looks like "amina:token1,brian:token2". A malformed or duplicate
    entry disables access, because it could credit a review to the wrong person.
    """
    staff: dict[str, str | None] = {}
    shared = os.getenv("STAFF_API_TOKEN", "").strip()
    if shared:
        staff[shared] = None
    for entry in filter(None, map(str.strip, os.getenv("STAFF_TOKENS", "").split(","))):
        name, _, token = (part.strip() for part in entry.partition(":"))
        if (
            not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", name)
            or not token
            or token in staff
            or name in staff.values()
        ):
            logger.error("STAFF_TOKENS has a malformed or duplicate entry.")
            return {}
        staff[token] = name
    return staff


def require_staff(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> str | None:
    """Prototype access control. Return the staff name, or None for the shared token."""
    staff = _staff_by_token()
    if not staff:
        raise HTTPException(503, "Staff access is not configured.")
    supplied = (credentials.credentials if credentials else "").encode()
    for token, name in staff.items():
        if compare_digest(supplied, token.encode()):
            return name
    raise HTTPException(
        401, "Staff credentials are required.", headers={"WWW-Authenticate": "Bearer"}
    )


def require_reviewer(name: Annotated[str | None, Depends(require_staff)]) -> str:
    if name is None:
        raise HTTPException(403, "Reviews need a personal staff token.")
    return name


def get_sessions() -> tickets.Sessions:
    sessions = session_factory()
    if sessions is None:
        raise HTTPException(503, "Ticket storage is not configured.")
    return sessions


Sessions = Annotated[tickets.Sessions, Depends(get_sessions)]
Reviewer = Annotated[str, Depends(require_reviewer)]
Provider = Annotated[TriageProvider, Depends(get_provider)]
IdempotencyKey = Annotated[
    str, Header(min_length=1, max_length=255, pattern=r"^[\x21-\x7e]+$")
]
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
