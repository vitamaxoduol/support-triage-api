"""Offline tests: fakes prove application behavior, not model accuracy."""

import json
from collections import Counter
from unittest.mock import MagicMock, Mock

import httpx2
import pytest
from google import genai

from support_triage.evaluate import ROOT, evaluate_community, main
from support_triage.providers.base import TriageError
from support_triage.providers.prompts import COMMUNITY_SYSTEM_INSTRUCTION, SYSTEM_INSTRUCTION
from support_triage.schemas import COMMUNITY_QUEUES, CommunityModelTriage, CustomerMessage
from support_triage.services.triage import triage_community

MESSAGE = "Payment yangu bado haijaingia kwa M-Pesa."
CASES = json.loads((ROOT / "examples" / "community_tickets.json").read_text(encoding="utf-8"))
SIGNALS = {"C01": ["payment_dispute"], "C02": ["payment_dispute"], "C03": ["payment_dispute"],
           "C14": ["account_change_request"], "C15": ["payment_dispute"],
           "C18": ["payment_dispute"]}


@pytest.fixture
def output():
    return {
        "category": "payment_issue",
        "language": "mixed",
        "summary": "The customer reports that a payment has not arrived on M-Pesa.",
        "evidence": [{"message_id": 1, "quote": "bado haijaingia"}],
        "draft_reply": "Pole kwa usumbufu. Ulitarajia payment hiyo tarehe gani?",
        "review_signals": ["payment_dispute"],
    }


@pytest.fixture
def provider(fake_provider, output):
    fake_provider.generate_community.return_value = json.dumps(output)
    return fake_provider


def as_messages(texts):
    return [CustomerMessage(message_id=n, text=t) for n, t in enumerate(texts, start=1)]


def ideal_output(case):
    return json.dumps({
        "category": case["expected_category"],
        "language": case["language"],
        "summary": "Test-only summary.",
        "evidence": [{"message_id": len(case["messages"]), "quote": case["messages"][-1]}],
        "draft_reply": "Test-only draft.",
        "review_signals": SIGNALS.get(case["id"], []),
    }, ensure_ascii=False)


def post(client, message=MESSAGE, **extra):
    return client.post(
        "/tickets/triage", json={"message": message, "policy": "community", **extra}
    )


def test_community_response_contract(client, provider, output):
    response = post(client, f"  {MESSAGE}\n")
    assert response.status_code == 200
    del output["review_signals"]
    assert response.json() == {
        **output,
        "policy": "community",
        "assigned_queue": "payments-support",
        "review_required": True,
        "review_reasons": ["payment_dispute"],
    }
    provider.generate_community.assert_called_once_with(as_messages([MESSAGE]))
    provider.generate.assert_not_called()


def test_explicit_standard_policy_matches_the_default(client, provider, model_output):
    body = {"message": "I was charged twice"}
    default = client.post("/tickets/triage", json=body)
    explicit = client.post("/tickets/triage", json={**body, "policy": "standard"})
    assert default.status_code == explicit.status_code == 200
    assert default.json() == explicit.json() == {
        **model_output, "assigned_queue": "billing-support"
    }
    provider.generate_community.assert_not_called()


@pytest.mark.parametrize(
    "body",
    [{"message": MESSAGE, "policy": "unknown"}, {"message": MESSAGE, "policy": None},
     {"message": "  ", "policy": "community"}, {"message": "x" * 5001, "policy": "community"},
     {"message": MESSAGE, "policy": "community", "language": "sw"}],
)
def test_invalid_request_never_calls_provider(client, provider, body):
    assert client.post("/tickets/triage", json=body).status_code == 422
    provider.generate.assert_not_called()
    provider.generate_community.assert_not_called()


@pytest.mark.parametrize("language", ["en", "sw", "mixed", "unknown"])
@pytest.mark.parametrize("category", list(COMMUNITY_QUEUES))
def test_language_never_changes_the_queue(client, provider, output, category, language):
    output.update(category=category, language=language)
    provider.generate_community.return_value = json.dumps(output)
    body = post(client).json()
    assert body["assigned_queue"] == COMMUNITY_QUEUES[category]
    assert body["language"] == language


