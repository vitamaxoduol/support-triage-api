"""What every provider offers, and the only error it may raise."""

from collections.abc import Sequence
from typing import Literal, Protocol

from support_triage.schemas import CustomerMessage, PolicyText


class TriageError(Exception):
    """Only these fixed, public messages may cross the API boundary."""

    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


class TriageProvider(Protocol):
    model: str

    def generate(self, message: str) -> str: ...

    def generate_community(self, messages: Sequence[CustomerMessage]) -> str: ...

    def generate_conversation(self, messages: Sequence[CustomerMessage]) -> str: ...

    def generate_policy_reply(
        self, messages: Sequence[CustomerMessage], policies: Sequence[PolicyText],
        language: Literal["en", "sw"] | None,
    ) -> str: ...
