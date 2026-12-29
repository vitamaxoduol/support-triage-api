import logging
from typing import Annotated

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError

from support_triage.provider import TriageError, TriageProvider, get_provider
from support_triage.schemas import CommunityTriageResponse, TicketRequest, TriageResponse
from support_triage.ticket_routes import router as ticket_router
from support_triage.tickets import AnalysisFailed
from support_triage.triage import triage_ticket

logger = logging.getLogger(__name__)

app = FastAPI(title="support-triage-api", version="1.2.0")
app.include_router(ticket_router)


@app.exception_handler(TriageError)
async def triage_error_handler(request: Request, exc: TriageError) -> JSONResponse:
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})


@app.exception_handler(AnalysisFailed)
async def analysis_failed_handler(request: Request, exc: AnalysisFailed) -> JSONResponse:
    # The message is saved. Repeating the same Idempotency-Key retries the analysis.
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "detail": exc.detail,
            "ticket_id": str(exc.ticket_id),
            "message_id": exc.message_id,
            "routing_state": "failed",
        },
    )


@app.exception_handler(SQLAlchemyError)
async def storage_error_handler(request: Request, exc: SQLAlchemyError) -> JSONResponse:
    # Driver messages can contain customer text, so log only the error type.
    logger.error("Ticket storage failed: %s", type(exc).__name__)
    return JSONResponse(status_code=503, content={"detail": "Ticket storage is unavailable."})


@app.post("/tickets/triage", response_model=TriageResponse | CommunityTriageResponse)
def triage(
    ticket: TicketRequest,
    provider: Annotated[TriageProvider, Depends(get_provider)],
) -> TriageResponse | CommunityTriageResponse:
    return triage_ticket(ticket, provider)
