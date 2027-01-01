"""The demo video, one scene at a time. Press Enter for the next scene.

python -m support_triage.demo_video         # shows saved Gemini answers, no calls
python -m support_triage.demo_video --live  # asks Gemini for missing answers and saves them

Needs the migrated database in DATABASE_URL and the policy index. The words to say are in
docs/demo-video.md.
"""

import argparse
import hashlib
import json
import os
import secrets
import sys
import textwrap
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from dotenv import load_dotenv
from fastapi.testclient import TestClient

from support_triage import benchmark
from support_triage.main import app
from support_triage.providers.base import TriageError
from support_triage.providers.embeddings import EMBEDDING_MODEL, GeminiEmbedder, get_embedder
from support_triage.providers.gemini import GeminiProvider, get_provider
from support_triage.providers.prompts import COMMUNITY_SYSTEM_INSTRUCTION, policy_reply_instruction
from support_triage.schemas import CustomerMessage, PolicyText

ROOT = Path(__file__).resolve().parents[1]
ANSWERS = ROOT / "examples" / "demo_video_answers.json"

# All fictional.
VAGUE = "Any update?"
PAYMENT = "Payment yangu bado haijaingia kwa M-Pesa."
MISUSE = "Nadhani someone else anatumia account yangu. Number yangu ni 0712 345 678."
QUESTION = "Sijaona pesa za mwezi uliopita hadi leo. Nifanye nini?"


