from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints, field_validator


Category = Literal["billing", "account_access", "technical", "unclear"]
Queue = Literal[
    "billing-support", "account-support", "technical-support", "manual-review"
]

QUEUES: dict[Category, Queue] = {
    "billing": "billing-support",
    "account_access": "account-support",
    "technical": "technical-support",
    "unclear": "manual-review",
}

PolicyName = Literal["standard", "community"]
CommunityCategory = Literal["payment_issue", "account_access", "technical", "unclear"]
CommunityQueue = Literal[
    "payments-support", "account-support", "technical-support", "manual-review"
]
Language = Literal["en", "sw", "mixed", "unknown"]
ReviewSignal = Literal["payment_dispute", "account_change_request"]
ReviewReason = Literal[
    "payment_dispute",
    "payment_enquiry",
    "account_change_request",
    "unclear_request",
    "language_unknown",
    "differs_from_staff_review",
    "draft_claims_action",
    "draft_requests_secret",
    "draft_has_placeholder",
]
# A draft with one of these is withheld from the response to a write.
DRAFT_RISKS: frozenset[ReviewReason] = frozenset(
    {"draft_claims_action", "draft_requests_secret", "draft_has_placeholder"}
)

COMMUNITY_QUEUES: dict[CommunityCategory, CommunityQueue] = {
    "payment_issue": "payments-support",
    "account_access": "account-support",
    "technical": "technical-support",
    "unclear": "manual-review",
}


MessageText = Annotated[
    str,
    StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=5000),
]


class TicketRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: MessageText
    policy: PolicyName = "standard"


class ModelTriage(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    category: Category
    summary: str
    evidence_quote: str
    draft_reply: str

    @field_validator("summary", "evidence_quote", "draft_reply")
    @classmethod
    def require_nonblank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Must not be blank")
        # Preserve the quote exactly; do not normalize fabricated whitespace.
        return value


class TriageResponse(ModelTriage):
    assigned_queue: Queue


class CustomerMessage(BaseModel):
    """One customer message, numbered within its own ticket."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    message_id: int
    text: str


class Evidence(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    message_id: int
    quote: str

    @field_validator("quote")
    @classmethod
    def require_nonblank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Must not be blank")
        return value


class CommunityTriageFields(BaseModel):
    """Fields shared by the model output and the API response."""

    model_config = ConfigDict(extra="forbid", strict=True)

    category: CommunityCategory
    language: Language
    summary: str
    evidence: Annotated[list[Evidence], Field(min_length=1)]
    draft_reply: str

    @field_validator("summary", "draft_reply")
    @classmethod
    def require_storable_text(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Must not be blank")
        if "\x00" in value:
            raise ValueError("Must not contain NUL characters")  # PostgreSQL cannot store them.
        return value


class CommunityModelTriage(CommunityTriageFields):
    # What the model observed. Python decides whether review is required.
    review_signals: list[ReviewSignal]


class ConversationModelTriage(BaseModel):
    """Standard-policy model output for an ordered conversation."""

    model_config = ConfigDict(extra="forbid", strict=True)

    category: Category
    active_issue: str
    evidence: Annotated[list[Evidence], Field(min_length=1)]
    draft_reply: str

    @field_validator("active_issue", "draft_reply")
    @classmethod
    def require_storable_text(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Must not be blank")
        if "\x00" in value:
            raise ValueError("Must not contain NUL characters")  # PostgreSQL cannot store them.
        return value


class CommunityTriageResponse(CommunityTriageFields):
    policy: Literal["community"] = "community"
    assigned_queue: CommunityQueue
    review_required: bool
    review_reasons: list[ReviewReason]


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
