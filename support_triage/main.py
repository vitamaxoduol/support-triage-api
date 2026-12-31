import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError

from support_triage.api import tickets, triage
from support_triage.providers.base import TriageError
from support_triage.services.tickets import AnalysisFailed

logger = logging.getLogger(__name__)

app = FastAPI(title="support-triage-api", version="1.2.0")
app.include_router(tickets.router)
app.include_router(triage.router)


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
