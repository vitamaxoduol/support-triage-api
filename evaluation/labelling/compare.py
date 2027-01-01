"""Compare the owner's labels in sheet.csv with the benchmark labels. No model is called.

python evaluation/labelling/compare.py
"""

import csv
import json
from difflib import SequenceMatcher
from pathlib import Path

HERE = Path(__file__).resolve().parent
# The sheet may use the short names from instructions.md or the names of the queues.
QUEUES = {"payment": "payments-support", "account": "account-support",
          "technical": "technical-support", "person": "manual-review", "manual": "manual-review"}


def main() -> None:
    cases = [json.loads(line) for name in ("heldout", "hard") for line in
             (HERE.parent / f"{name}.jsonl").read_text(encoding="utf-8").splitlines()]
    with (HERE / "sheet.csv").open(encoding="utf-8-sig", newline="") as file:
        rows = list(csv.DictReader(file))
    agreed = {"queue": 0, "needs_review": 0, "language": 0}
    notes = []
    for row in rows:
        # The closest message, because the owner may have corrected the wording.
        case = max(cases, key=lambda item: SequenceMatcher(
            None, item["messages"][-1], row["message"], autojunk=False).ratio())
        if case["messages"][-1] != row["message"]:
            notes.append(f"{case['id']}: wording changed to “{row['message']}”")
        owner = {name: row[name].strip().lower() for name in agreed}
        owner["queue"] = QUEUES[owner["queue"].split()[0].removesuffix("s")]
        label = {"queue": case["expected_queue"], "language": case["language"],
                 "needs_review": "yes" if case["expected_review"] else "no"}
        for name in agreed:
            agreed[name] += owner[name] == label[name]
            if owner[name] != label[name]:
                notes.append(f"{case['id']}: {name}: owner {owner[name]}, label {label[name]}")
    for name, count in agreed.items():
        print(f"{name}: {count}/{len(rows)} agree")
    print(*notes, sep="\n")


if __name__ == "__main__":
    main()
