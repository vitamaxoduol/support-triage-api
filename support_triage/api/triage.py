"""Triage one message. Nothing is stored."""

from fastapi import APIRouter

from support_triage.api.dependencies import Provider
from support_triage.schemas import CommunityTriageResponse, TicketRequest, TriageResponse
from support_triage.services.triage import triage_ticket

router = APIRouter()


@router.post("/tickets/triage", response_model=TriageResponse | CommunityTriageResponse)
def triage(
    ticket: TicketRequest, provider: Provider
) -> TriageResponse | CommunityTriageResponse:
    return triage_ticket(ticket, provider)
