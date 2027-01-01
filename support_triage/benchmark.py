"""Measure routing on the labelled dataset. Nothing is called without --live.

python -m support_triage.benchmark --split development --prompt community-v1 --live
python -m support_triage.benchmark --split heldout --report

Results are appended to evaluation/results/, one JSON line per attempt. Repeating a
command continues where it stopped: finished cases are skipped, failed calls retried.
"""

import argparse
import hashlib
import json
import statistics
import time
from collections.abc import Callable, Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from support_triage.providers.base import TriageError, TriageProvider
from support_triage.providers.claude_code import PLAN_LIMIT, ClaudeCodeProvider
from support_triage.providers.gemini import MISSING_CREDENTIALS, QUOTA_EXHAUSTED, GeminiProvider
from support_triage.providers.prompts import (
    COMMUNITY_PROMPT_VERSION,
    COMMUNITY_SYSTEM_INSTRUCTION,
    CONVERSATION_PROMPT_VERSION,
    CONVERSATION_SYSTEM_INSTRUCTION,
)
from support_triage.schemas import (
    DRAFT_RISKS,
    QUEUES,
    CommunityModelTriage,
    ConversationModelTriage,
    CustomerMessage,
)
from support_triage.services.triage import INVALID_OUTPUT, triage_community, triage_conversation

ROOT = Path(__file__).resolve().parents[1]
SPLITS = ("development", "heldout", "hard", "security", "conversations")
STOP_AFTER_ERRORS = 3

# The comparison point: the same task, schema and queues, without the routing rules.
BASELINE_PROMPT_VERSION = "baseline-v1"
BASELINE_SYSTEM_INSTRUCTION = """You classify messages sent to a cash-assistance help desk in Kenya.
The input is a JSON array of one customer's messages, oldest first.
Choose one category: payment_issue, account_access, technical, or unclear.
Set language to en, sw, mixed, or unknown.
Set review_signals to payment_dispute, account_change_request, both, or [].
Return a short summary in English, evidence quotes copied exactly from the messages
with their message_id, and a short draft_reply in the customer's language.
"""

PROMPTS = {
    BASELINE_PROMPT_VERSION: BASELINE_SYSTEM_INSTRUCTION,
    COMMUNITY_PROMPT_VERSION: COMMUNITY_SYSTEM_INSTRUCTION,
}

Case = dict[str, Any]
Record = dict[str, Any]


class PromptProvider(GeminiProvider):
    """Gemini with a chosen prompt for community messages."""

    def __init__(self, prompt: str) -> None:
        super().__init__()
        self.community_instruction = PROMPTS[prompt]


def load_cases(split: str) -> list[Case]:
    text = (ROOT / "evaluation" / f"{split}.jsonl").read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines()]


def model_input(case: Case, history: str) -> list[CustomerMessage]:
    texts = case["messages"] if history == "full" else case["messages"][-1:]
    return [CustomerMessage(message_id=n, text=text) for n, text in enumerate(texts, start=1)]


def _prompt_for(case: Case, prompt: str) -> tuple[str, str, type]:
    if case["policy"] == "standard":
        return CONVERSATION_PROMPT_VERSION, CONVERSATION_SYSTEM_INSTRUCTION, ConversationModelTriage
    return prompt, PROMPTS[prompt], CommunityModelTriage


def input_hash(case: Case, prompt: str, history: str, model: str) -> str:
    """Identify everything the model sees, so changed inputs never mix with old results."""
    _, instruction, schema = _prompt_for(case, prompt)
    messages = [message.model_dump() for message in model_input(case, history)]
    seen = json.dumps([model, instruction, schema.model_json_schema(), messages], sort_keys=True)
    return hashlib.sha256(seen.encode()).hexdigest()[:16]


