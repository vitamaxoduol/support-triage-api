"""Stored-ticket behavior that needs no database server."""

import json
from unittest.mock import MagicMock

import pytest

from support_triage.providers.gemini import GeminiProvider
from support_triage.providers.prompts import (
    COMMUNITY_SYSTEM_INSTRUCTION,
    CONVERSATION_SYSTEM_INSTRUCTION,
)
from support_triage.schemas import ConversationModelTriage, CustomerMessage

KEY = {"Idempotency-Key": "key", "Authorization": "Bearer test-token"}


def test_stored_tickets_fail_closed_without_configuration(client, fake_provider, monkeypatch):
    body = {"message": "Any update?"}
    response = client.post("/tickets", json=body, headers=KEY)
    assert (response.status_code, response.json()) == (
        503, {"detail": "Staff access is not configured."})
    monkeypatch.setenv("STAFF_API_TOKEN", "test-token")
    response = client.post("/tickets", json=body, headers=KEY)
    assert (response.status_code, response.json()) == (
        503, {"detail": "Ticket storage is not configured."})
    fake_provider.generate_conversation.assert_not_called()


def test_unreachable_database_leaks_nothing(client, fake_provider, monkeypatch, caplog):
    monkeypatch.setenv("STAFF_API_TOKEN", "test-token")
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:SECRET@127.0.0.1:1/none")
    response = client.post("/tickets", json={"message": "PRIVATE text"}, headers=KEY)
    assert (response.status_code, response.json()) == (
        503, {"detail": "Ticket storage is unavailable."})
    assert "SECRET" not in caplog.text and "PRIVATE" not in caplog.text
    fake_provider.generate_conversation.assert_not_called()


def test_single_message_endpoint_needs_no_database_or_token(client, fake_provider):
    response = client.post("/tickets/triage", json={"message": "I was charged twice"})
    assert response.status_code == 200
    assert client.get("/tickets/triage").status_code == 405


def test_conversation_request_sends_ordered_messages_only(monkeypatch):
    constructor = MagicMock()
    generate = constructor.return_value.__enter__.return_value.models.generate_content
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setattr("support_triage.providers.gemini.genai.Client", constructor)
    messages = [CustomerMessage(message_id=1, text='Quote " and\nnewline'),
                CustomerMessage(message_id=2, text="Siwezi kuingia")]
    GeminiProvider().generate_conversation(messages)
    kwargs = generate.call_args.kwargs
    assert json.loads(kwargs["contents"]) == [
        {"message_id": 1, "text": 'Quote " and\nnewline'},
        {"message_id": 2, "text": "Siwezi kuingia"},
    ]
    assert kwargs["config"].system_instruction == CONVERSATION_SYSTEM_INSTRUCTION
    assert kwargs["config"].system_instruction != COMMUNITY_SYSTEM_INSTRUCTION
    assert kwargs["config"].response_schema is None  # Gemini rejects our schemas there.
    assert kwargs["config"].response_json_schema == ConversationModelTriage.model_json_schema()


@pytest.mark.parametrize("raw", ["postgres://u:p@h/d", "postgresql://u:p@h/d",
                                 "postgresql+psycopg://u:p@h/d"])
def test_database_url_uses_the_installed_driver(monkeypatch, raw):
    from support_triage.database import database_url

    monkeypatch.setenv("DATABASE_URL", raw)
    assert database_url() == "postgresql+psycopg://u:p@h/d"
