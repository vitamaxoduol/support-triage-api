import json
from unittest.mock import Mock

from support_triage.evaluate import ROOT, evaluate
from support_triage.providers.base import TriageError


def test_evaluation_counts_mismatches_and_errors_without_leaking_labels(capsys):
    tickets = json.loads((ROOT / "examples" / "tickets.json").read_text())
    assert len(tickets) == 12
    assert [ticket["id"] for ticket in tickets] == [f"T{i:02}" for i in range(1, 13)]
    responses = []
    for ticket in tickets:
        responses.append(json.dumps({
            "category": ticket["expected_category"],
            "summary": "Test-only summary.",
            "evidence_quote": ticket["message"],
            "draft_reply": "Could you share more details?",
        }))
    responses[0] = TriageError(503, "Gemini quota is exhausted.")
    mismatch = json.loads(responses[1])
    mismatch["category"] = "technical"
    responses[1] = json.dumps(mismatch)
    provider = Mock()
    provider.generate.side_effect = responses

    assert evaluate(tickets, provider) == (10, 1)
    assert [call.args for call in provider.generate.call_args_list] == [
        (ticket["message"],) for ticket in tickets
    ]
    output = capsys.readouterr().out
    assert "Correct routes: 10/12; provider errors: 1" in output
    rows = [line for line in output.splitlines() if line.startswith("T")]
    assert len(rows) == 12
    assert "ERROR" in rows[0]
    assert "FAIL" in rows[1]
    assert sum("PASS" in row for row in rows) == 10