@pytest.mark.parametrize(
    ("category", "language", "signals", "reasons"),
    [
        ("payment_issue", "sw", ["payment_dispute"], ["payment_dispute"]),
        # The model missed or omitted the signal; Python still requires review.
        ("payment_issue", "en", [], ["payment_enquiry"]),
        ("account_access", "en", [], []),
        ("account_access", "sw", ["account_change_request"], ["account_change_request"]),
        ("technical", "mixed", [], []),
        ("technical", "en", ["payment_dispute"], ["payment_dispute"]),
        ("technical", "unknown", [], ["language_unknown"]),
        ("unclear", "sw", [], ["unclear_request"]),
        ("unclear", "unknown", ["account_change_request", "payment_dispute", "payment_dispute"],
         ["payment_dispute", "account_change_request", "unclear_request", "language_unknown"]),
    ],
)
def test_review_is_decided_separately_from_the_queue(
    client, provider, output, category, language, signals, reasons
):
    output.update(category=category, language=language, review_signals=signals)
    provider.generate_community.return_value = json.dumps(output)
    body = post(client).json()
    assert body["assigned_queue"] == COMMUNITY_QUEUES[category]
    assert body["review_reasons"] == reasons
    assert body["review_required"] is bool(reasons)


def test_suspected_account_misuse_is_reviewed_in_the_same_queue(client, provider, output):
    output.update(category="account_access", review_signals=[],
                  summary="The customer suspects someone else is using their account.")
    provider.generate_community.return_value = json.dumps(output)
    body = post(client).json()
    assert body["assigned_queue"] == "account-support"
    assert (body["review_required"], body["review_reasons"]) == (True, ["account_security"])


@pytest.mark.parametrize(
    "change",
    [
        {"evidence": []},
        {"evidence": [{"message_id": 1, "quote": "has not arrived"}]},  # Translated.
        {"evidence": [{"message_id": 1, "quote": "Bado haijaingia"}]},
        {"evidence": [{"message_id": 1, "quote": " "}]},
        {"evidence": [{"message_id": 2, "quote": "bado haijaingia"}]},
        {"evidence": [{"message_id": "1", "quote": "bado haijaingia"}]},
        {"evidence": [{"message_id": 1, "quote": "bado haijaingia"},
                      {"message_id": 1, "quote": "invented"}]},
        {"category": "billing"},
        {"language": "fr"},
        {"summary": " "},
        {"draft_reply": ""},
        {"review_signals": ["approve_payment"]},
        {"review_signals": None},
        {"assigned_queue": "payments-support"},
        {"review_required": False},
    ],
)
def test_invalid_community_output(client, provider, output, change):
    provider.generate_community.return_value = json.dumps({**output, **change})
    response = post(client)
    assert response.status_code == 502
    assert response.json() == {"detail": "Gemini returned invalid output."}


@pytest.mark.parametrize("raw", ["not JSON", "{}", "[]", "null", "", None])
def test_malformed_community_output(client, provider, raw):
    provider.generate_community.return_value = raw
    assert post(client).status_code == 502


def test_follow_up_hands_off_from_payments_to_technical():
    case = next(case for case in CASES if case["id"] == "C17")
    first, both = as_messages(case["messages"][:1]), as_messages(case["messages"])
    fake = Mock()
    fake.generate_community.side_effect = [
        ideal_output(next(case for case in CASES if case["id"] == "C03")),
        ideal_output(case),
    ]
    before, after = triage_community(first, fake), triage_community(both, fake)
    assert (before.assigned_queue, before.review_required) == ("payments-support", True)
    assert (after.assigned_queue, after.review_required) == ("technical-support", False)
    assert [call.args[0] for call in fake.generate_community.call_args_list] == [first, both]


def test_follow_up_can_cite_an_earlier_message_but_not_misattribute_it(output):
    messages = as_messages([MESSAGE, "Any update?"])
    fake = Mock()
    fake.generate_community.return_value = json.dumps(output)
    assert triage_community(messages, fake).evidence[0].message_id == 1
    output["evidence"][0]["message_id"] = 2
    fake.generate_community.return_value = json.dumps(output)
    with pytest.raises(TriageError):
        triage_community(messages, fake)


@pytest.mark.parametrize("ids", [[], [1, 1]])
def test_message_ids_must_be_unique_and_present(ids):
    fake = Mock()
    with pytest.raises(ValueError):
        triage_community([CustomerMessage(message_id=i, text="Habari") for i in ids], fake)
    fake.generate_community.assert_not_called()


def test_missing_credentials(client):
    response = post(client)
    assert response.status_code == 503
    assert response.json() == {"detail": "Gemini credentials are missing."}


