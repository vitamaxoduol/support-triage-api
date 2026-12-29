"""Replay the follow-up conversation: python -m support_triage.demo [--live]

Needs the migrated PostgreSQL database in DATABASE_URL. Model replies are
simulated by default. --live makes 5 Gemini calls instead.
"""

import argparse
import json
import os
import secrets
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any
from uuid import uuid4

from dotenv import load_dotenv
from fastapi.testclient import TestClient

from support_triage.main import app
from support_triage.provider import get_provider
from support_triage.schemas import CustomerMessage

ROOT = Path(__file__).resolve().parents[1]
CONTROL = "Any update?"
CONVERSATION = [
    next(
        ticket["message"]
        for ticket in json.loads((ROOT / "examples" / "tickets.json").read_text())
        if ticket["id"] == "T06"
    ),
    "Yes, I tried resetting it twice.",
    "I’m back in now. The invoice opens, but clicking Download PDF gives me a blank page.",
    CONTROL,
]
EXPECTED_QUEUES = [
    "account-support", "account-support", "technical-support", "technical-support"
]


def _reply(category: str, issue: str, message_id: int, quote: str, draft: str) -> str:
    return json.dumps({
        "category": category,
        "active_issue": issue,
        "evidence": [{"message_id": message_id, "quote": quote}],
        "draft_reply": draft,
    })


_PDF = ("technical", "The invoice PDF opens a blank page.", 3,
        "clicking Download PDF gives me a blank page")
SIMULATED_REPLIES = {
    tuple(CONVERSATION[:1]): _reply(
        "account_access", "The customer cannot sign in.", 1, "I cannot get past sign-in",
        "Have you tried resetting your password?"),
    tuple(CONVERSATION[:2]): _reply(
        "account_access", "The customer still cannot sign in after two resets.", 2,
        "I tried resetting it twice", "What do you see after each reset?"),
    tuple(CONVERSATION[:3]): _reply(
        *_PDF, "Which browser were you using when the blank page appeared?"),
    tuple(CONVERSATION): _reply(
        *_PDF, "Your PDF download issue is still open. Which browser were you using?"),
    (CONTROL,): _reply(
        "unclear", "The customer wants an update but names no issue.", 1, CONTROL,
        "Which request would you like an update on?"),
}


class SimulatedProvider:
    """Fixed replies chosen by the exact messages received. Not a model."""

    model = "simulated"

    def __init__(self) -> None:
        self.before_reply: Callable[[list[str]], None] = lambda texts: None

    def generate_conversation(self, messages: Sequence[CustomerMessage]) -> str:
        texts = [message.text for message in messages]
        self.before_reply(texts)
        return SIMULATED_REPLIES[tuple(texts)]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m support_triage.demo")
    parser.add_argument("--live", action="store_true", help="call Gemini (5 requests)")
    live = parser.parse_args(argv).live
    load_dotenv(ROOT / ".env", override=False)
    if not os.getenv("STAFF_API_TOKEN", "").strip():
        # The demo runs in this process, so a throwaway credential is enough.
        os.environ["STAFF_API_TOKEN"] = secrets.token_hex(16)

    simulated = SimulatedProvider()
    if not live:
        app.dependency_overrides[get_provider] = lambda: simulated
    try:
        print("Model replies: " + ("LIVE Gemini" if live else "SIMULATED, not model results"))
        return 0 if _run(TestClient(app), None if live else simulated) else 1
    finally:
        app.dependency_overrides.pop(get_provider, None)


def _run(client: TestClient, simulated: SimulatedProvider | None) -> bool:
    headers = {"Authorization": f"Bearer {os.environ['STAFF_API_TOKEN'].strip()}"}

    def send(path: str, message: str) -> dict[str, Any]:
        response = client.post(
            path, json={"message": message},
            headers={**headers, "Idempotency-Key": str(uuid4())},
        )
        if response.is_error:
            raise SystemExit(f"Request failed ({response.status_code}): {response.json()['detail']}")
        return response.json()

    def show(message: str, result: dict[str, Any]) -> None:
        print(f"\n  Customer: {message}")
        print(f"  Queue: {result['previous_queue'] or '(new)'} -> {result['assigned_queue']}")
        print(f"  Issue: {result['active_issue']}")
        for item in result["evidence"] or []:
            print(f"  Evidence: message {item['message_id']}: \"{item['quote']}\"")
        print(f"  Draft: {result['draft_reply']}")

    ok = True
    print("\n1. One conversation, four messages")
    path = "/tickets"
    for message, expected in zip(CONVERSATION, EXPECTED_QUEUES, strict=True):
        result = send(path, message)
        path = f"/tickets/{result['ticket_id']}/messages"
        show(message, result)
        ok &= result["assigned_queue"] == expected
    ok &= any(item["message_id"] == 3 for item in result["evidence"])

    print("\n2. Decision history")
    history = client.get(f"/tickets/{result['ticket_id']}", headers=headers).json()
    for decision in history["decisions"]:
        print(f"  v{decision['version']} {decision['assigned_queue']:<18} {decision['active_issue']}")
    ok &= len(history["decisions"]) == 4

    print("\n3. Control: the same last message on its own ticket")
    control = send("/tickets", CONTROL)
    show(CONTROL, control)
    ok &= control["assigned_queue"] == "manual-review"

    if simulated:
        print("\n4. Delayed reply: message 3 arrives while message 2 is being analyzed")
        path = f"/tickets/{send('/tickets', CONVERSATION[0])['ticket_id']}/messages"

        def interrupt(texts: list[str]) -> None:
            if len(texts) == 2:
                newer = send(path, CONVERSATION[2])
                print(f"  Message 3 finishes first: {newer['assigned_queue']}")

        simulated.before_reply = interrupt
        late = send(path, CONVERSATION[1])
        print(f"  Message 2 finishes late: superseded={late['superseded']}, "
              f"queue stays {late['assigned_queue']}")
        ok &= late["superseded"] and late["assigned_queue"] == "technical-support"

    print("\nAll queues matched." if ok else "\nSome results did not match.")
    return ok


if __name__ == "__main__":
    raise SystemExit(main())
