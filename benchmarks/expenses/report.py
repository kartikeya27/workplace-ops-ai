"""Self-contained, offline HTML for browsing labeled examples and model disagreements."""
import json
from pathlib import Path

from .fixtures import cases
from .scoring import failures


def render(report, summary):
    decision = summary["current"]
    rows = []
    for item, row in zip(cases(), report["rows"], strict=True):
        if item.key in decision["incorrectly_ready"]:
            outcome = "Wrongly ready"
        elif item.key in decision["extra_holds"]:
            outcome = "Extra hold"
        elif item.expected == "refer":
            outcome = "Correct stop"
        else:
            outcome = "Ready"
        rows.append([item.key, item.text, item.expected, row["choice"], row["local"],
                     row["grade"]["verdict"], row["state"], outcome])
    data = {"cases": rows, "summary": summary, "gate": "FAIL" if failures(summary) else "PASS",
            "model": report["model"]["name"], "judge": report["judge"]["name"],
            "started": report["started"]}
    template = Path(__file__).with_name("report.html").read_text(encoding="utf-8")
    # Keep the entire payload inside a non-executable JSON script element.
    return template.replace("{{DATA}}", json.dumps(data).replace("<", "\\u003c"))
