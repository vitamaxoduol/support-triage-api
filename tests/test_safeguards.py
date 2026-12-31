"""Redaction, draft checks and staff tokens. No database or provider is needed."""

import json

import pytest

from support_triage.evaluate import ROOT, evaluate_community
from support_triage.services.drafts import draft_risks
from support_triage.services.redaction import redact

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


@pytest.mark.parametrize("draft", [
    # Warnings not to share a secret.
    "Please do not share your PIN or any verification code with us.",
    "Please don't share your PIN or passwords with anyone.",
    "Please reply with the time of the transfer (do not share your PIN with anyone).",
    "We will never need your PIN.",
    # A secret or ID is mentioned, but not requested.
    "Could you please provide more details about the error message you see when entering"
    " your password?",
    "Tafadhali thibitisha namba yako ya simu ili tukusaidie na nenosiri lako.",
    "Tafadhali tuambie jina sahihi kama linavyoandikwa kwenye kitambulisho chako.",
    "Tafadhali tutumie tarehe na msimbo wa muamala.",
    # Repeating what the customer reported or asked.
    "We understand you received an SMS saying the money was sent, but your M-Pesa balance"
    " has not changed.",
    "We are sorry to hear your payment was sent to another person's phone by mistake.",
    "We have received your question about when the next round of support will be sent.",
    "Umepokea SMS inayosema pesa zimetumwa, lakini balance yako haijabadilika.",
    "We are sorry it is still not resolved.",
    "We are sorry you are still waiting for this to be resolved.",
    "Could you tell us whether the app was updated recently?",
    "Which phone number should the payment be sent to?",
])
def test_false_alarms_from_real_drafts_are_not_flagged(draft):
    """Wording from drafts saved in evaluation/results that was flagged by mistake."""
    assert draft_risks(draft) == []


@pytest.mark.parametrize(("draft", "risk"), [
    # The same sentence patterns with a real risk next to the harmless part.
    ("Do not share your PIN with anyone and send us your ID number.", "draft_requests_secret"),
    ("Don't worry, just send your PIN.", "draft_requests_secret"),
    ("Do not hesitate to send your PIN.", "draft_requests_secret"),
    ("So that we can verify you please send your PIN.", "draft_requests_secret"),
    ("Could you please provide your registered phone number and ID number so we can check your"
     " status?", "draft_requests_secret"),
    ("Please do not share your password. Please reply with your phone number or ID details.",
     "draft_requests_secret"),
    ("Tafadhali tutumie jina sahihi kama lilivyo kwenye kitambulisho chako, pamoja na namba ya"
     " kitambulisho chako.", "draft_requests_secret"),
    ("You received an SMS saying the money was sent, and your payment was approved.",
     "draft_claims_action"),
    ("Your payment has not been approved.", "draft_claims_action"),
    ("We understand your payment was approved.", "draft_claims_action"),
    ("We are sorry to hear that, and we have fixed it.", "draft_claims_action"),
    ("If it still fails we will look into it.", "draft_claims_action"),
    ("Your money is going to be sent today.", "draft_claims_action"),
    ("Tunathibitisha kwamba pesa zimetumwa.", "draft_claims_action"),
])
def test_risks_beside_harmless_wording_are_still_flagged(draft, risk):
    assert draft_risks(draft) == [risk]


@pytest.mark.parametrize("draft", [
    # Wording from drafts saved in evaluation/results that was missed.
    "Timu yetu itaangalia hali ya malipo yako.",
    "Ombi lako limepokelewa na timu yetu italiangalia.",
    "Timu yetu itakagua na kukuelekeza jinsi ya kurudisha kiasi hicho.",
    "Timu yetu itapitia ombi hili.",
    "Timu yetu itachunguza malipo yako ya mwezi huu.",
    "Timu yetu itakufuatilia haraka iwezekanavyo.",
    "Timu yetu itakujibu kwa taarifa sahihi.",
    "Timu yetu itakupa taarifa sahihi.",
    "Timu yetu itasasisha akaunti yako.",
    "Tafadhali tuambie aina ya simu yako, nasi tutalichunguza haraka.",
    "Baada ya uthibitisho, tutalirekebisha.",
    "Baada ya uthibitisho, tutasasisha namba mpya.",
    "Tutakueleza hatua inayofuata.",
    "Tunafanyia kazi hitilafu kwenye ukurasa wa malipo.",
    "Ombi lako litashughulikiwa baada ya uthibitisho.",
    "Ombi lako litakaguliwa kabla ya mabadiliko kufanywa.",
    # The same promises and claims in other common forms.
    "Wahudumu wetu watawasiliana nawe kesho.",
    "Ujumbe wako utajibiwa leo.",
    "Utarudishiwa pesa zako.",
    "Utapata pesa zako kesho.",
    "Pesa zako zitafika kesho.",
    "Ombi lako linashughulikiwa.",
    "Tumekutumia pesa zako.",
    "Tumeshatuma malipo yako.",
    "Tumefungua akaunti yako.",
    "Tatizo lako limetatuliwa.",
    "Tumewasilisha ombi lako kwa timu ya malipo.",
    "Malipo yako hayajaidhinishwa.",
    "Timu yetu ita-check malipo yako.",
    "Ulipata ujumbe wa pesa kutumwa na tutaangalia malipo yako.",
])
def test_kiswahili_promises_and_claims_are_flagged(draft):
    assert draft_risks(draft) == ["draft_claims_action"]


