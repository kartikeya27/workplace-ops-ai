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


def wait_for_checks(run, timeout=35):
    path = "/" + run["id"]
    deadline = time.monotonic() + timeout
    while run["status"] == "running" and time.monotonic() < deadline:
        time.sleep(.3)
        run = request(path)
    return run


def check(purpose, yen, expected, *, timeout=35):
    key = str(uuid4())
    claim = dict(request_id=key, vendor="SAMPLE", purpose=purpose, yen=yen, receipt=key)
    run = request(body=claim)
    if "job" not in run:
        raise SystemExit("Start the background stack on port 8010.")
    if request(body=claim)["id"] != run["id"]:
        raise SystemExit("Replay returned another claim")
    path = "/" + run["id"]
    run = wait_for_checks(run, timeout)
    for step in run["trace"]:
        error = step.get("inference", {}).get("error")
        if error:
            raise SystemExit(f"{purpose} encountered a planner error ({error}). Check the worker logs.")
    if run["status"] != expected:
        raise SystemExit(f"Expected {expected}, received {run['status']} ({run['job']})")
    steps = [item["tool"] for item in run["trace"]]
    events = request(path + "/events")
    if (steps[:2] != ["receipt", "ledger"] or len(steps) != 3
            or sum(row["action"] == "submitted" for row in events) != 1):
        raise SystemExit("Unexpected or repeated checks")
    return run


def check_mcp(run, tool):
    step = run["trace"][-1]
    result = step.get("mcp", {})
    if (result.get("name") != "check_" + tool or result.get("transport") != "stdio"
            or result.get("category") != tool or result.get("within_limit") is not step["ok"]
            or result.get("limit_yen") != {"travel": 20000, "software": 12000, "supplies": 5000}[tool]
            or "error" in result):
        raise SystemExit("Missing or inconsistent MCP policy evidence. Rebuild the workers.")
    print(f"PASS  MCP  {result['name']}  {result['elapsed_ms']} ms")


def smoke():
    for purpose, yen, expected in (("Train fare", 6800, "review"), ("Software subscription", 13000, "blocked")):
        run = check(purpose, yen, expected)
        steps = [item["tool"] for item in run["trace"]]
        check_mcp(run, "travel" if expected == "review" else "software")
        print(f"PASS  {purpose}  {run['status']}  {steps}  attempts={run['attempts']}")


if __name__ == "__main__":
    smoke()
    print("PASS  Request replay reused each claim. No approvals or payments.")
