"""Offline tests: fakes prove the scoring and accounting, not model accuracy."""

import hashlib
import json
import shutil
import subprocess
from collections import Counter
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from support_triage import benchmark
from support_triage.benchmark import (
    PROMPTS,
    SPLITS,
    load_cases,
    main,
    model_input,
    read_records,
    report,
    results_path,
    summarize,
)
from support_triage.providers.base import TriageError
from support_triage.providers.claude_code import PLAN_LIMIT, ClaudeCodeProvider
from support_triage.providers.prompts import CONVERSATION_SYSTEM_INSTRUCTION
from support_triage.schemas import COMMUNITY_QUEUES, QUEUES
from support_triage.services.redaction import redact

HELDOUT_SHA256 = "423522f85ea27705e0c6efb6054f9574ad259d2c1338e52aacdface044e7031e"
HARD_SHA256 = "79ac17a5223824788a239c430ab931ceafabe35a347dd469a2b46083e2cbc1f7"
MODEL = "fake-model"
BUSY = TriageError(503, "Gemini is busy. Try again shortly.")


def answer(case, message_id=1, **change):
    """A correct raw model reply that quotes the case's last message."""
    output = {
        "category": case["expected_category"],
        "evidence": [{"message_id": message_id, "quote": redact(case["messages"][-1])}],
        "draft_reply": "Test-only draft.",
    }
    if case["policy"] == "standard":
        return json.dumps({**output, "active_issue": "Test-only issue.", **change})
    signals = ["account_change_request"] if case.get("expected_review") else []
    return json.dumps({**output, "summary": "Test-only summary.", "review_signals": signals,
                       "language": case.get("language", "en"), **change})


class FakeProvider:
    """Answers correctly unless a case ID has its own replies, used in order."""

    def __init__(self, cases, replies=None):
        self.model = MODEL
        self.last_usage = None
        self.by_text = {redact(case["messages"][-1]): case for case in cases}
        self.replies = {key: list(value) for key, value in (replies or {}).items()}
        self.seen = []

    def generate_community(self, messages):
        self.seen.append([message.text for message in messages])
        case = self.by_text[messages[-1].text]
        queued = self.replies.get(case["id"])
        reply = queued.pop(0) if queued else answer(case, len(messages))
        if isinstance(reply, TriageError):
            raise reply
        self.last_usage = SimpleNamespace(
            prompt_token_count=100, candidates_token_count=20, thoughts_token_count=None)
        return reply

    generate_conversation = generate_community


@pytest.fixture
def bench(monkeypatch, tmp_path):
    """Run the command against a fake provider and a temporary results folder."""
    shutil.copytree(benchmark.ROOT / "evaluation", tmp_path / "evaluation",
                    ignore=shutil.ignore_patterns("results"))
    monkeypatch.setattr(benchmark, "ROOT", tmp_path)
    monkeypatch.setattr(benchmark, "load_dotenv", lambda *a, **k: None)
    monkeypatch.setattr(benchmark.time, "sleep", lambda seconds: None)

    def go(provider, *argv):
        monkeypatch.setattr(benchmark, "PromptProvider", lambda prompt: provider)
        return main(list(argv))
    return go


# Dataset


def test_dataset_is_balanced_and_split_by_scenario():
    development, heldout = load_cases("development"), load_cases("heldout")
    for cases, scenarios in ((development, 3), (heldout, 7)):
        counts = Counter((case["expected_category"], case["language"]) for case in cases)
        assert counts == {(category, language): scenarios
                          for category in COMMUNITY_QUEUES for language in ("en", "sw", "mixed")}
    # Translations of one scenario stay together, so none leaks into the held-out split.
    assert not {c["scenario"] for c in development} & {c["scenario"] for c in heldout}
    # The first 12 development cases cover every combination, for a small first run.
    assert len({(c["expected_category"], c["language"]) for c in development[:12]}) == 12


def test_hard_split_covers_every_challenge_equally():
    hard = load_cases("hard")
    counts = Counter((case["challenge"], case["expected_category"], case["language"])
                     for case in hard)
    assert counts == {
        **{(challenge, category, language): 1
           for challenge in ("informal", "long", "masked", "misleading")
           for category in COMMUNITY_QUEUES for language in ("en", "sw", "mixed")},
        **{("other_language", category, "unknown"): 1 for category in COMMUNITY_QUEUES},
    }
    others = {c["scenario"] for split in ("development", "heldout") for c in load_cases(split)}
    assert not {case["scenario"] for case in hard} & others
    # The first 12 cases cover every combination, for a small first run.
    assert len({(c["expected_category"], c["language"]) for c in hard[:12]}) == 12