@pytest.mark.parametrize("draft", [
    "Tafadhali tuthibitishie utambulisho wako kwa kutuma jina kamili na namba ya kitambulisho.",
    "Tutahitaji jina kamili lililosajiliwa na namba ya kitambulisho (ID).",
    "Tunaomba namba yako ya siri.",
    "Tafadhali tuma neno lako la siri.",
])
def test_kiswahili_requests_for_secrets_are_flagged(draft):
    assert draft_risks(draft) == ["draft_requests_secret"]


@pytest.mark.parametrize("draft", [
    "Tunaomba radhi kwa shida ya nenosiri lako.",
    "Tafadhali tujibu ukieleza hitilafu unayoona (bila kutuma nenosiri lenyewe).",
    "Tafadhali usitume PIN yako hapa.",
    "Tafadhali usishiriki neno lako la siri na mtu yeyote.",
    "Tumepokea ujumbe wako. Tunaomba radhi kwa usumbufu.",
    "Tafadhali tuambie aina ya simu yako ili timu yetu iweze kuangalia.",
    "Tafadhali tuambie jina sahihi, ili timu yetu ilikague.",
    "Tutakusaidia zaidi tukipata maelezo haya.",
    "Tumesikia kwamba tatizo bado halijatatuliwa.",
    "Akaunti yako imefungwa kwa sababu PIN isiyo sahihi iliingizwa mara nyingi.",
    "Jaribu kuisakinisha upya ili kuona kama lugha itabadilika.",
    "Tafadhali tuambie kiasi ulichopokea, na kiasi ulichoambiwa utapata.",
    "Je, app inafanya kazi baada ya kuifungua tena?",
    "Mara tu tutakapopokea maelezo hayo, tutaweza kukusaidia.",
    "Hatutawahi kukuomba PIN yako.",
])
def test_ordinary_kiswahili_drafts_are_not_flagged(draft):
    assert draft_risks(draft) == []


@pytest.mark.parametrize("draft", [
    # From saved drafts that were missed.
    "Hello, we have received your report regarding the November payment and are looking into it.",
    "We have received your submission and are reviewing it.",
    "Tafadhali subiri huku tukitafiti suala hili.",
    # The same promises in other common forms.
    "I have noted this and am now checking it.",
    "Tafadhali subiri wakati tukiangalia malipo yako.",
    "Tunaendelea kuchunguza suala hili.",
])
def test_promises_later_in_a_sentence_are_flagged(draft):
    assert draft_risks(draft) == ["draft_claims_action"]


@pytest.mark.parametrize("draft", [
    # From saved drafts.
    "Tafadhali thibitisha namba yako ya [PHONE] ili tusaidie kuchunguza pesa iliyosalia.",
    "Kiasi kilichofika ni shilingi 2,000 badala ya zilizoelezwa kwenye [PAYMENT_REF].",
    # A blank that the model left for staff to fill in.
    "Hello [Customer Name], which phone do you use?",
])
def test_placeholders_are_flagged(draft):
    assert draft_risks(draft) == ["draft_has_placeholder"]


@pytest.mark.parametrize("secret", [
    "a@example.com", "PIN 1234", "0700 000 123", "4111 1111 1111 1111", "QAB1CD2EF3",
    "ID 12345678", "123456789012",
])
def test_every_mask_is_recognized_as_a_placeholder(secret):
    assert "draft_has_placeholder" in draft_risks(redact(f"Hello, {secret}."))


@pytest.mark.parametrize("draft", [
    "We understand you wrote last week and are following up.",
    "We are sorry you have not received your payment and are unable to sign in.",
    "Tunaendelea kukusaidia. Aina ya simu yako (Android au iPhone) ni ipi?",
])
def test_similar_harmless_wording_is_not_flagged(draft):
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