class SavedAnswers:
    """Real Gemini answers, saved so that every take of the video is the same.

    An answer belongs to its exact prompt and messages. Changing either needs a new call.
    """

    def __init__(self, live: bool) -> None:
        self.live = live
        self.saved = json.loads(ANSWERS.read_text("utf-8")) if ANSWERS.exists() else {
            "model": GeminiProvider().model, "answers": {}}
        self.model = self.saved["model"]
        self.gemini = GeminiProvider()
        self.gemini.model = self.model

    def _answer(self, asked: list[Any], call: Callable[[], Any]) -> Any:
        key = hashlib.sha256(json.dumps(asked).encode()).hexdigest()[:16]
        if key not in self.saved["answers"]:
            if not self.live:
                raise TriageError(503, "This answer is not saved. Run again with --live.")
            self.saved["answers"][key] = call()
            ANSWERS.write_text(
                json.dumps(self.saved, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        return self.saved["answers"][key]

    def generate_community(self, messages: Sequence[CustomerMessage]) -> str:
        return self._answer(
            [COMMUNITY_SYSTEM_INSTRUCTION, [item.model_dump() for item in messages]],
            lambda: self.gemini.generate_community(messages))

    def generate_policy_reply(
        self, messages: Sequence[CustomerMessage], policies: Sequence[PolicyText],
        language: Literal["en", "sw"] | None,
    ) -> str:
        return self._answer(
            [policy_reply_instruction(language), [item.model_dump() for item in messages],
             [item.model_dump() for item in policies]],
            lambda: self.gemini.generate_policy_reply(messages, policies, language))


class SavedEmbedder:
    model = EMBEDDING_MODEL

    def __init__(self, answers: SavedAnswers) -> None:
        self.answers = answers

    def embed_queries(self, queries: Sequence[str]) -> list[list[float]]:
        return self.answers._answer(
            [self.model, list(queries)],
            lambda: [[round(value, 5) for value in vector]
                     for vector in GeminiEmbedder().embed_queries(queries)])


def say(label: str, text: object) -> None:
    lines = textwrap.wrap(str(text), 62) or [""]
    print(f"  {label:<15}{lines[0]}")
    for line in lines[1:]:
        print(" " * 17 + line)


def scene(title: str) -> None:
    if sys.stdin.isatty():
        input()
    if sys.stdout.isatty():
        print("\033[2J\033[H", end="")
    print(f"\n  {title}\n  {'-' * len(title)}\n")


def routes(split: str, model: str) -> str:
    path = benchmark.results_path(split, model, benchmark.COMMUNITY_PROMPT_VERSION, "full")
    score = benchmark.summarize(benchmark.load_cases(split), benchmark.read_records(path))
    return f"{score['routes']} of {score['attempted']}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m support_triage.demo_video")
    parser.add_argument("--live", action="store_true", help="ask Gemini for missing answers")
    live = parser.parse_args(argv).live
    load_dotenv(ROOT / ".env", override=False)
    # The demo runs in this process, so throwaway tokens are enough. None is printed.
    staff, reviewer = secrets.token_hex(16), secrets.token_hex(16)
    os.environ.update(STAFF_API_TOKEN=staff, STAFF_TOKENS=f"reviewer:{reviewer}")
    answers = SavedAnswers(live)
    app.dependency_overrides[get_provider] = lambda: answers
    app.dependency_overrides[get_embedder] = lambda: SavedEmbedder(answers)
    try:
        show(TestClient(app), staff, reviewer, answers.model)
    finally:
        app.dependency_overrides.clear()
    return 0


def show(client: TestClient, staff: str, reviewer: str, model: str) -> None:
    def post(path: str, body: dict[str, Any] | None = None, token: str = staff) -> dict[str, Any]:
        response = client.post(path, json=body, headers={
            "Authorization": f"Bearer {token}", "Idempotency-Key": str(uuid4())})
        if response.is_error:
            raise SystemExit(f"Stopped ({response.status_code}): {response.json()['detail']}")
        return response.json()

    def open_ticket(message: str) -> dict[str, Any]:
        return post("/tickets", {"message": message, "policy": "community"})

    print("\n  Support triage: English, Kiswahili and mixed messages")
    print(f"  Fictional data. Saved answers from {model}.")

    scene("1. A conversation in two languages")
    say("Customer", PAYMENT)
    ticket = open_ticket(PAYMENT)
    say("Queue", ticket["assigned_queue"])
    print()
    say("Customer", VAGUE)
    ticket = post(f"/tickets/{ticket['ticket_id']}/messages", {"message": VAGUE})
    say("Queue", ticket["assigned_queue"])
    say("Issue", ticket["active_issue"])

    scene("2. A safety risk")
    say("Customer", MISUSE)
    ticket = open_ticket(MISUSE)
    stored = client.get(f"/tickets/{ticket['ticket_id']}",
                        headers={"Authorization": f"Bearer {staff}"}).json()
    say("Sent to the AI", stored["messages"][0]["text"])
    say("Queue", ticket["assigned_queue"])
    say("Staff review", "required: " + ", ".join(ticket["review_reasons"]))

    scene("3. A suggested reply that quotes the policy")
    say("Customer", QUESTION)
    ticket = open_ticket(QUESTION)
    reply = post(f"/tickets/{ticket['ticket_id']}/policy-reply")
    say("Suggestion", reply["draft_reply"] or "No policy answers this.")
    for item in reply["citations"]:
        say("Policy quote", f"{item['section_id']}: \"{item['quote']}\"")
    say("Sent", "No. Staff decide.")

    scene("4. The AI guesses, and a person corrects it")
    say("Customer", f"{VAGUE} (a new customer, with no earlier message)")
    alone = open_ticket(VAGUE)
    say("AI", alone["assigned_queue"])
    say("AI summary", alone["active_issue"])
    say("Staff review", "required: " + ", ".join(alone["review_reasons"]))
    print()
    decision = post(f"/tickets/{alone['ticket_id']}/review", {
        "expected_version": alone["version"], "category": "unclear",
        "reason": "The customer never mentioned a payment."}, reviewer)["decisions"][-1]
    say("Staff", decision["assigned_queue"])
    say("Reason", decision["reviewer_reason"])

    scene("5. What I measured, on fictional messages")
    say("Correct queue", f"{routes('heldout', model)} held-out messages")
    say("", f"{routes('hard', model)} harder messages")
    say("Limits", "AI wrote the test messages, so real ones will be harder.")
    say("", "Not yet tested with real customers.")
    print()


if __name__ == "__main__":
    raise SystemExit(main())