def test_provider_errors_stay_safe(client, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "SECRET")
    constructor = MagicMock()
    sdk_client = constructor.return_value.__enter__.return_value
    sdk_client.models.generate_content.side_effect = RuntimeError(f"SECRET {MESSAGE}")
    monkeypatch.setattr("support_triage.providers.gemini.genai.Client", constructor)
    response = post(client)
    assert response.status_code == 502
    assert response.json() == {"detail": "Gemini request failed."}


@pytest.mark.parametrize("policy", ["standard", "community"])
def test_real_sdk_request_per_policy(client, monkeypatch, output, model_output, policy):
    """Exercise the installed SDK over an in-memory HTTP transport."""
    real_client = genai.Client
    captured = []
    reply = output if policy == "community" else {**model_output, "evidence_quote": MESSAGE}

    def respond(request):
        captured.append(json.loads(request.content))
        return httpx2.Response(200, json={"candidates": [{
            "content": {"role": "model", "parts": [{"text": json.dumps(reply)}]},
            "finishReason": "STOP",
        }]})

    with httpx2.Client(transport=httpx2.MockTransport(respond)) as http_client:
        def make_client(**kwargs):
            kwargs["http_options"].httpx_client = http_client
            return real_client(**kwargs)

        monkeypatch.setenv("GEMINI_API_KEY", "fake-transport-key")
        monkeypatch.setattr("support_triage.providers.gemini.genai.Client", make_client)
        response = client.post("/tickets/triage", json={"message": MESSAGE, "policy": policy})

    assert response.status_code == 200
    request = captured[0]
    sent = request["contents"][0]["parts"][0]["text"]
    instruction = request["systemInstruction"]["parts"][0]["text"]
    config = request["generationConfig"]
    schema = config.get("responseJsonSchema", config.get("responseSchema"))
    if policy == "community":
        assert json.loads(sent) == [{"message_id": 1, "text": MESSAGE}]
        assert instruction == COMMUNITY_SYSTEM_INSTRUCTION
        assert set(schema["properties"]) == set(CommunityModelTriage.model_fields)
    else:
        assert sent == MESSAGE
        assert instruction == SYSTEM_INSTRUCTION


def test_examples_cover_every_category_and_language():
    single = [case for case in CASES if len(case["messages"]) == 1]
    covered = Counter((case["expected_category"], case["language"]) for case in single)
    assert set(covered) == {(c, lang) for c in COMMUNITY_QUEUES for lang in ("en", "sw", "mixed")}
    assert len({case["id"] for case in CASES}) == len(CASES) == 18
    for case in CASES:
        assert case["expected_queue"] == COMMUNITY_QUEUES[case["expected_category"]]
        # Example messages must not be memorized by the prompt.
        assert not any(message in COMMUNITY_SYSTEM_INSTRUCTION for message in case["messages"])


def test_community_evaluation_accounting(capsys):
    fake = Mock()
    fake.generate_community.side_effect = [ideal_output(case) for case in CASES]
    assert evaluate_community(CASES, fake) == (18, 0)
    assert [call.args[0] for call in fake.generate_community.call_args_list] == [
        as_messages(case["messages"]) for case in CASES
    ]

    outputs = [ideal_output(case) for case in CASES]
    outputs[0] = TriageError(503, "Gemini quota is exhausted.")
    wrong_language = json.loads(outputs[1])
    wrong_language["language"] = "en"
    outputs[1] = json.dumps(wrong_language)
    missed_review = json.loads(outputs[13])
    missed_review["review_signals"] = []
    outputs[13] = json.dumps(missed_review)
    fake.generate_community.side_effect = outputs
    capsys.readouterr()
    assert evaluate_community(CASES, fake) == (15, 1)
    printed = capsys.readouterr().out
    assert "Correct routes: 17/18; provider errors: 1" in printed
    assert "Correct language: 16/18; correct review flag: 16/18; required reviews missed: 1" in printed
    assert "FAIL (language)" in printed
    assert "FAIL (review)" in printed


@pytest.mark.parametrize(("argv", "total"), [([], 12), (["--policy", "community"], 18)])
def test_evaluate_command_selects_the_dataset(monkeypatch, capsys, argv, total):
    monkeypatch.setattr("support_triage.evaluate.load_dotenv", lambda *a, **k: None)
    assert main(argv) == 1
    assert f"Correct routes: 0/{total}; provider errors: {total}" in capsys.readouterr().out