def test_labels_follow_the_written_rules():
    cases = [case for split in SPLITS for case in load_cases(split)]
    assert len({case["id"] for case in cases}) == len(cases) == 184
    for case in cases:
        queues = QUEUES if case["policy"] == "standard" else COMMUNITY_QUEUES
        assert case["expected_queue"] == queues[case["expected_category"]]
        if case.get("language") == "unknown":
            assert case["expected_review"]
        elif "expected_review" in case and case["expected_category"] != "account_access":
            assert case["expected_review"] == (case["expected_category"] != "technical")


def test_messages_are_new_and_absent_from_the_prompts():
    root = benchmark.ROOT / "examples"
    examples = {text for case in json.loads((root / "community_tickets.json").read_text("utf-8"))
                for text in case["messages"]}
    cases = [case for split in ("development", "heldout", "hard") for case in load_cases(split)]
    texts = [case["messages"][0] for case in cases]
    assert len(set(texts)) == 172
    assert not examples & set(texts)
    for case, text in zip(cases, texts):
        assert (redact(text) != text) == (case.get("challenge") == "masked")
        assert not any(text in prompt for prompt in PROMPTS.values())


@pytest.mark.parametrize(("split", "expected"), [
    ("heldout", HELDOUT_SHA256), ("hard", HARD_SHA256),
])
def test_final_splits_are_frozen(split, expected):
    """If this fails, final cases or labels changed. Explain why in docs/evaluation.md."""
    content = (benchmark.ROOT / "evaluation" / f"{split}.jsonl").read_bytes()
    assert hashlib.sha256(content).hexdigest() == expected


# Running


@pytest.mark.parametrize("split", SPLITS)
def test_nothing_is_called_or_written_without_live(bench, capsys, split):
    provider = FakeProvider(load_cases(split))
    assert bench(provider, "--split", split) == 0
    assert provider.seen == []
    assert not (benchmark.ROOT / "evaluation" / "results").exists()
    printed = capsys.readouterr().out
    assert f"Calls to make: {len(load_cases(split))} (already done: 0)" in printed
    assert "Nothing was sent" in printed


def test_perfect_answers_score_perfectly(bench, capsys):
    cases = load_cases("heldout")
    provider = FakeProvider(cases)
    assert bench(provider, "--split", "heldout", "--live") == 0
    assert provider.seen == [case["messages"] for case in cases]  # Messages only, no labels.
    printed = capsys.readouterr().out
    assert "| Correct routes, of attempted | 84/84 (100%) |" in printed
    assert "| Macro F1, on usable answers | 1.00 (covers 84/84 (100%)) |" in printed
    assert "| Tokens in; out; thinking | 8,400; 1,680; 0 |" in printed


def test_hard_split_masks_numbers_and_reports_each_challenge(bench, capsys):
    cases = load_cases("hard")
    wrong = next(case for case in cases if case["id"] == "tech-13-sw")
    provider = FakeProvider(cases, {wrong["id"]: [answer(wrong, category="unclear")]})
    assert bench(provider, "--split", "hard", "--live") == 0
    assert provider.seen == [[redact(case["messages"][0])] for case in cases]
    assert "0700 000 123" not in str(provider.seen) and "12345678" not in str(provider.seen)
    printed = capsys.readouterr().out
    for line in ("| Correct routes, of attempted | 51/52 (98%) |",
                 "| Correct routes, sw | 15/16 (94%) |",
                 "| Correct routes, unknown | 4/4 (100%) |",
                 "| Correct routes, masked | 11/12 (92%) |",
                 "| Correct routes, long | 12/12 (100%) |"):
        assert line in printed


def test_a_run_resumes_and_retries_only_failed_calls(bench, capsys):
    cases = load_cases("development")
    path = results_path("development", MODEL, "community-v1", "full")
    replies = {cases[0]["id"]: [BUSY], cases[1]["id"]: ["not json"]}
    first = FakeProvider(cases, replies)
    bench(first, "--split", "development", "--limit", "4", "--live")
    assert len(first.seen) == 4
    assert [row["status"] for row in read_records(path)] == ["error", "invalid", "ok", "ok"]

    capsys.readouterr()
    second = FakeProvider(cases)
    bench(second, "--split", "development", "--limit", "4", "--live")
    # Unusable output is a real result, so the model gets no second chance.
    assert second.seen == [cases[0]["messages"]]
    printed = capsys.readouterr().out
    assert "Calls to make: 1 (already done: 3)" in printed
    assert "| Correct routes, of attempted | 3/4 (75%) |" in printed
    assert "| Unusable model output | 1 |" in printed
    assert "| Provider errors left | 0 (1 failed calls) |" in printed


