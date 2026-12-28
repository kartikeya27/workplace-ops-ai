"""Paired routing benchmark. Synthetic English claims only. No LLM or network."""
import json
from pathlib import Path
import unittest

from workplace_ops.expense_policy import EXAMPLES, classify, words


CASES = json.loads(Path(__file__).with_name("expense_cases.json").read_text())
KEYWORDS = {"travel": {"train", "taxi", "flight", "hotel", "bus", "ticket"},
            "software": {"software", "subscription", "cloud", "license"},
            "supplies": {"supplies", "printer", "paper", "pens", "keyboard"}}


def baseline(text):
    matches = [k for k, terms in KEYWORDS.items() if terms.intersection(words(text))]
    return matches[0] if len(matches) == 1 else "refer"


def score(route):
    misses = []
    for text, expected in CASES:
        actual = route(text)
        if actual != expected:
            misses.append({"purpose": text, "expected": expected, "actual": actual})
    return {"total": len(CASES), "correct": len(CASES) - len(misses),
            "incorrect_policy": sum(m["actual"] != "refer" for m in misses),
            "misses": misses}


class Benchmark(unittest.TestCase):
    def test_examples_are_separate(self):
        examples = {s.lower() for docs in EXAMPLES.values() for s in docs}
        cases = [q.lower() for q, _ in CASES]
        self.assertEqual(len(set(cases)), len(cases))
        self.assertTrue(examples.isdisjoint(cases))

    def test_routing_regressions(self):
        result = score(classify)
        self.assertEqual(result["incorrect_policy"], 0)
        self.assertGreaterEqual(result["correct"], 21)
        self.assertGreaterEqual(result["correct"], score(baseline)["correct"])


if __name__ == "__main__":
    print(json.dumps({"keyword": score(baseline), "local": score(classify)}, indent=2))
