from pydantic import ValidationError

from support_triage.provider import TriageError, TriageProvider
from support_triage.schemas import QUEUES, ModelTriage, TicketRequest, TriageResponse


def triage_ticket(ticket: TicketRequest, provider: TriageProvider) -> TriageResponse:
    raw_output = provider.generate(ticket.message)
    try:
        result = ModelTriage.model_validate_json(raw_output)
        if result.evidence_quote not in ticket.message:
            raise ValueError("Evidence is not an exact substring")
    except (ValidationError, ValueError, TypeError) as exc:
        raise TriageError(502, "Gemini returned invalid output.") from exc

    return TriageResponse(
        **result.model_dump(), assigned_queue=QUEUES[result.category]
    )
