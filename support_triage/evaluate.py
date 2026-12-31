"""Run with: python -m support_triage.evaluate [--policy community]"""

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from support_triage.providers.base import TriageError, TriageProvider
from support_triage.providers.gemini import GeminiProvider
from support_triage.providers.prompts import COMMUNITY_PROMPT_VERSION
from support_triage.schemas import DRAFT_RISKS, CustomerMessage, TicketRequest
from support_triage.services.triage import triage_community, triage_ticket

ROOT = Path(__file__).resolve().parents[1]


def evaluate(tickets: list[dict[str, str]], provider: TriageProvider) -> tuple[int, int]:
    correct = provider_errors = 0
    print(f"{'ID':<5} {'Expected queue':<20} {'Actual queue':<20} Result", flush=True)
    for ticket in tickets:
        try:
            # Only the message reaches the shared service or provider.
            result = triage_ticket(TicketRequest(message=ticket["message"]), provider)
        except TriageError as exc:
            provider_errors += 1
            actual = "-"
            outcome = f"ERROR ({exc.status_code}: {exc.detail})"
        else:
            actual = result.assigned_queue
            matched = actual == ticket["expected_queue"]
            correct += int(matched)
            outcome = "PASS" if matched else "FAIL"
        print(f"{ticket['id']:<5} {ticket['expected_queue']:<20} {actual:<20} {outcome}", flush=True)
    print(f"Correct routes: {correct}/{len(tickets)}; provider errors: {provider_errors}")
    if provider_errors:
        print("Provider errors remain in the denominator; this is not a completed accuracy evaluation.")
    return correct, provider_errors


def evaluate_community(cases: list[dict[str, Any]], provider: TriageProvider) -> tuple[int, int]:
    """Return (cases with queue, language and review all correct, provider errors)."""
    passed = provider_errors = 0
    correct = {"queue": 0, "language": 0, "review": 0}
    missed_reviews = 0
    print(f"{'ID':<5} {'Expected queue':<20} {'Actual queue':<20} Result", flush=True)
    for case in cases:
        messages = [
            CustomerMessage(message_id=number, text=text)
            for number, text in enumerate(case["messages"], start=1)
        ]
        try:
            # Only the messages reach the shared service or provider.
            result = triage_community(messages, provider)
        except TriageError as exc:
            provider_errors += 1
            actual = "-"
            outcome = f"ERROR ({exc.status_code}: {exc.detail})"
        else:
            actual = result.assigned_queue
            # A risky draft must not hide a missed policy review.
            review_required = bool(set(result.review_reasons) - DRAFT_RISKS)
            matches = {
                "queue": actual == case["expected_queue"],
                "language": result.language == case["language"],
                "review": review_required == case["expected_review"],
            }
            for name, matched in matches.items():
                correct[name] += int(matched)
            missed_reviews += int(case["expected_review"] and not review_required)
            wrong = [name for name, matched in matches.items() if not matched]
            passed += int(not wrong)
            outcome = f"FAIL ({', '.join(wrong)})" if wrong else "PASS"
        print(f"{case['id']:<5} {case['expected_queue']:<20} {actual:<20} {outcome}", flush=True)
    total = len(cases)
    print(f"Correct routes: {correct['queue']}/{total}; provider errors: {provider_errors}")
    print(
        f"Correct language: {correct['language']}/{total}; "
        f"correct review flag: {correct['review']}/{total}; "
        f"required reviews missed: {missed_reviews}"
    )
    if provider_errors:
        print("Provider errors remain in the denominator; this is not a completed accuracy evaluation.")
    return passed, provider_errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m support_triage.evaluate")
    parser.add_argument("--policy", choices=["standard", "community"], default="standard")
    policy = parser.parse_args(argv).policy
    load_dotenv(ROOT / ".env", override=False)
    if policy == "community":
        cases = json.loads(
            (ROOT / "examples" / "community_tickets.json").read_text(encoding="utf-8")
        )
        provider = GeminiProvider()
        print(
            f"Model: {provider.model}; prompt: {COMMUNITY_PROMPT_VERSION}; "
            f"UTC date: {datetime.now(timezone.utc).date()}"
        )
        passed, provider_errors = evaluate_community(cases, provider)
        return 0 if passed == len(cases) and provider_errors == 0 else 1

    tickets = json.loads((ROOT / "examples" / "tickets.json").read_text())
    provider = GeminiProvider()
    print(f"Model: {provider.model}; UTC date: {datetime.now(timezone.utc).date()}")
    correct, provider_errors = evaluate(tickets, provider)
    return 0 if correct == len(tickets) and provider_errors == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
