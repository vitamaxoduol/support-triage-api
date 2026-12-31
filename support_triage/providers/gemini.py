import json
import os
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from typing import Literal

import httpx
import httpx2
from google import genai
from google.genai import errors, types
from pydantic import BaseModel

from support_triage.providers.base import TriageError, TriageProvider
from support_triage.providers.prompts import (
    COMMUNITY_SYSTEM_INSTRUCTION,
    CONVERSATION_SYSTEM_INSTRUCTION,
    SYSTEM_INSTRUCTION,
    policy_reply_instruction,
)
from support_triage.schemas import (
    CommunityModelTriage,
    ConversationModelTriage,
    CustomerMessage,
    ModelTriage,
    PolicyReplyOutput,
    PolicyText,
)

DEFAULT_MODEL = "gemini-3.8-flash"
REQUEST_TIMEOUT_MS = 30_000
MISSING_CREDENTIALS = "Gemini credentials are missing."
QUOTA_EXHAUSTED = "Gemini quota is exhausted."


@contextmanager
def connect() -> Iterator[genai.Client]:
    """Open a client for one call, and turn every failure into a safe public error."""
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise TriageError(503, MISSING_CREDENTIALS)
    try:
        # Lazily create and close a client per call. Startup requires no key.
        with genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(
                api_version="v1beta",
                timeout=REQUEST_TIMEOUT_MS,
                retry_options=types.HttpRetryOptions(attempts=1),
            ),
        ) as client:
            yield client
    except (httpx.TimeoutException, httpx2.TimeoutException, TimeoutError) as exc:
        raise TriageError(504, "Gemini request timed out.") from exc
    except errors.APIError as exc:
        if exc.code == 429:
            raise TriageError(503, QUOTA_EXHAUSTED) from exc
        if exc.code == 503:
            raise TriageError(503, "Gemini is busy. Try again shortly.") from exc
        if exc.code in (408, 504):
            raise TriageError(504, "Gemini request timed out.") from exc
        raise TriageError(502, "Gemini request failed.") from exc
    except Exception as exc:
        # SDK/transport exception text can contain credentials or ticket data.
        raise TriageError(502, "Gemini request failed.") from exc


def _as_json(messages: Sequence[CustomerMessage]) -> str:
    # JSON keeps message boundaries unambiguous whatever the customer types.
    return json.dumps([message.model_dump() for message in messages], ensure_ascii=False)


class GeminiProvider:
    community_instruction = COMMUNITY_SYSTEM_INSTRUCTION
    # Token counts of the latest response, for the benchmark.
    last_usage: types.GenerateContentResponseUsageMetadata | None = None

    def __init__(self) -> None:
        self.model = os.getenv("GEMINI_MODEL", "").strip() or DEFAULT_MODEL

    def generate(self, message: str) -> str:
        return self._generate(message, SYSTEM_INSTRUCTION, ModelTriage)

    def generate_community(self, messages: Sequence[CustomerMessage]) -> str:
        return self._generate(
            _as_json(messages), self.community_instruction, CommunityModelTriage
        )

    def generate_conversation(self, messages: Sequence[CustomerMessage]) -> str:
        return self._generate(
            _as_json(messages), CONVERSATION_SYSTEM_INSTRUCTION, ConversationModelTriage
        )

    def generate_policy_reply(
        self, messages: Sequence[CustomerMessage], policies: Sequence[PolicyText],
        language: Literal["en", "sw"] | None,
    ) -> str:
        contents = json.dumps({
            "messages": [message.model_dump() for message in messages],
            "policies": [policy.model_dump() for policy in policies],
        }, ensure_ascii=False)
        return self._generate(contents, policy_reply_instruction(language), PolicyReplyOutput)

    def _generate(
        self, contents: str, system_instruction: str, response_schema: type[BaseModel]
    ) -> str:
        with connect() as client:
            response = client.models.generate_content(
                model=self.model,
                contents=contents,
                config=types.GenerateContentConfig(
                    system_instruction=system_instruction,
                    response_mime_type="application/json",
                    # Not response_schema: Gemini rejects additionalProperties there.
                    response_json_schema=response_schema.model_json_schema(),
                ),
            )
            self.last_usage = response.usage_metadata
            # Independently validate raw JSON, even if the SDK parsed it.
            return response.text


def get_provider() -> TriageProvider:
    return GeminiProvider()
