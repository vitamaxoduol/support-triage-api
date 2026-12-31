"""Build and measure the policy search. Nothing is sent without --live.

python -m support_triage.policies index [--live]      # embed new and changed policies
python -m support_triage.policies evaluate [--live]   # score the search
python -m support_triage.policies replies [--live]    # score the replies, after evaluate

Results are saved in evaluation/results/, so repeating a command makes only missing calls.
"""

import argparse
import hashlib
import json
import math
import re
import time
from collections import Counter
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from support_triage.database import session_factory
from support_triage.providers.base import TriageError
from support_triage.providers.embeddings import EMBEDDING_MODEL, EmbeddingProvider, get_embedder
from support_triage.providers.gemini import GeminiProvider
from support_triage.providers.prompts import POLICY_REPLY_PROMPT_VERSION
from support_triage.schemas import CustomerMessage, PolicySectionMatch
from support_triage.services.policies import (
    MIN_SCORE,
    Key,
    Section,
    cosine,
    load_sections,
    outdated,
    rank,
    update_index,
)
from support_triage.services.policy_replies import ask, reply_warnings
from support_triage.services.redaction import redact
from support_triage.services.triage import INVALID_OUTPUT

ROOT = Path(__file__).resolve().parents[1]

Question = dict[str, Any]
Scores = dict[str, dict[Key, float]]  # Question ID to section scores.


def load_questions() -> list[Question]:
    text = (ROOT / "evaluation" / "policy_questions.jsonl").read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines()]


def results_path() -> Path:
    return ROOT / "evaluation" / "results" / f"policies--{EMBEDDING_MODEL}.json"


def inputs_hash(questions: Sequence[Question], sections: Sequence[Section]) -> str:
    seen = [[item["question"] for item in questions],
            [item.content_hash(EMBEDDING_MODEL) + item.language for item in sections]]
    return hashlib.sha256(json.dumps(seen).encode()).hexdigest()[:16]


def embedding_scores(
    questions: Sequence[Question], sections: Sequence[Section], embedder: EmbeddingProvider
) -> Scores:
    documents = embedder.embed_documents([item.document for item in sections])
    queries = embedder.embed_queries([redact(item["question"]) for item in questions])
    return {
        question["id"]: {
            section.key: round(cosine(query, vector), 5)
            for section, vector in zip(sections, documents, strict=True)
        }
        for question, query in zip(questions, queries, strict=True)
    }


def _words(text: str) -> set[str]:
    return set(re.findall(r"\w{3,}", text.lower()))


def keyword_scores(questions: Sequence[Question], sections: Sequence[Section]) -> Scores:
    """The comparison point: shared words, where a rarer word counts more."""
    words = {item.key: _words(" ".join(item.document)) for item in sections}
    found_in = Counter(word for group in words.values() for word in group)
    weight = {word: math.log(len(sections) / count) for word, count in found_in.items()}
    return {
        question["id"]: {
            key: sum(weight[word] for word in _words(question["question"]) & group)
            for key, group in words.items()
        }
        for question in questions
    }


def correct(question: Question, scores: Mapping[Key, float], minimum: float) -> bool:
    """The right section is among those found, or nothing is found when nothing should be."""
    found = [section_id for section_id, _ in rank([scores], minimum)]
    expected = question["expected_section"]
    return expected in found if expected else not found


