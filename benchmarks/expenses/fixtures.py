"""Frozen synthetic fixtures shared by the live runner and offline regression tests."""
from collections import Counter
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path

from workplace_ops.expense_policy import EXAMPLES, SYSTEM, TOOLS

from .judge import RUBRIC


ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
SNAPSHOT = ROOT / "docs" / "evidence" / "expense-208.json"
BASE = (ROOT / "tests/expense_cases.json", ROOT / "tests/expense_challenge_cases.json")


@dataclass(frozen=True)
class Case:
    key: str
    text: str
    expected: str


def cases():
    result = []
    for source in BASE:
        for text, label in json.loads(source.read_text(encoding="utf-8")):
            result.append(Case(f"pilot-{len(result)+1:03}", text, label))
    extra = json.loads((HERE / "extended.json").read_text(encoding="utf-8"))
    # Avoid grouping by category or encoding the answer in a case ID.
    original_count = len(result)
    for group in zip(*extra.values(), strict=True):
        for label, text in zip(extra, group, strict=True):
            result.append(Case(f"new-{len(result) - original_count + 1:03}", text, label))
    seen = {example.casefold() for values in EXAMPLES.values() for example in values}
    for case in result:
        normalized = " ".join(case.text.casefold().split())
        if (normalized in seen or normalized in SYSTEM.casefold() or normalized in RUBRIC.casefold()
                or not 3 <= len(normalized) <= 240):
            raise ValueError(f"Check overlap or invalid text at {case.key}")
        seen.add(normalized)
    for portion, count in ((result[:48], 12), (result[48:], 40)):
        if Counter(c.expected for c in portion) != {label: count for label in TOOLS}:
            raise ValueError("The pilot and extension must both be balanced.")
    return result


def digest(items):
    payload = json.dumps([(c.key, c.text, c.expected) for c in items], ensure_ascii=False)
    return sha256(payload.encode()).hexdigest()
