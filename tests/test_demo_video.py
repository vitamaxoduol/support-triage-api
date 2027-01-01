"""The video command. Fakes stand in for Gemini, so this does not check real answers."""

import json
from types import SimpleNamespace

import pytest

from support_triage import demo_video
from support_triage.database import session_factory
from support_triage.services.policies import load_sections, update_index
from test_policies import FakeEmbedder, MISSING_SW


@pytest.fixture
def gemini(migrated_database, monkeypatch, tmp_path):
    """Count the calls, and keep saved answers out of the project."""
    calls = []

    def community(messages):
        calls.append([item.text for item in messages])
        payment = len(messages) > 1 or messages[0].text != demo_video.VAGUE
        return json.dumps({
            "category": "payment_issue" if payment else "unclear", "language": "sw",
            "summary": "Test-only summary.", "draft_reply": "Test-only draft.",
            "evidence": [{"message_id": 1, "quote": messages[0].text}], "review_signals": []})

    def policy_reply(messages, policies, language):
        calls.append("policy")
        return json.dumps({"answered": True, "draft_reply": "Unapaswa kutaja mwezi.", "citations": [
            {"section_id": policies[0].section_id, "quote": policies[0].text[:30]}]})

    fake = SimpleNamespace(model="gemini-3.5-flash-lite", generate_community=community,
                           generate_policy_reply=policy_reply)
    embedder = FakeEmbedder({demo_video.QUESTION: MISSING_SW.section_id})
    embedder.model = demo_video.EMBEDDING_MODEL
    monkeypatch.setattr(demo_video, "GeminiProvider", lambda: fake)
    monkeypatch.setattr(demo_video, "GeminiEmbedder", lambda: embedder)
    monkeypatch.setattr(demo_video, "ANSWERS", tmp_path / "answers.json")
    monkeypatch.setattr(demo_video, "load_dotenv", lambda *args, **kwargs: None)
    monkeypatch.setenv("DATABASE_URL", migrated_database)
    monkeypatch.setenv("STAFF_API_TOKEN", "")
    monkeypatch.setenv("STAFF_TOKENS", "")
    update_index(session_factory(), embedder, load_sections())
    return calls


def test_answers_are_saved_once_then_replayed(gemini, capsys):
    with pytest.raises(SystemExit, match="not saved"):
        demo_video.main([])
    assert gemini == []
    demo_video.main(["--live"])
    first = capsys.readouterr().out
    assert len(gemini) == 6
    demo_video.main([])
    assert len(gemini) == 6  # The second take made no calls.
    assert capsys.readouterr().out == first[first.rindex("\n  Support triage"):]
    assert "required: " in first and "account_security" in first
    assert "[PHONE]" in first
    assert MISSING_SW.body[:30] in first
    assert "80 of 84" in first and "51 of 52" in first


def test_the_phone_number_is_never_saved(gemini):
    demo_video.main(["--live"])
    assert "0712" not in demo_video.ANSWERS.read_text("utf-8")
