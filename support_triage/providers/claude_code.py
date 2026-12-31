"""Run the benchmark on Claude through the signed-in Claude Code command line.

For the benchmark only. Calls count toward the user's own Claude plan. The API
always uses Gemini.
"""

import json
import os
import subprocess
import tempfile
from types import SimpleNamespace

from pydantic import BaseModel

from support_triage.providers.base import TriageError
from support_triage.providers.gemini import GeminiProvider

CLAUDE_MODEL = "claude-haiku-5-5"
EFFORT = "medium"
PLAN_LIMIT = "The Claude plan limit was reached or sign-in is needed."
TIMEOUT_SECONDS = 120


class ClaudeCodeProvider(GeminiProvider):
    """Replace only the model call, so prompts, schemas and checks stay the same."""

    def __init__(self, community_instruction: str) -> None:
        self.model = CLAUDE_MODEL
        self.community_instruction = community_instruction

    def _generate(
        self, contents: str, system_instruction: str, response_schema: type[BaseModel]
    ) -> str:
        command = [
            "claude", "-p", "--model", self.model, "--effort", EFFORT,
            "--system-prompt", system_instruction,
            "--json-schema", json.dumps(response_schema.model_json_schema()),
            "--output-format", "json", "--no-session-persistence",
            # No tools, project files, personal settings, skills or servers.
            "--tools", "", "--safe-mode", "--setting-sources", "", "--strict-mcp-config",
            "--disable-slash-commands",
        ]
        # Without these variables an API key cannot be billed by accident.
        env = {
            key: value for key, value in os.environ.items()
            if not key.startswith(("ANTHROPIC", "CLAUDE", "GEMINI", "GOOGLE", "STAFF", "DATABASE"))
        }
        try:
            with tempfile.TemporaryDirectory() as empty_folder:
                done = subprocess.run(
                    command, input=contents, capture_output=True, text=True, env=env,
                    cwd=empty_folder, timeout=TIMEOUT_SECONDS, check=False,
                )
            reply = json.loads(done.stdout)
        except subprocess.TimeoutExpired as exc:
            raise TriageError(504, "Claude request timed out.") from exc
        except (OSError, ValueError) as exc:
            raise TriageError(502, "Claude request failed.") from exc
        if reply.get("is_error"):
            if reply.get("api_error_status") in (401, 403, 429):
                raise TriageError(503, PLAN_LIMIT)
            if reply.get("subtype") != "error_max_structured_output_retries":
                raise TriageError(502, "Claude request failed.")
        usage = reply.get("usage", {})
        self.last_usage = SimpleNamespace(
            prompt_token_count=sum(usage.get(key, 0) for key in (
                "input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")),
            candidates_token_count=usage.get("output_tokens", 0),
            thoughts_token_count=usage.get("output_tokens_details", {}).get("thinking_tokens", 0),
        )
        # The answer and its acceptance are two turns. More means Claude Code asked the
        # model to repair its answer, a second chance that Gemini does not get.
        repaired = reply.get("num_turns") != 2
        if repaired or reply.get("is_error") or "structured_output" not in reply:
            return ""
        return json.dumps(reply["structured_output"], ensure_ascii=False)
