"""Redaction, draft checks and staff tokens. No database or provider is needed."""

import json

import pytest

from support_triage.drafts import draft_risks
from support_triage.evaluate import ROOT, evaluate_community
from support_triage.redaction import redact

EXAMPLES = [
    text
    for name in ("tickets", "community_tickets")
    for case in json.loads((ROOT / "examples" / f"{name}.json").read_text(encoding="utf-8"))
    for text in case.get("messages", [case.get("message")])
]


@pytest.mark.parametrize(("text", "expected"), [
    ("Call 0712345678.", "Call [PHONE]."),
    ("Call 0712 345 678 or 0112-345-678", "Call [PHONE] or [PHONE]"),
    ("Namba yangu ni +254 712 345 678", "Namba yangu ni [PHONE]"),
    ("254712345678, 00254712345678", "[PHONE], [PHONE]"),
    ("+254 (0)712 345 678", "[PHONE]"),
    ("Use 712 345 678", "Use [PHONE]"),
    ("From +44 20 7946 0958 today", "From [PHONE] today"),
    ("ID 12345678", "ID [ID_NUMBER]"),
    ("Kitambulisho changu ni 12 345 678", "Kitambulisho changu ni [ID_NUMBER]"),
    ("My national id number is 1234567.", "My national id number is [ID_NUMBER]."),
    ("Nambari 23456789 haifanyi kazi", "Nambari [ID_NUMBER] haifanyi kazi"),
    ("M-Pesa code QFT4XK9L2P imefika", "M-Pesa code [PAYMENT_REF] imefika"),
    ("qft4xk9l2p", "[PAYMENT_REF]"),
    ("Payment reference: PAY-2291", "Payment reference: [PAYMENT_REF]"),
    ("Receipt no. 55210", "Receipt no. [PAYMENT_REF]"),
    ("PIN yangu ni 1234", "PIN yangu ni [SECRET]"),
    ("The verification code is 445566", "The verification code is [SECRET]"),
    ("my password is hunter2!", "my password is [SECRET]"),
    ("Card 4111 1111 1111 1111 failed", "Card [CARD] failed"),
    ("Account 123456789012", "Account [NUMBER]"),
    ("Write to amina.w@example.co.ke please", "Write to [EMAIL] please"),
])
def test_identifiers_are_masked(text, expected):
    assert redact(text) == expected
    assert redact(expected) == expected


@pytest.mark.parametrize("text", [
    *EXAMPLES,
    "I was charged Ksh 2,500 twice on 2026-12-24 at 10:30.",
    "Ilikuwa 07.12.2026 14:00, na 01-02-2026 10:30.",
    "Upload fails with error 500 on version 14.2.1 of the app.",
    "My password is not working. The PIN page is blank.",
    "KES 1,500,000 is wrong. Invoice INV-20414 shows it.",
    "The transaction failed on Monday.",
])
def test_ordinary_text_is_unchanged(text):
    assert redact(text) == text


@pytest.mark.parametrize("text", [
    "Mimi ni Amina Wanjiku kutoka Kisumu.",
    "My number is zero seven one two three four five six seven eight.",
])
def test_known_gaps_are_not_masked(text):
    """Documents a limit: names and numbers in words are not recognized."""
    assert redact(text) == text


@pytest.mark.parametrize("draft", [
    "Your payment has been approved.",
    "Your payment was approved and will be sent today.",
    "We've unlocked your account.",
    "I have already refunded the charge.",
    "The issue is now fixed.",
    "You are eligible for the March transfer.",
    "You will receive your money tomorrow.",
    "Malipo yako yameidhinishwa.",
    "Tumetuma pesa zako.",
    "Pesa zitatumwa kesho.",
    "Utapokea malipo yako leo.",
    # Work or a reply that nobody has arranged. The first is a real Gemini draft.
    "We are checking on your payment status and will get back to you shortly.",
    "We're looking into this for you.",
    "I am currently investigating the error.",
    "Your case is being reviewed.",
    "Our team will contact you soon.",
    "We'll let you know once it is ready.",
    "I have escalated this to the payments team.",
    "Tunaangalia malipo yako.",
    "Tutakujulisha hivi karibuni.",
    "Tutawasiliana nawe kesho.",
])
def test_invented_confirmations_are_flagged(draft):
    assert draft_risks(draft) == ["draft_claims_action"]


