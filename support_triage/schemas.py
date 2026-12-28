from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator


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
]

COMMUNITY_QUEUES: dict[CommunityCategory, CommunityQueue] = {
    "payment_issue": "payments-support",
    "account_access": "account-support",
    "technical": "technical-support",
    "unclear": "manual-review",
}


class TicketRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: Annotated[
        str,
        StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=5000),
    ]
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
    def require_nonblank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Must not be blank")
        return value


class CommunityModelTriage(CommunityTriageFields):
    # What the model observed. Python decides whether review is required.
    review_signals: list[ReviewSignal]


class CommunityTriageResponse(CommunityTriageFields):
    policy: Literal["community"] = "community"
    assigned_queue: CommunityQueue
    review_required: bool
    review_reasons: list[ReviewReason]
