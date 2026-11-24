from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, StringConstraints, field_validator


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


class TicketRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: Annotated[
        str,
        StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=5000),
    ]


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
