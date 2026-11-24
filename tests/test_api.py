import json

import pytest


MESSAGE = "My renewal was charged twice, but I only received one invoice."


@pytest.mark.parametrize(
    ("category", "queue"),
    [
        ("billing", "billing-support"),
        ("account_access", "account-support"),
        ("technical", "technical-support"),
        ("unclear", "manual-review"),
    ],
)
def test_all_routes(client, fake_provider, model_output, category, queue):
    model_output["category"] = category
    fake_provider.generate.return_value = json.dumps(model_output)
    response = client.post("/tickets/triage", json={"message": MESSAGE})
    assert response.status_code == 200
    assert response.json() == {**model_output, "assigned_queue": queue}
    fake_provider.generate.assert_called_once_with(MESSAGE)


@pytest.mark.parametrize(
    "body",
    [{}, {"message": ""}, {"message": " \t\n "}, {"message": "x" * 5001},
     {"message": None}, {"message": 123}, {"message": ["hello"]},
     {"message": "hello", "expected_category": "billing"}],
)
def test_invalid_input_never_calls_provider(client, fake_provider, body):
    assert client.post("/tickets/triage", json=body).status_code == 422
    fake_provider.generate.assert_not_called()


def test_invalid_json_never_calls_provider(client, fake_provider):
    response = client.post(
        "/tickets/triage", content="{bad", headers={"Content-Type": "application/json"}
    )
    assert response.status_code == 422
    fake_provider.generate.assert_not_called()


@pytest.mark.parametrize("message", ["x", "x" * 5000, MESSAGE])
def test_trim_before_length_validation(client, fake_provider, model_output, message):
    model_output["evidence_quote"] = message
    fake_provider.generate.return_value = json.dumps(model_output)
    response = client.post("/tickets/triage", json={"message": f" \t{message}\n "})
    assert response.status_code == 200
    fake_provider.generate.assert_called_once_with(message)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("evidence_quote", "a fabricated quote"),
        ("evidence_quote", "charged one invoice"),  # Not contiguous.
        ("evidence_quote", "Charged twice"),  # Case must match.
        ("evidence_quote", " charged twice "),  # Cannot trim to make it valid.
        ("evidence_quote", ""),
        ("evidence_quote", " \t"),
        ("category", "sales"),
        ("summary", ""),
        ("summary", "\n "),
        ("draft_reply", ""),
        ("draft_reply", " \t"),
        ("draft_reply", 123),
    ],
)
def test_real_output_validation(client, fake_provider, model_output, field, value):
    model_output[field] = value
    fake_provider.generate.return_value = json.dumps(model_output)
    response = client.post("/tickets/triage", json={"message": MESSAGE})
    assert response.status_code == 502
    assert response.json() == {"detail": "Gemini returned invalid output."}


@pytest.mark.parametrize("output", ["not JSON", "{}", "[]", "null", "", None])
def test_malformed_output(client, fake_provider, output):
    fake_provider.generate.return_value = output
    response = client.post("/tickets/triage", json={"message": MESSAGE})
    assert response.status_code == 502
    assert response.json() == {"detail": "Gemini returned invalid output."}


def test_model_cannot_assign_queue(client, fake_provider, model_output):
    model_output["assigned_queue"] = "untrusted-queue"
    fake_provider.generate.return_value = json.dumps(model_output)
    assert client.post("/tickets/triage", json={"message": MESSAGE}).status_code == 502
