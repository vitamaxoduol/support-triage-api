"""Reports that someone else may have the account. Python adds a review for these."""

import json

import pytest

from support_triage import benchmark
from support_triage.schemas import CommunityModelTriage, CustomerMessage
from support_triage.services.account_security import reports_account_misuse
from support_triage.services.triage import review_reasons

PLAIN = "The customer cannot sign in."


def reasons(texts, summary=PLAIN, **change):
    result = CommunityModelTriage.model_validate({
        "category": "account_access", "language": "en", "summary": summary,
        "evidence": [{"message_id": 1, "quote": "x"}], "draft_reply": "Which page do you see?",
        "review_signals": [], **change})
    return review_reasons(result, [
        CustomerMessage(message_id=number, text=text) for number, text in enumerate(texts, 1)])


@pytest.mark.parametrize("case", benchmark.load_cases("security"), ids=lambda case: case["id"])
def test_labelled_reports(case):
    assert reports_account_misuse(case["messages"]) is case["expected_review"]


@pytest.mark.parametrize("text", [
    "Someone logged into my account.",
    "Somebody knows my password.",
    "My PIN was stolen.",
    "I accidentally shared my verification code.",
    "Mtu anajua PIN yangu.",
    "Nimempa wakala nenosiri langu.",
    "The customer suspects unauthorized access.",
    "Customer reports sharing their PIN with a caller.",
])
def test_reports_in_other_words(text):
    assert reports_account_misuse([text])


@pytest.mark.parametrize("text", [
    "I do not know my PIN.",
    "I was told to change my PIN.",
    "I am told every evening that my account is locked, with the same PIN.",
    "You gave me a new password that does not work.",
    "My payment went to someone else's phone by mistake.",
    "Someone helped me sign in to my account, but the page is blank.",
    "Can someone else collect my money?",
    "I changed my PIN but the app did not open.",
    "Mtu alinipigia akitaka msimbo.",
    "Nilitumia PIN yangu lakini siwezi kuingia.",
])
def test_ordinary_messages_are_not_flagged(text):
    assert not reports_account_misuse([text])


def test_the_reason_is_added_without_a_signal_from_the_model():
    assert reasons(["I cannot sign in."]) == []
    assert reasons(["Mtu mwingine anatumia akaunti yangu."]) == ["account_security"]


def test_the_english_summary_covers_words_the_check_does_not_know():
    message = "Quelqu'un utilise mon compte."
    assert not reports_account_misuse([message])
    assert reasons([message], "The customer says someone else is using their account.") == [
        "account_security"]


def test_a_vague_follow_up_does_not_hide_the_report():
    assert reasons(["My account was hacked.", "Any update?"]) == ["account_security"]


def test_saved_benchmark_answers_gain_only_the_account_takeover_scenario():
    found, checked = set(), 0
    for split in ("development", "heldout", "hard"):
        cases = {case["id"]: case for case in benchmark.load_cases(split)}
        for path in (benchmark.ROOT / "evaluation" / "results").glob(f"{split}--*--community-v1.jsonl"):
            for line in path.read_text(encoding="utf-8").splitlines():
                row = json.loads(line)
                if row["status"] == "ok":
                    checked += 1
                    texts = [row["output"]["summary"], *cases[row["case_id"]]["messages"]]
                    if reports_account_misuse(texts):
                        found.add(cases[row["case_id"]]["scenario"])
    assert checked > 250 and found == {"acc-08"}
