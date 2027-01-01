from collections.abc import Callable, Sequence
from typing import TypeVar

from pydantic import BaseModel, ValidationError

from support_triage.providers.base import TriageError, TriageProvider
from support_triage.schemas import (
    COMMUNITY_QUEUES,
    QUEUES,
    CommunityModelTriage,
    CommunityTriageResponse,
    ConversationModelTriage,
    CustomerMessage,
    Evidence,
    ModelTriage,
    ReviewReason,
    TicketRequest,
    TriageResponse,
)
from support_triage.services.account_security import reports_account_misuse
from support_triage.services.drafts import draft_risks
from support_triage.services.redaction import redact

INVALID_OUTPUT = "Gemini returned invalid output."

Output = TypeVar("Output", bound=BaseModel)


def validate_output(
    raw_output: str, schema: type[Output], evidence_is_exact: Callable[[Output], bool]
) -> Output:
    try:
        result = schema.model_validate_json(raw_output)
        if not evidence_is_exact(result):
            raise ValueError("Evidence is not an exact substring")
    except (ValidationError, ValueError, TypeError) as exc:
        raise TriageError(502, INVALID_OUTPUT) from exc
    return result


def triage_ticket(
    ticket: TicketRequest, provider: TriageProvider
) -> TriageResponse | CommunityTriageResponse:
    if ticket.policy == "community":
        return triage_community(
            [CustomerMessage(message_id=1, text=ticket.message)], provider
        )

    message = redact(ticket.message)
    result = validate_output(
        provider.generate(message),
        ModelTriage,
        lambda output: output.evidence_quote in message,
    )
    return TriageResponse(
        **result.model_dump(), assigned_queue=QUEUES[result.category]
    )


def _redacted(messages: Sequence[CustomerMessage]) -> list[CustomerMessage]:
    return [
        CustomerMessage(message_id=message.message_id, text=redact(message.text))
        for message in messages
    ]


def _texts_by_id(messages: Sequence[CustomerMessage]) -> dict[int, str]:
    texts = {message.message_id: message.text for message in messages}
    if not messages or len(texts) != len(messages):
        raise ValueError("Messages must be nonempty and have unique IDs")
    return texts


def _quotes_match(evidence: Sequence[Evidence], texts: dict[int, str]) -> bool:
    return all(
        item.message_id in texts and item.quote in texts[item.message_id]
        for item in evidence
    )


def triage_conversation(
    messages: Sequence[CustomerMessage], provider: TriageProvider
) -> ConversationModelTriage:
    """Triage one standard-policy ticket's messages, ordered oldest first.

    Messages are redacted here, and evidence is checked against the redacted text.
    """
    messages = _redacted(messages)
    texts = _texts_by_id(messages)
    return validate_output(
        provider.generate_conversation(messages),
        ConversationModelTriage,
        lambda output: _quotes_match(output.evidence, texts),
    )


def triage_community(
    messages: Sequence[CustomerMessage], provider: TriageProvider
) -> CommunityTriageResponse:
    """Triage one ticket's customer messages, ordered oldest first.

    Messages are redacted here, and evidence is checked against the redacted text.
    """
    messages = _redacted(messages)
    texts = _texts_by_id(messages)
    result = validate_output(
        provider.generate_community(messages),
        CommunityModelTriage,
        lambda output: _quotes_match(output.evidence, texts),
    )
    reasons = review_reasons(result, messages)
    return CommunityTriageResponse(
        category=result.category,
        language=result.language,
        summary=result.summary,
        evidence=result.evidence,
        draft_reply=result.draft_reply,
        assigned_queue=COMMUNITY_QUEUES[result.category],
        review_required=bool(reasons),
        review_reasons=reasons,
    )


def review_reasons(
    result: CommunityModelTriage, messages: Sequence[CustomerMessage]
) -> list[ReviewReason]:
    """Decide in Python why a person must review this ticket, if at all."""
    reasons: list[ReviewReason] = []
    if "payment_dispute" in result.review_signals:
        reasons.append("payment_dispute")
    elif result.category == "payment_issue":
        # Fail safe: a missed dispute signal must not skip review.
        reasons.append("payment_enquiry")
    if "account_change_request" in result.review_signals:
        reasons.append("account_change_request")
    # Python looks for this itself. The English summary helps when the customer's own words,
    # in any language, are not ones the check knows. Every message counts, so a vague
    # follow-up does not hide an earlier report.
    if reports_account_misuse([result.summary, *(message.text for message in messages)]):
        reasons.append("account_security")
    if result.category == "unclear":
        reasons.append("unclear_request")
    if result.language == "unknown":
        reasons.append("language_unknown")
    return reasons + draft_risks(result.draft_reply)
