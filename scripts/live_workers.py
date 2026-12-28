"""Opt into Mac-hosted Ollama for the Docker Desktop expense demo."""
import argparse
from http.client import HTTPException
import json
from pathlib import Path
import subprocess
from urllib.request import urlopen
from uuid import uuid4

from workplace_ops import expense_ollama
from .check_workers import check, check_mcp, request, wait_for_checks
from .check_trace import verify_trace

ROOT = Path(__file__).resolve().parents[1]
BASE = ["docker", "compose", "-f", "compose.expenses.yaml"]
LIVE = [*BASE, "-f", "compose.ollama.yaml"]
UP = ["up", "-d", "--wait", "--wait-timeout", "150", "--scale", "worker=2"]
MODEL = "llama3.2"
TRACING = ["-f", "compose.tracing.yaml"]


def compose(args):
    subprocess.run(args, cwd=ROOT, check=True)


def host_digest():
    try:
        if expense_ollama.destination() != "127.0.0.1":
            raise SystemExit("Run this command on your Mac with WORKPLACE_EXPENSE_TARGET unset.")
        return expense_ollama.model_digest(MODEL)
    except expense_ollama.PlannerUnavailable as exc:
        raise SystemExit(f"Local Ollama check failed ({exc}). Start Ollama and run ollama pull {MODEL}.") from None


def preflight(digest):
    # Building and checking a one-off container leaves the current services in place.
    compose([*LIVE, "build", "api", "worker"])
    compose([*LIVE, "run", "--rm", "--no-deps", "-T",
             "-e", f"WORKPLACE_EXPECTED_DIGEST={digest}", "worker",
             "python", "-m", "workplace_ops.durable.probe"])


def validate(run, tool, digest):
    if (run.get("planner") != "ollama" or run.get("model") != MODEL
            or [e["tool"] for e in run["trace"]] != ["receipt", "ledger", tool]):
        raise SystemExit("Expected the configured Ollama worker and its three checks.")
    if not all(step["ok"] for step in run["trace"][:2]):
        raise SystemExit("The receipt and ledger checks must both pass.")
    result = run["trace"][-1]["result"]
    if tool == "software" and not ("limit JPY 12,000" in result and "Claim JPY 13,000" in result):
        raise SystemExit("The software claim must be stopped by the spending limit.")
    inference = run["trace"][-1].get("inference", {})
    if inference.get("model_digest") != digest or "error" in inference:
        raise SystemExit("Worker inference is missing or the model differs from the host.")
    try:
        expense_ollama.require_generation(inference)
    except expense_ollama.PlannerUnavailable:
        raise SystemExit("Missing token counts or server timing. No live result claimed.") from None
    if run["trace"][-1]["ok"] != (run["status"] == "review"):
        raise SystemExit("The final check disagrees with the workflow status.")
    return inference


def check_mode(mode, model):
    with urlopen("http://127.0.0.1:8010/api/ai/config", timeout=5) as response:
        config = json.load(response)
    if (config.get("expense_mode") != mode or config.get("expense_backend") != "postgres"
            or config.get("expense_model") != model or config.get("mode") != "deterministic"):
        raise SystemExit(f"Expected PostgreSQL workers using {model} and offline tickets on port 8010.")
    return config


def verify(digest, *, trace=False):
    config = check_mode("ollama-local", MODEL)
    if config.get("expense_tools") != "mcp" or (trace and not config.get("expense_tracing")):
        raise SystemExit("Restart the updated workers with python -m scripts.live_workers start --trace.")
    for purpose, yen, status, tool in (("Train fare", 6800, "review", "travel"),
                                       ("Software subscription", 13000, "blocked", "software")):
        run = check(purpose, yen, status, timeout=185)
        metrics = validate(run, tool, digest)
        check_mcp(run, tool)
        if trace:
            verify_trace(run, tool)
        print(f"PASS  {purpose}  {status}  {tool}  tokens={metrics['input_tokens']}/"
              f"{metrics['output_tokens']}  server={metrics['server_ms']} ms  model={digest[:12]}")
    claim = {"request_id": str(uuid4()), "purpose": "Train fare", "vendor": "SAMPLE",
             "receipt": "", "yen": 1000}
    run = wait_for_checks(request(body=claim))
    if (run["status"] != "blocked" or [e["tool"] for e in run["trace"]] != ["receipt"]
            or "inference" in run["trace"][0]):
        raise SystemExit("Expected a receipt-only stop.")
    if trace:
        verify_trace(run, None)
    print("PASS  Missing receipt stopped before inference. No approvals or payments.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["start", "verify", "offline"])
    parser.add_argument("--trace", action="store_true", help="Include the local Jaeger trace viewer")
    args = parser.parse_args()
    action = args.action
    overlay = TRACING if args.trace else []
    if action == "offline":
        compose([*BASE, *overlay, *UP, "--build"])
        check_mode("deterministic", "naive-bayes")
        print("Offline routing restored for new claims. Existing records are preserved.")
        return
    digest = host_digest()
    if action == "start":
        try:
            preflight(digest)
        except subprocess.CalledProcessError:
            raise SystemExit("Preflight failed. The running services were not switched. "
                             "Check Docker Desktop and the Mac Ollama service.") from None
        compose([*LIVE, *overlay, *UP])
    verify(digest, trace=args.trace)


if __name__ == "__main__":
    try:
        main()
    except FileNotFoundError:
        raise SystemExit("Start Docker Desktop and check that docker is on your PATH.") from None
    except subprocess.CalledProcessError:
        raise SystemExit("Compose failed. Inspect docker compose -f compose.expenses.yaml ps.") from None
    except (OSError, HTTPException, ValueError) as exc:
        raise SystemExit(f"Local service check failed ({type(exc).__name__}). Check port 8010.") from None
