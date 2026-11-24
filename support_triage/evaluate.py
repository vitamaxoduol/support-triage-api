"""Run with: python -m support_triage.evaluate"""

import json
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv

from support_triage.provider import GeminiProvider, TriageError, TriageProvider
from support_triage.schemas import TicketRequest
from support_triage.triage import triage_ticket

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


def main() -> int:
    load_dotenv(ROOT / ".env", override=False)
    tickets = json.loads((ROOT / "examples" / "tickets.json").read_text())
    provider = GeminiProvider()
    print(f"Model: {provider.model}; UTC date: {datetime.now(timezone.utc).date()}")
    correct, provider_errors = evaluate(tickets, provider)
    return 0 if correct == len(tickets) and provider_errors == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