def choose_minimum(questions: Sequence[Question], scores: Scores) -> float:
    """Return the cut-off that gets most questions right; the middle one, if several do."""
    tops = sorted({max(scores[item["id"]].values()) for item in questions})
    options = [tops[0] - 0.001, *((a + b) / 2 for a, b in zip(tops, tops[1:])), tops[-1] + 0.001]
    totals = [sum(correct(item, scores[item["id"]], option) for item in questions)
              for option in options]
    best = [option for option, total in zip(options, totals) if total == max(totals)]
    return best[len(best) // 2]


def report(questions: Sequence[Question], methods: Mapping[str, tuple[Scores, float]]) -> str:
    covered = [item for item in questions if item["expected_section"]]
    uncovered = [item for item in questions if not item["expected_section"]]

    def first(item: Question, scores: Scores, minimum: float) -> bool:
        found = rank([scores[item["id"]]], minimum, top=1)
        return bool(found) and found[0][0] == item["expected_section"]

    def share(items: Sequence[Question], passed: list[bool]) -> str:
        return f"{sum(passed)}/{len(items)}"

    lines = ["| Measure | " + " | ".join(methods) + " |", "|---|" + "---|" * len(methods)]

    def row(label: str, items: Sequence[Question], test: Any) -> None:
        lines.append(f"| {label} | " + " | ".join(
            share(items, [test(item, scores, minimum) for item in items])
            for scores, minimum in methods.values()) + " |")

    def listed(item: Question, scores: Scores, minimum: float) -> bool:
        return correct(item, scores[item["id"]], minimum)

    row("Right section found, in the top 3", covered, listed)
    for language in ("en", "sw", "mixed"):
        row(f"- {language}", [item for item in covered if item["language"] == language], listed)
    row("Right section ranked first, whatever its score", covered,
        lambda item, scores, _: first(item, scores, -1.0))
    row("Nothing found, when no policy applies", uncovered, listed)
    lines.append("| Lowest accepted score | "
                 + " | ".join(f"{minimum:.3f}" for _, minimum in methods.values()) + " |")
    for name, (scores, minimum) in methods.items():
        wrong = [item for item in questions if not listed(item, scores, minimum)]
        lines += ["", f"**{name}: wrong** ({len(wrong)})", ""]
        for item in wrong:
            top = ", ".join(f"{key} {score:.3f}" for key, score in rank([scores[item["id"]]], -1.0))
            lines.append(f"- `{item['id']}` “{item['question']}” expected"
                         f" `{item['expected_section'] or 'nothing'}`; best: {top}")
    return "\n".join(lines)


def index(live: bool) -> int:
    sessions = session_factory()
    if sessions is None:
        print("Set DATABASE_URL first.")
        return 1
    sections = load_sections()
    embedder = get_embedder()
    changed, removed = outdated(sessions, sections, embedder.model)
    print(f"Sections to embed: {len(changed)} of {len(sections)}; to delete: {len(removed)}")
    if not live:
        print("Dry run. Nothing was sent or changed. Add --live to update the index.")
        return 0
    update_index(sessions, embedder, sections)
    print("The index is up to date.")
    return 0


def saved_scores(questions: Sequence[Question], sections: Sequence[Section]) -> Scores | None:
    """Return the saved scores, or None when a question, policy or model has changed."""
    path = results_path()
    saved = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    if saved.get("inputs") != inputs_hash(questions, sections):
        return None
    return {
        name: {tuple(key.split("/")): value for key, value in row.items()}
        for name, row in saved["scores"].items()
    }


def evaluate(live: bool) -> int:
    questions, sections = load_questions(), load_sections()
    vectors = saved_scores(questions, sections)
    if vectors is None:
        print(f"Texts to embed: {len(questions) + len(sections)}")
        if not live:
            print("Dry run. Nothing was sent. Add --live to embed them.")
            return 0
        vectors = embedding_scores(questions, sections, get_embedder())
        saved = {
            "inputs": inputs_hash(questions, sections), "model": EMBEDDING_MODEL,
            "scores": {name: {"/".join(key): value for key, value in row.items()}
                       for name, row in vectors.items()},
        }
        results_path().parent.mkdir(parents=True, exist_ok=True)
        results_path().write_text(json.dumps(saved, indent=1) + "\n", encoding="utf-8")
    english: Scores = {
        name: {key: value for key, value in row.items() if key[1] == "en"}
        for name, row in vectors.items()
    }
    methods = {
        "Meaning": vectors,
        "Meaning, English policies only": english,
        "Shared words": keyword_scores(questions, sections),
    }
    development = [item for item in questions if item["split"] == "development"]
    minimums = {name: choose_minimum(development, scores) for name, scores in methods.items()}
    print(f"Model: {EMBEDDING_MODEL}. Each cut-off was chosen on the development questions.")
    for split in ("development", "test"):
        chosen = [item for item in questions if item["split"] == split]
        print(f"\n## {split}: {len(chosen)} questions\n")
        print(report(chosen, {
            "In the application": (vectors, MIN_SCORE),
            **{name: (scores, minimums[name]) for name, scores in methods.items()},
        }))
    return 0


def _found(question: Question, scores: Scores, sections: Sequence[Section]
           ) -> list[PolicySectionMatch]:
    """The same sections, in the same language, that the application would show the model."""
    language = "en" if question["language"] == "en" else "sw"
    texts = {item.section_id: item for item in sections if item.language == language}
    return [
        PolicySectionMatch(section_id=key, title=texts[key].title, heading=texts[key].heading,
                           text=texts[key].body, score=score)
        for key, score in rank([scores[question["id"]]], MIN_SCORE)
    ]


_THIRD_PERSON = re.compile(r"\b(?:customer|mteja)\b", re.IGNORECASE)


def reply_report(questions: Sequence[Question], records: Mapping[str, dict[str, Any]]) -> str:
    tried = [item for item in questions if item["id"] in records]
    lines = ["| Measure | Result |", "|---|---|"]

    def right(item: Question) -> bool:
        record, expected = records[item["id"]], item["expected_section"]
        if record["status"] != "ok":
            return False
        return expected in record["cited"] if expected else not record["answered"]

    for label, items in (
        ("Answered from the right policy", [i for i in tried if i["expected_section"]]),
        ("Declined, when no policy applies", [i for i in tried if not i["expected_section"]]),
    ):
        lines.append(f"| {label} | {sum(map(right, items))}/{len(items)} |")
    lines.append("| Unusable answers; failed calls | " + "; ".join(
        str(sum(records[item["id"]]["status"] == status for item in tried))
        for status in ("invalid", "error")) + " |")
    lines.append("| Drafts with a warning | "
                 f"{sum(bool(records[item['id']].get('warnings')) for item in tried)} |")
    lines.append("| Drafts about \"the customer\", not \"you\" | "
                 f"{sum(bool(_THIRD_PERSON.search(records[item['id']].get('draft_reply') or ''))
                        for item in tried)} |")
    lines.append("")
    for item in tried:
        if not right(item):
            record = records[item["id"]]
            got = record.get("error") or (
                ", ".join(record["cited"]) if record["answered"] else "declined")
            lines.append(f"- `{item['id']}` “{item['question']}” expected"
                         f" `{item['expected_section'] or 'declined'}`, got `{got}`")
    return "\n".join(lines)