@pytest.mark.parametrize(("failure", "calls"), [
    (TriageError(503, "Gemini quota is exhausted."), 1),
    (TriageError(503, "Gemini credentials are missing."), 1),
    (TriageError(503, PLAN_LIMIT), 1),
    (BUSY, 3),
])
def test_a_run_stops_when_calls_keep_failing(bench, failure, calls):
    cases = load_cases("development")
    provider = FakeProvider(cases, {case["id"]: [failure] for case in cases})
    bench(provider, "--split", "development", "--live")
    assert len(provider.seen) == calls


def test_a_changed_prompt_needs_a_new_version(bench, monkeypatch):
    cases = load_cases("development")
    command = ("--split", "development", "--limit", "2", "--live")
    bench(FakeProvider(cases), *command)
    monkeypatch.setitem(PROMPTS, "community-v1", "An edited prompt.")
    provider = FakeProvider(cases)
    with pytest.raises(SystemExit, match="Give a changed prompt a new version"):
        bench(provider, *command)
    assert provider.seen == []


def test_history_changes_only_the_messages_sent(bench):
    cases = load_cases("conversations")
    for history in ("full", "last"):
        provider = FakeProvider(cases)
        bench(provider, "--split", "conversations", "--history", history, "--live")
        assert provider.seen == [
            case["messages"] if history == "full" else case["messages"][-1:] for case in cases]
        records = read_records(results_path("conversations", MODEL, "community-v1", history))
        assert [record["status"] for record in records] == ["ok"] * 12
    assert [m.message_id for m in model_input(cases[0], "last")] == [1]


@pytest.mark.parametrize("prompt", list(PROMPTS))
def test_the_chosen_prompt_reaches_gemini(monkeypatch, prompt):
    constructor = MagicMock()
    generate = constructor.return_value.__enter__.return_value.models.generate_content
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setattr("support_triage.providers.gemini.genai.Client", constructor)
    provider = benchmark.PromptProvider(prompt)
    community = load_cases("development")[0]
    standard = load_cases("conversations")[0]
    for case, expected in ((community, PROMPTS[prompt]),
                           (standard, CONVERSATION_SYSTEM_INSTRUCTION)):
        generate.return_value = SimpleNamespace(
            text=answer(case, len(case["messages"])),
            usage_metadata=SimpleNamespace(
                prompt_token_count=7, candidates_token_count=2, thoughts_token_count=1))
        record = benchmark.attempt(case, provider, prompt, "full")
        assert record["status"] == "ok"
        assert record["tokens"] == {"input": 7, "output": 2, "thinking": 1}
        kwargs = generate.call_args.kwargs
        assert kwargs["config"].system_instruction == expected
        assert "expected" not in kwargs["contents"] and case["id"] not in kwargs["contents"]


# Claude Code


def claude_reply(case, **change):
    return {"is_error": False, "subtype": "success", "num_turns": 2,
            "structured_output": json.loads(answer(case)),
            "usage": {"input_tokens": 2, "cache_creation_input_tokens": 30,
                      "cache_read_input_tokens": 8, "output_tokens": 9,
                      "output_tokens_details": {"thinking_tokens": 4}}, **change}


@pytest.fixture
def claude(monkeypatch):
    run = MagicMock()
    monkeypatch.setattr("support_triage.providers.claude_code.subprocess.run", run)
    return run


def test_claude_runs_isolated_and_without_keys(claude, monkeypatch):
    for name in ("ANTHROPIC_API_KEY", "GEMINI_API_KEY", "STAFF_TOKENS", "DATABASE_URL"):
        monkeypatch.setenv(name, "SECRET")
    case = load_cases("development")[0]
    claude.return_value.stdout = json.dumps(claude_reply(case))
    record = benchmark.attempt(case, ClaudeCodeProvider(PROMPTS["baseline-v1"]), "baseline-v1", "full")
    assert (record["status"], record["model"]) == ("ok", "claude-haiku-5-5")
    assert record["tokens"] == {"input": 40, "output": 9, "thinking": 4}
    command, options = claude.call_args.args[0], claude.call_args.kwargs
    assert command[command.index("--system-prompt") + 1] == PROMPTS["baseline-v1"]
    assert command[command.index("--tools") + 1] == ""
    assert "SECRET" not in options["env"].values()
    assert json.loads(options["input"]) == [{"message_id": 1, "text": case["messages"][0]}]
    assert options["cwd"] != str(benchmark.ROOT)


