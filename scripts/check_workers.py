"""Exercise a running local background stack using fictional claims only."""
import json
import time
from urllib.request import Request, urlopen
from uuid import uuid4

ROOT = "http://127.0.0.1:8010/api/expenses"


def request(suffix="", body=None):
    payload = json.dumps(body).encode() if body is not None else None
    req = Request(ROOT + suffix, data=payload, headers={"Content-Type": "application/json"})
    with urlopen(req, timeout=5) as response:
        return json.load(response)


def check(purpose, yen, expected):
    key = str(uuid4())
    claim = dict(request_id=key, vendor="SAMPLE", purpose=purpose, yen=yen, receipt=key)
    run = request(body=claim)
    if "job" not in run:
        raise SystemExit("Start the background stack on port 8010.")
    if request(body=claim)["id"] != run["id"]:
        raise SystemExit("Replay returned another claim")
    path = "/" + run["id"]
    deadline = time.monotonic() + 35
    while run["status"] == "running" and time.monotonic() < deadline:
        time.sleep(.3)
        run = request(path)
    if run["status"] != expected:
        raise SystemExit(f"Expected {expected}, received {run['status']} ({run['job']})")
    steps = [item["tool"] for item in run["trace"]]
    events = request(path + "/events")
    if (steps[:2] != ["receipt", "ledger"] or len(steps) != 3
            or sum(row["action"] == "submitted" for row in events) != 1):
        raise SystemExit("Unexpected or repeated checks")
    print(f"PASS  {purpose}  {run['status']}  {steps}  attempts={run['attempts']}")


if __name__ == "__main__":
    check("Train fare", 6800, "review")
    check("Software subscription", 13000, "blocked")
    print("PASS  Request replay reused each claim. No approvals or payments.")
