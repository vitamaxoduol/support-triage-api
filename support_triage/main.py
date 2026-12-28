from typing import Annotated

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse

from support_triage.provider import TriageError, TriageProvider, get_provider
from support_triage.schemas import CommunityTriageResponse, TicketRequest, TriageResponse
from support_triage.triage import triage_ticket

app = FastAPI(title="support-triage-api", version="1.1.0")


@app.exception_handler(TriageError)
async def triage_error_handler(request: Request, exc: TriageError) -> JSONResponse:
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})


@app.post("/tickets/triage", response_model=TriageResponse | CommunityTriageResponse)
def triage(
    ticket: TicketRequest,
    provider: Annotated[TriageProvider, Depends(get_provider)],
) -> TriageResponse | CommunityTriageResponse:
    return triage_ticket(ticket, provider)