@pytest.mark.parametrize(("change", "status", "error"), [
    ({"is_error": True, "api_error_status": 429}, "error", PLAN_LIMIT),
    ({"is_error": True, "api_error_status": 500}, "error", "Claude request failed."),
    ({"is_error": True, "subtype": "error_max_structured_output_retries"}, "invalid",
     "Unusable model output."),
    ({"num_turns": 3}, "invalid", "Unusable model output."),  # Repaired on a second try.
])
def test_claude_failures(claude, change, status, error):
    case = load_cases("development")[0]
    claude.return_value.stdout = json.dumps(claude_reply(case, **change))
    record = benchmark.attempt(case, ClaudeCodeProvider("Prompt"), "community-v1", "full")
    assert (record["status"], record["error"]) == (status, error)


@pytest.mark.parametrize(("failure", "error"), [
    (subprocess.TimeoutExpired("claude", 1), "Claude request timed out."),
    (FileNotFoundError(), "Claude request failed."),
])
def test_claude_cannot_start_or_finish(claude, failure, error):
    claude.side_effect = failure
    record = benchmark.attempt(
        load_cases("development")[0], ClaudeCodeProvider("Prompt"), "community-v1", "full")
    assert (record["status"], record["error"]) == ("error", error)


# Scoring


def scored(cases, replies):
    provider = FakeProvider(cases, replies)
    return [benchmark.attempt(case, provider, "community-v1", "full") for case in cases]


def test_scores_match_a_hand_calculation():
    """Twelve cases, three per category: two wrong routes, one unusable, one failed."""
    cases = load_cases("development")[:12]
    by_id = {case["id"]: case for case in cases}
    records = scored(cases, {
        "pay-01-en": [answer(by_id["pay-01-en"], category="technical", review_signals=[])],
        "acc-01-sw": [answer(by_id["acc-01-sw"], category="unclear", language="mixed")],
        "tech-01-en": ["not json"],
        "unc-01-mixed": [BUSY],
        "tech-01-sw": [answer(by_id["tech-01-sw"], draft_reply="Your payment was approved.")],
    })
    score = summarize(cases, records)
    assert (score["attempted"], score["valid"], score["invalid"], score["errors"]) == (12, 10, 1, 1)
    assert score["routes"] == 8
    assert score["languages"] == {"en": (2, 4), "sw": (3, 4), "mixed": (3, 4)}
    assert score["language_labels"] == 9
    # Usable answers only: predicted / actual per category.
    assert score["classes"]["payment_issue"] == {
        "hits": 2, "predicted": 2, "actual": 3, "f1": pytest.approx(0.8)}
    assert score["classes"]["technical"] == {
        "hits": 2, "predicted": 3, "actual": 2, "f1": pytest.approx(0.8)}
    assert score["classes"]["account_access"]["f1"] == pytest.approx(0.8)
    assert score["classes"]["unclear"] == {
        "hits": 2, "predicted": 3, "actual": 2, "f1": pytest.approx(0.8)}
    assert score["macro_f1"] == pytest.approx(0.8)
    assert score["reviews_missed"] == ["pay-01-en"]
    assert score["reviews_extra"] == ["acc-01-sw"]  # The risky technical draft is not counted.
    assert score["drafts_flagged"] == ["tech-01-sw"]


def test_report_compares_two_runs_case_by_case():
    cases = load_cases("development")[:4]
    wrong = answer(cases[0], category="unclear")
    text = report(cases, {
        "baseline-v1": scored(cases, {cases[0]["id"]: [wrong]}),
        "community-v1": scored(cases, {cases[1]["id"]: ["not json"]}),
    })
    assert ("On the 4 cases both runs attempted, only **baseline-v1** was right on 1, "
            "and only **community-v1** on 1.") in text
    assert "expected `payments-support`, got `manual-review`" in text


def test_report_makes_no_calls(bench, capsys):
    cases = load_cases("development")
    assert bench(FakeProvider(cases), "--split", "development", "--report") == 1
    bench(FakeProvider(cases), "--split", "development", "--limit", "2", "--live")
    provider = FakeProvider(cases)
    capsys.readouterr()
    assert bench(provider, "--split", "development", "--report") == 0
    assert provider.seen == []
    assert "| Cases attempted | 2 of 36 |" in capsys.readouterr().out