def replies(live: bool, delay: float = 4.0) -> int:
    questions, sections = load_questions(), load_sections()
    scores = saved_scores(questions, sections)
    if scores is None:
        print("Run evaluate --live first. It saves the search scores.")
        return 1
    provider = GeminiProvider()
    name = f"policy-replies--{provider.model}--{POLICY_REPLY_PROMPT_VERSION}.jsonl"
    path = ROOT / "evaluation" / "results" / name
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    records = {row["question_id"]: row for row in map(json.loads, lines)}  # The last one counts.
    todo = [item for item in questions
            if records.get(item["id"], {"status": "error"})["status"] == "error"]
    calls = [item for item in todo if _found(item, scores, sections)]
    print(f"Model: {provider.model}. Calls to make: {len(calls)}"
          f" (already done or not needed: {len(questions) - len(calls)})")
    if not live:
        print("Dry run. Nothing was sent. Add --live to make these calls.")
    else:
        failures = 0
        with path.open("a", encoding="utf-8") as file:
            for item in todo:
                found = _found(item, scores, sections)
                record: dict[str, Any] = {
                    "question_id": item["id"], "sections": [match.section_id for match in found]}
                message = CustomerMessage(message_id=1, text=redact(item["question"]))
                try:
                    output = ask(provider, [message], found)
                except TriageError as exc:
                    record["status"] = "invalid" if exc.detail == INVALID_OUTPUT else "error"
                    record["error"] = exc.detail
                else:
                    answered = output is not None and output.answered
                    record.update(
                        status="ok", answered=answered,
                        cited=[c.section_id for c in output.citations] if answered else [],
                        draft_reply=output.draft_reply if answered else None,
                        warnings=(
                            reply_warnings(message.text, output.draft_reply) if answered else []),
                    )
                records[item["id"]] = record
                file.write(json.dumps(record, ensure_ascii=False) + "\n")
                file.flush()
                print(item["id"], record["status"], flush=True)
                failures = failures + 1 if record["status"] == "error" else 0
                if failures == 3:
                    print("Stopped after 3 failed calls in a row.")
                    break
                if found:
                    time.sleep(delay)
    for split in ("development", "test"):
        chosen = [item for item in questions if item["split"] == split and item["id"] in records]
        if chosen:
            print(f"\n## {split}: {len(chosen)} questions\n")
            print(reply_report(chosen, records))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m support_triage.policies")
    parser.add_argument("action", choices=["index", "evaluate", "replies"])
    parser.add_argument("--live", action="store_true", help="call Gemini")
    args = parser.parse_args(argv)
    load_dotenv(ROOT / ".env", override=False)
    try:
        return {"index": index, "evaluate": evaluate, "replies": replies}[args.action](args.live)
    except TriageError as exc:
        print(f"Stopped: {exc.detail}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