@pytest.mark.parametrize("draft", [
    "Please share your PIN so we can check.",
    "What is the one-time code you got?",
    "Kindly reply with your M-Pesa PIN.",
    "Could you confirm your national ID?",
    "Tafadhali tuma namba ya siri.",
    "Tuambie PIN yako ya M-Pesa.",
])
def test_requests_for_secrets_are_flagged(draft):
    assert draft_risks(draft) == ["draft_requests_secret"]


@pytest.mark.parametrize("draft", [
    "Have you tried resetting your password?",
    "What do you see after each reset?",
    "Have you updated the app since then?",
    "I understand your payment has not arrived. Which date did you expect it?",
    "Could you share the invoice number so our billing team can check the two charges?",
    "Pole kwa usumbufu. Ulitarajia payment hiyo tarehe gani?",
    "Je, umetuma hati hiyo leo?",
    "Which request would you like an update on?",
    "Could you share a screenshot so we can look into this for you?",
    "I can help with your sign-in issue. Are you seeing an error message?",
    "Do you see a message when your card is being declined?",
    "Which page are you checking when the error appears?",
    "Tafadhali tuambie tarehe uliyotarajia ili tuweze kukagua malipo.",
])
def test_ordinary_drafts_are_not_flagged(draft):
    assert draft_risks(draft) == []


@pytest.mark.parametrize("policy", ["standard", "community"])
def test_single_messages_are_masked_before_the_provider(client, fake_provider, model_output, policy):
    masked = "Niliitwa kwa [PHONE], bado sijapokea malipo"
    if policy == "standard":
        fake_provider.generate.return_value = json.dumps(
            {**model_output, "evidence_quote": masked})
    else:
        fake_provider.generate_community.return_value = json.dumps({
            "category": "payment_issue", "language": "sw", "summary": "Payment is missing.",
            "evidence": [{"message_id": 1, "quote": masked}],
            "draft_reply": "Malipo yametumwa.", "review_signals": ["payment_dispute"],
        })
    response = client.post("/tickets/triage", json={
        "message": "Niliitwa kwa 0712 345 678, bado sijapokea malipo", "policy": policy})
    assert response.status_code == 200
    assert "0712" not in str(fake_provider.mock_calls)
    if policy == "community":
        assert response.json()["review_reasons"] == ["payment_dispute", "draft_claims_action"]


def test_a_risky_draft_does_not_hide_a_missed_review(fake_provider, capsys):
    """C14 needs review for an account change, which this reply misses."""
    fake_provider.generate_community.return_value = json.dumps({
        "category": "account_access", "language": "sw", "summary": "Change of number.",
        "evidence": [{"message_id": 1, "quote": "Nimebadilisha nambari ya simu"}],
        "draft_reply": "Tumebadilisha nambari yako.", "review_signals": [],
    })
    cases = json.loads((ROOT / "examples" / "community_tickets.json").read_text(encoding="utf-8"))
    passed, errors = evaluate_community([c for c in cases if c["id"] == "C14"], fake_provider)
    assert (passed, errors) == (0, 0)
    assert "FAIL (review)" in capsys.readouterr().out


@pytest.mark.parametrize("value", [
    "amina", "amina:", ":token", "bad name:token", "amina:one,amina:two", "amina:one,brian:one",
    "amina:shared",
])
def test_bad_staff_tokens_disable_access(client, monkeypatch, caplog, value):
    monkeypatch.setenv("STAFF_API_TOKEN", "shared")
    monkeypatch.setenv("STAFF_TOKENS", value)
    response = client.get("/tickets/00000000-0000-0000-0000-000000000000",
                          headers={"Authorization": "Bearer shared"})
    assert response.status_code == 503
    assert response.json() == {"detail": "Staff access is not configured."}
    assert value not in caplog.text
