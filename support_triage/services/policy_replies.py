"""Suggest a reply that cites policy, or say that no policy covers the question.

Nothing is stored, and the ticket's queue, state and history never change.
"""

from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import select

from support_triage.models import Message, RoutingDecision, Ticket
from support_triage.providers.base import TriageProvider
from support_triage.providers.embeddings import EmbeddingProvider
from support_triage.schemas import (
    CustomerMessage,
    PolicyReply,
    PolicyReplyOutput,
    PolicyReplyWarning,
    PolicySectionMatch,
    PolicyText,
)
from support_triage.services.drafts import draft_risks, message_language, wrong_language
from support_triage.services.policies import MIN_SCORE, Sessions, cosine, rank, read_index
from support_triage.services.tickets import TicketNotFound
from support_triage.services.triage import validate_output


class NoPoliciesForTicket(Exception):
    """The policies cover the community programme only."""


def ask(
    provider: TriageProvider,
    messages: Sequence[CustomerMessage],
    sections: Sequence[PolicySectionMatch],
) -> PolicyReplyOutput | None:
    """Return a checked answer. With no sections, nothing is asked."""
    if not sections:
        return None
    texts = {item.section_id: item.text for item in sections}
    policies = [PolicyText(**item.model_dump(exclude={"score"})) for item in sections]
    return validate_output(
        provider.generate_policy_reply(
            messages, policies, message_language(messages[-1].text)),
        PolicyReplyOutput,
        lambda reply: all(
            item.quote in texts.get(item.section_id, "") for item in reply.citations),
    )


def reply_warnings(message: str, draft: str) -> list[PolicyReplyWarning]:
    warnings: list[PolicyReplyWarning] = [*draft_risks(draft)]
    if wrong_language(message, draft):
        warnings.append("draft_wrong_language")
    return warnings


def suggest_reply(
    sessions: Sessions, provider: TriageProvider, embedder: EmbeddingProvider, ticket_id: UUID
) -> PolicyReply:
    with sessions.begin() as session:
        ticket = session.get(Ticket, ticket_id)
        if ticket is None:
            raise TicketNotFound
        if ticket.policy != "community":
            raise NoPoliciesForTicket
        version = ticket.version
        # Stored messages are already masked.
        messages = [
            CustomerMessage(message_id=row.sequence, text=row.body)
            for row in session.scalars(
                select(Message).where(Message.ticket_id == ticket_id).order_by(Message.sequence))
        ]
        decision = session.scalar(
            select(RoutingDecision)
            .where(RoutingDecision.ticket_id == ticket_id, RoutingDecision.source == "model")
            .order_by(RoutingDecision.version.desc()).limit(1))
        issue, language = (decision.active_issue, decision.language) if decision else (None, None)

    index = read_index(sessions, embedder.model)
    # "Any update?" finds nothing by itself, so also search for the unresolved issue.
    queries = list(dict.fromkeys(filter(None, [messages[-1].text, issue])))
    found = rank(
        [{key: cosine(vector, row.embedding) for key, row in index.items()}
         for vector in embedder.embed_queries(queries)],
        MIN_SCORE,
    )
    preferred = "sw" if language in ("sw", "mixed") else "en"
    sections = []
    for section_id, score in found:
        row = index.get((section_id, preferred)) or next(
            row for key, row in index.items() if key[0] == section_id)
        sections.append(PolicySectionMatch(
            section_id=section_id, title=row.title, heading=row.heading, text=row.body,
            score=round(score, 3),
        ))

    output = ask(provider, messages, sections)
    answered = output is not None and output.answered
    return PolicyReply(
        ticket_id=ticket_id,
        version=version,
        answered=answered,
        draft_reply=output.draft_reply if answered else None,
        citations=output.citations if answered else [],
        sections=sections,
        draft_warnings=reply_warnings(messages[-1].text, output.draft_reply) if answered else [],
    )
