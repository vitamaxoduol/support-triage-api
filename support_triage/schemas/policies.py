"""Policy sections and replies that cite them."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict, model_validator

from support_triage.schemas.triage import ReviewReason


def _reject_nul(value: str) -> str:
    if "\x00" in value:
        raise ValueError("Must not contain NUL characters")
    return value


class PolicyText(BaseModel):
    """What the model sees of one policy section."""

    section_id: str
    title: str
    heading: str
    text: str


class PolicyCitation(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    section_id: str
    quote: str


class PolicyReplyOutput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    answered: bool
    draft_reply: Annotated[str, AfterValidator(_reject_nul)]
    citations: list[PolicyCitation]

    @model_validator(mode="after")
    def answers_need_a_draft_and_a_citation(self) -> "PolicyReplyOutput":
        if self.answered and not (
            self.draft_reply.strip()
            and self.citations
            and all(citation.quote.strip() for citation in self.citations)
        ):
            raise ValueError("An answer needs a draft and a quoted policy")
        return self


# The language check is used for policy replies only, so routing reasons do not include it.
PolicyReplyWarning = ReviewReason | Literal["draft_wrong_language"]


class PolicySectionMatch(PolicyText):
    score: float


class PolicyReply(BaseModel):
    """A suggestion for staff. It is not stored and never changes the ticket."""

    ticket_id: UUID
    version: int  # The ticket version this reply was written for.
    answered: bool  # False when no policy covers the question.
    draft_reply: str | None
    citations: list[PolicyCitation]
    sections: list[PolicySectionMatch]  # The policies that were searched up, best first.
    draft_warnings: list[PolicyReplyWarning]
