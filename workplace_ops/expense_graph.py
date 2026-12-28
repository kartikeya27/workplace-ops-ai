"""One transition per checkpoint. No database locks are held during Ollama calls."""
from functools import partial
from time import monotonic
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from . import expense_policy as policy
from . import expenses as store


class State(TypedDict, total=False):
    path: str
    lease: str
    run: dict
    remaining: int
    started: float
    tool: str
    inference: dict


MAX_ATTEMPTS = 3
TRANSIENT = {"timeout", "unreachable", "model_missing", "server_error"}


def plan(state, *, choose=None):
    """Evidence checks are mandatory. Only a complete claim reaches the LLM."""
    start = monotonic()
    run = state["run"]
    completed = {entry["tool"] for entry in run["trace"] if entry["ok"]}
    for tool in ("receipt", "ledger"):
        if tool not in completed:
            return {"started": start, "tool": tool, "inference": {}}
    # Retry only the read-only tool after an MCP transport failure.
    previous = run["trace"][-1]
    if previous.get("mcp", {}).get("error") == "unavailable":
        return {"started": start, "tool": previous["tool"], "inference": {}}
    tool, inference = (choose or policy.choose)(run)
    return {"started": start, "tool": tool, "inference": inference}


def outcome(run, entry):
    if entry["tool"] == "planner_error":
        failures = sum(item["tool"] == "planner_error" for item in run["trace"])
        if entry["inference"]["error"] in TRANSIENT and failures < MAX_ATTEMPTS:
            return "running", f"Checks saved. Restore the model and retry ({failures}/{MAX_ATTEMPTS} attempts used)."
        return "blocked", "Model check failed. Review manually or start a new claim."
    if not entry["ok"]:
        return "blocked", entry["result"]
    seen = {item["tool"] for item in run["trace"] if item["ok"]}
    if {"receipt", "ledger"} <= seen and seen.intersection(policy.LIMITS):
        return "review", "All checks passed. A person must decide."
    return "running", entry["result"]


def record_step(state, tool, run, *, duplicate_found=False, mcp=None):
    """Apply the same read-only checks to either store's locked revision."""
    if mcp and "error" in mcp:
        ok, detail = False, "MCP policy check failed. No decision available."
    elif tool == "planner_error":
        reason = state["inference"]["error"].replace("_", " ")
        ok, detail = False, "Ollama check failed (" + reason + ")."
    else:
        ok, detail = store.observe(run, tool, duplicate_found=duplicate_found)
    entry = {"tool": tool, "ok": ok, "result": detail,
             "elapsed_ms": round((monotonic() - state["started"]) * 1000, 2)}
    if state["inference"]:
        entry["inference"] = state["inference"]
    if mcp:
        entry["mcp"] = mcp
    run["trace"].append(entry)
    if mcp and mcp.get("error") == "unavailable":
        return "running", detail
    return outcome(run, entry)


def sqlite_step(state, tool):
    previous = state["run"]
    with store.transaction(state["path"], write=True) as db:
        run = store.get(db, previous["id"])
        if run["version"] != previous["version"] or run["status"] != "running":
            raise ValueError("Review changed during planning. Reload the current result.")
        status, detail = record_step(state, tool, run,
                                     duplicate_found=tool == "ledger" and store.duplicate(db, run))
        return store.save(db, run, status, detail)


def checkpoint(state, *, tool, persist_step):
    current = persist_step(state, tool)
    return {"run": current, "remaining": state["remaining"] - 1}


def after_check(state):
    # The caller decides when to retry a transient failure.
    if (state["run"]["status"] == "running" and state["remaining"]
            and state["tool"] != "planner_error" and state["run"].get("job") != "retry_wait"):
        return "plan"
    return END


def compile_graph(persist_step=sqlite_step, *, choose=None):
    graph = StateGraph(State)
    graph.add_node("plan", partial(plan, choose=choose))
    graph.add_edge(START, "plan")
    choices = ("receipt", "ledger", *policy.TOOLS, "planner_error")
    graph.add_conditional_edges("plan", lambda state: state["tool"], {t: t for t in choices})
    for name in choices:
        graph.add_node(name, partial(checkpoint, tool=name, persist_step=persist_step))
        graph.add_conditional_edges(name, after_check, {"plan": "plan", END: END})
    return graph.compile()


GRAPH = compile_graph()


def advance(path, run_id, version, single_step=False):
    with store.transaction(path) as db:
        run = store.get(db, run_id)
    if run["version"] != version or run["status"] != "running":
        raise ValueError("Review changed. Reload before continuing.")
    result = GRAPH.invoke({"path": str(path), "run": run, "remaining": 1 if single_step else 3},
                          config={"recursion_limit": 10})
    return result["run"]
