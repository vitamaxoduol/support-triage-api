"""Requests and responses for stored tickets."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints

from support_triage.schemas.triage import (
    Category,
    CommunityCategory,
    CommunityQueue,
    CustomerMessage,
    Evidence,
    Language,
    MessageText,
    PolicyName,
    Queue,
    ReviewReason,
)


def _reject_nul(value: str) -> str:
    if "\x00" in value:
        raise ValueError("Must not contain NUL characters")  # PostgreSQL cannot store them.
    return value


class ReplyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: Annotated[MessageText, AfterValidator(_reject_nul)]


class CreateTicketRequest(ReplyRequest):
    policy: PolicyName = "standard"


DecisionSource = Literal["model", "staff"]
RoutingState = Literal["pending", "routed", "failed"]
AnyCategory = Category | CommunityCategory
AnyQueue = Queue | CommunityQueue


class ReviewRequest(BaseModel):
    """A staff decision on the version the reviewer was looking at."""

    model_config = ConfigDict(extra="forbid", strict=True)

    expected_version: Annotated[int, Field(ge=1)]
    category: AnyCategory
    reason: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=1000),
        AfterValidator(_reject_nul),
    ]


class TicketResult(BaseModel):
    """The ticket's latest state, returned after a write or a replayed write."""

    ticket_id: UUID
    message_id: int  # The message this request added or replayed.
    policy: PolicyName
    version: int
    routing_state: RoutingState
    # True when the ticket has moved on since that message was added.
    superseded: bool
    # The last applied queue. It is historical unless routing_state is "routed".
    assigned_queue: AnyQueue | None
    # Below: the decision for the current version, or null while there is none.
    # A staff decision has no issue, evidence or draft of its own.
    source: DecisionSource | None = None
    previous_queue: AnyQueue | None = None
    category: AnyCategory | None = None
    active_issue: str | None = None
    evidence: list[Evidence] | None = None
    draft_reply: str | None = None
    # True when a risky draft was left out. Staff can read it in the ticket history.
    draft_withheld: bool = False
    language: Language | None = None
    review_required: bool | None = None
    review_reasons: list[ReviewReason] | None = None


class StoredMessage(CustomerMessage):
    created_at: datetime


class DecisionRecord(BaseModel):
    version: int
    previous_queue: AnyQueue | None
    assigned_queue: AnyQueue
    category: AnyCategory
    active_issue: str | None
    evidence: list[Evidence]
    draft_reply: str | None
    draft_withheld: bool
    language: Language | None
    review_required: bool
    review_reasons: list[ReviewReason]
    source: DecisionSource
    model: str | None
    prompt_version: str | None
    # Set only on staff decisions.
    reviewer: str | None
    reviewer_reason: str | None
    reviewed_version: int | None
    created_at: datetime


class TicketDetail(BaseModel):
    ticket_id: UUID
    policy: PolicyName
    version: int
    routing_state: RoutingState
    assigned_queue: AnyQueue | None
    created_at: datetime
    updated_at: datetime
    messages: list[StoredMessage]
    decisions: list[DecisionRecord]
