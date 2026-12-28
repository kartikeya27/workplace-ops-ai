"""Run a synthetic read-only tool selection inside a disposable worker container."""
import os

from .. import ai, expense_ollama, expense_policy


def probe():
    model = ai.model_name()
    expected = os.getenv("WORKPLACE_EXPECTED_DIGEST")
    if expected and expense_ollama.model_digest(model) != expected:
        raise expense_ollama.PlannerUnavailable("model_mismatch")
    metrics = {}
    choice = expense_policy.ask_ollama(model, "Train fare", metrics, timeout=120)
    expense_ollama.require_generation(metrics)
    if expected and metrics.get("model_digest") != expected:
        raise expense_ollama.PlannerUnavailable("model_mismatch")
    if choice != "travel" or not metrics.get("model_digest"):
        raise expense_ollama.PlannerUnavailable("unexpected_probe_result")
    print(f"PASS  Worker reached {model} through host.docker.internal. Travel tool, "
          f"{metrics['output_tokens']} generated tokens, model {metrics['model_digest'][:12]}.")


if __name__ == "__main__":
    try:
        probe()
    except expense_ollama.PlannerUnavailable as exc:
        raise SystemExit(f"Worker preflight failed ({exc}). Check Ollama and run ollama pull llama3.2.") from None
