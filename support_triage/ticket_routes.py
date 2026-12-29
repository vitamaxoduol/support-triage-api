import os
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
    TicketDetail,
    TicketResult,
)

bearer = HTTPBearer(auto_error=False, description="The STAFF_API_TOKEN value")


def require_staff(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> None:
    """Prototype access control: one shared token, so one caller."""
    expected = os.getenv("STAFF_API_TOKEN", "").strip()
    if not expected:
        raise HTTPException(503, "Staff access is not configured.")
    supplied = credentials.credentials if credentials else ""
    if not compare_digest(supplied.encode(), expected.encode()):
        raise HTTPException(
            401, "Staff credentials are required.", headers={"WWW-Authenticate": "Bearer"}
        )


def get_sessions() -> tickets.Sessions:
    sessions = session_factory()
    if sessions is None:
        raise HTTPException(503, "Ticket storage is not configured.")
    return sessions


Sessions = Annotated[tickets.Sessions, Depends(get_sessions)]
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