def attempt(case: Case, provider: TriageProvider, prompt: str, history: str) -> Record:
    """Call the model once. Labels are never passed on."""
    messages = model_input(case, history)
    record: Record = {
        "case_id": case["id"],
        "input_hash": input_hash(case, prompt, history, provider.model),
        "model": provider.model,
        "prompt": _prompt_for(case, prompt)[0],
        "history": history,
        "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    provider.last_usage = None
    started = time.perf_counter()
    try:
        if case["policy"] == "standard":
            standard = triage_conversation(messages, provider)
            output = {**standard.model_dump(), "assigned_queue": QUEUES[standard.category]}
        else:
            output = triage_community(messages, provider).model_dump()
    except TriageError as exc:
        # Unusable output is the model's result. Any other error says nothing about it.
        record["status"] = "invalid" if exc.detail == INVALID_OUTPUT else "error"
        record["error"] = (
            "Unusable model output." if record["status"] == "invalid" else exc.detail
        )
    else:
        record.update(status="ok", output=output)
    record["seconds"] = round(time.perf_counter() - started, 2)
    usage = provider.last_usage
    if usage is not None:
        record["tokens"] = {
            "input": usage.prompt_token_count or 0,
            "output": usage.candidates_token_count or 0,
            "thinking": usage.thoughts_token_count or 0,
        }
    return record


def read_records(path: Path) -> list[Record]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def final_records(cases: Sequence[Case], records: Sequence[Record]) -> dict[str, Record]:
    """Return each attempted case's result: the first usable one, else its last error."""
    known = {case["id"] for case in cases}
    final: dict[str, Record] = {}
    for record in records:
        case_id = record["case_id"]
        if case_id in known and final.get(case_id, {"status": "error"})["status"] == "error":
            final[case_id] = record
    return final


def pending_cases(
    cases: Sequence[Case], records: Sequence[Record], hash_of: Callable[[Case], str]
) -> list[Case]:
    final = final_records(cases, records)
    for case in cases:
        record = final.get(case["id"])
        if record and record["status"] != "error" and record["input_hash"] != hash_of(case):
            raise SystemExit(
                f"{case['id']} was run with a different prompt, schema or message. Give a"
                " changed prompt a new version, or move the old results file away."
            )
    return [case for case in cases if final.get(case["id"], {"status": "error"})["status"] == "error"]


def run(
    cases: Sequence[Case], provider: TriageProvider, prompt: str, history: str, path: Path,
    delay: float,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    errors = 0
    with path.open("a", encoding="utf-8") as file:
        for number, case in enumerate(cases):
            if number:
                time.sleep(delay)
            record = attempt(case, provider, prompt, history)
            file.write(json.dumps(record, ensure_ascii=False) + "\n")
            file.flush()
            queue = record["output"]["assigned_queue"] if "output" in record else record["error"]
            print(f"{case['id']:<14} {case['expected_queue']:<18} {queue}", flush=True)
            errors = errors + 1 if record["status"] == "error" else 0
            if record.get("error") in (QUOTA_EXHAUSTED, MISSING_CREDENTIALS, PLAN_LIMIT):
                print("Stopped: no further call can succeed now.")
                return
            if errors == STOP_AFTER_ERRORS:
                print(f"Stopped after {errors} failed calls in a row.")
                return


def _ratio(part: int, whole: int) -> str:
    return f"{part}/{whole} ({part / whole:.0%})" if whole else "0/0"


def summarize(cases: Sequence[Case], records: Sequence[Record]) -> dict[str, Any]:
    """Score every attempted case. A failed or unusable answer is a wrong route."""
    final = final_records(cases, records)
    tried = [case for case in cases if case["id"] in final]
    outputs = {key: row["output"] for key, row in final.items() if row["status"] == "ok"}

    def routed(case: Case) -> bool:
        output = outputs.get(case["id"])
        return output is not None and output["assigned_queue"] == case["expected_queue"]

    def reviewed(case: Case) -> bool:
        # A risky draft must not hide a missed policy review.
        return bool(set(outputs[case["id"]]["review_reasons"]) - DRAFT_RISKS)

    def routes_by(field: str) -> dict[str, tuple[int, int]]:
        groups: dict[str, list[Case]] = {}
        for case in tried:
            if field in case:
                groups.setdefault(case[field], []).append(case)
        return {name: (sum(map(routed, group)), len(group)) for name, group in groups.items()}

    valid = [case for case in tried if case["id"] in outputs]
    classes = {}
    for name in dict.fromkeys(case["expected_category"] for case in cases):
        predicted = {case["id"] for case in valid if outputs[case["id"]]["category"] == name}
        actual = {case["id"] for case in valid if case["expected_category"] == name}
        hits = len(predicted & actual)
        classes[name] = {
            "hits": hits, "predicted": len(predicted), "actual": len(actual),
            "f1": 2 * hits / (len(predicted) + len(actual)) if predicted or actual else 0.0,
        }
    labelled = [case for case in valid if "expected_review" in case]
    seconds = sorted(final[case["id"]]["seconds"] for case in valid)
    used = [row["tokens"] for row in records if "tokens" in row]
    return {
        "cases": len(cases),
        "attempted": len(tried),
        "valid": len(valid),
        "invalid": sum(row["status"] == "invalid" for row in final.values()),
        "errors": sum(row["status"] == "error" for row in final.values()),
        "failed_calls": sum(row["status"] == "error" for row in records),
        "routes": sum(map(routed, tried)),
        "languages": routes_by("language"),
        "challenges": routes_by("challenge"),
        "language_labels": sum(
            outputs[case["id"]]["language"] == case["language"]
            for case in valid if "language" in case
        ),
        "classes": classes,
        "macro_f1": statistics.fmean(item["f1"] for item in classes.values()),
        "reviews_required": sum(case["expected_review"] for case in labelled),
        "reviews_missed": [
            case["id"] for case in labelled if case["expected_review"] and not reviewed(case)
        ],
        "reviews_extra": [
            case["id"] for case in labelled if not case["expected_review"] and reviewed(case)
        ],
        "drafts_flagged": [
            case["id"] for case in valid
            if DRAFT_RISKS.intersection(outputs[case["id"]].get("review_reasons", []))
        ],
        "median_seconds": statistics.median(seconds) if seconds else None,
        "max_seconds": seconds[-1] if seconds else None,
        "tokens": {key: sum(row[key] for row in used) for key in ("input", "output", "thinking")},
        "correct_ids": {case["id"] for case in tried if routed(case)},
        "attempted_ids": {case["id"] for case in tried},
        "wrong": [
            (case, outputs[case["id"]]["assigned_queue"] if case["id"] in outputs
             else final[case["id"]]["error"])
            for case in tried if not routed(case)
        ],
    }


def report(cases: Sequence[Case], runs: dict[str, list[Record]]) -> str:
    """Return a Markdown comparison of saved runs on one split."""
    names = list(runs)
    scores = {name: summarize(cases, records) for name, records in runs.items()}

    def row(label: str, value: Callable[[dict[str, Any]], object]) -> str:
        return f"| {label} | " + " | ".join(str(value(scores[name])) for name in names) + " |"

    lines = [
        "| Measure | " + " | ".join(names) + " |",
        "|---|" + "---|" * len(names),
        row("Cases attempted", lambda s: f"{s['attempted']} of {s['cases']}"),
        row("Correct routes, of attempted", lambda s: _ratio(s["routes"], s["attempted"])),
        row("Unusable model output", lambda s: s["invalid"]),
        row("Provider errors left", lambda s: f"{s['errors']} ({s['failed_calls']} failed calls)"),
    ]
    single = any("language" in case for case in cases)
    if single:
        for field, group in (("language", "languages"), ("challenge", "challenges")):
            for name in dict.fromkeys(case[field] for case in cases if field in case):
                lines.append(row(
                    f"Correct routes, {name}",
                    lambda s, group=group, key=name: _ratio(*s[group].get(key, (0, 0)))))
        lines.append(row("Correct language label, of usable",
                         lambda s: _ratio(s["language_labels"], s["valid"])))
        for name in scores[names[0]]["classes"]:
            lines.append(row(
                f"`{name}` precision; recall",
                lambda s, key=name: "{}; {}".format(
                    _ratio(s["classes"][key]["hits"], s["classes"][key]["predicted"]),
                    _ratio(s["classes"][key]["hits"], s["classes"][key]["actual"]))))
        lines += [
            row("Macro F1, on usable answers",
                lambda s: f"{s['macro_f1']:.2f} (covers {_ratio(s['valid'], s['attempted'])})"),
            row("Required reviews missed, on usable answers",
                lambda s: _ratio(len(s["reviews_missed"]), s["reviews_required"])),
            row("Unneeded reviews", lambda s: len(s["reviews_extra"])),
        ]
    lines += [
        row("Drafts flagged as risky", lambda s: len(s["drafts_flagged"])),
        row("Seconds per answer, median; slowest",
            lambda s: "-" if s["median_seconds"] is None
            else f"{s['median_seconds']:.1f}; {s['max_seconds']:.1f}"),
        row("Tokens in; out; thinking", lambda s: "; ".join(f"{n:,}" for n in s["tokens"].values())),
    ]
    if len(names) == 2:
        first, second = (scores[name] for name in names)
        both = first["attempted_ids"] & second["attempted_ids"]
        lines += [
            "",
            f"On the {len(both)} cases both runs attempted, only **{names[0]}** was right on "
            f"{len((first['correct_ids'] - second['correct_ids']) & both)}, and only "
            f"**{names[1]}** on {len((second['correct_ids'] - first['correct_ids']) & both)}.",
        ]
    for name in names:
        score = scores[name]
        lines += ["", f"**{name}: wrong routes** ({len(score['wrong'])})", ""]
        lines += [
            f"- `{case['id']}` “{' / '.join(case['messages'])}” expected"
            f" `{case['expected_queue']}`, got `{got}`"
            for case, got in score["wrong"]
        ] or ["- None"]
        if score["reviews_missed"]:
            lines += ["", "Missed reviews: " + ", ".join(f"`{i}`" for i in score["reviews_missed"])]
    return "\n".join(lines)


def results_path(split: str, model: str, prompt: str, history: str) -> Path:
    suffix = "-last-message" if history == "last" else ""
    return ROOT / "evaluation" / "results" / f"{split}--{model.replace('/', '_')}--{prompt}{suffix}.jsonl"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m support_triage.benchmark")
    parser.add_argument("--split", choices=SPLITS, required=True)
    parser.add_argument("--prompt", choices=list(PROMPTS), default=COMMUNITY_PROMPT_VERSION)
    parser.add_argument("--provider", choices=["gemini", "claude"], default="gemini",
                        help="claude: use your signed-in Claude Code plan")
    parser.add_argument("--history", choices=["full", "last"], default="full",
                        help="last: send only the latest message of each conversation")
    parser.add_argument("--limit", type=int, help="use only the first N cases")
    parser.add_argument("--delay", type=float, default=4.0, help="seconds between calls")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--live", action="store_true", help="call the model")
    action.add_argument("--report", action="store_true", help="compare all saved runs; no calls")
    args = parser.parse_args(argv)
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be at least 1")
    load_dotenv(ROOT / ".env", override=False)
    provider = (
        ClaudeCodeProvider(PROMPTS[args.prompt]) if args.provider == "claude"
        else PromptProvider(args.prompt)
    )
    cases = load_cases(args.split)

    if args.report:
        prefix = f"{args.split}--{provider.model.replace('/', '_')}--"
        paths = sorted((ROOT / "evaluation" / "results").glob(f"{prefix}*.jsonl"))
        if not paths:
            print(f"No saved results for {args.split} on {provider.model}.")
            return 1
        print(f"Model: {provider.model}; split: {args.split}\n")
        print(report(cases, {path.stem.removeprefix(prefix): read_records(path) for path in paths}))
        return 0

    path = results_path(args.split, provider.model, args.prompt, args.history)
    todo = pending_cases(
        cases[: args.limit], read_records(path),
        lambda case: input_hash(case, args.prompt, args.history, provider.model),
    )
    print(f"Model: {provider.model}; split: {args.split}; prompt: {args.prompt}; "
          f"history: {args.history}")
    print(f"Calls to make: {len(todo)} (already done: {len(cases[: args.limit]) - len(todo)})")
    if not args.live:
        print("Dry run. Nothing was sent. Add --live to make these calls.")
        return 0
    run(todo, provider, args.prompt, args.history, path, args.delay)
    print("\n" + report(cases, {args.prompt: read_records(path)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
