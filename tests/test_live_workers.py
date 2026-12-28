"""Contract checks for Docker Desktop routing. All network calls here are simulated."""
import json
import subprocess
from unittest.mock import Mock, patch

import pytest

from scripts import live_workers as cli
from workplace_ops import expense_ollama as local, expense_policy as policy
from workplace_ops.durable import probe

DIGEST = "a" * 64
MODEL = "llama3.2"
TAG = {"name": MODEL + ":latest", "digest": DIGEST}


def reply(payload, status=200):
    connection = Mock()
    response = connection.getresponse.return_value
    response.status = status
    response.read.return_value = json.dumps(payload).encode()
    return connection


def generation(**changes):
    return {"model": MODEL, "done": True, "response": '{"tool":"travel"}',
            "eval_count": 7, "prompt_eval_count": 180, "total_duration": 567000000, **changes}


def test_desktop_uses_host_alias_and_verifies_model_before_inference(monkeypatch):
    monkeypatch.setenv("WORKPLACE_EXPENSE_TARGET", "desktop")
    tags = reply({"models": [TAG]})
    generate = reply(generation())
    metrics = {}
    with patch.object(local, "HTTPConnection", return_value=tags) as discovery, \
            patch.object(policy, "HTTPConnection", return_value=generate) as client:
        assert policy.ask_ollama(MODEL, "Train fare for demo@example.org", metrics) == "travel"
    discovery.assert_called_once_with("host.docker.internal", 11434, timeout=4)
    client.assert_called_once_with("host.docker.internal", 11434, timeout=30)
    tags.request.assert_called_once_with("GET", "/api/tags")
    assert generate.request.call_args.args[:2] == ("POST", "/api/generate")
    body = json.loads(generate.request.call_args.args[2])
    assert json.loads(body["prompt"]) == {"description": "Train fare for [EMAIL]"}
    assert metrics["model_digest"] == DIGEST and metrics["output_tokens"] == 7


@pytest.mark.parametrize("models,reason", [
    ([], "model_missing"),
    ([{**TAG, "remote_host": "remote"}], "local_model_required"),
    ([{**TAG, "remote_model": "cloud-model"}], "local_model_required"),
    ([{**TAG, "digest": ""}], "invalid_response"),
])
def test_no_prompt_sent_when_tags_do_not_confirm_local_model(monkeypatch, models, reason):
    monkeypatch.setenv("WORKPLACE_EXPENSE_TARGET", "desktop")
    with patch.object(local, "HTTPConnection", return_value=reply({"models": models})), \
            patch.object(policy, "HTTPConnection") as generate:
        with pytest.raises(policy.PlannerUnavailable, match=reason):
            policy.ask_ollama(MODEL, "Taxi fare", {})
        generate.return_value.request.assert_not_called()


def test_user_supplied_destinations_and_redirects_are_rejected(monkeypatch):
    monkeypatch.setenv("WORKPLACE_EXPENSE_TARGET", "https://example.org")
    with patch.object(policy, "HTTPConnection") as connection:
        with pytest.raises(policy.PlannerUnavailable, match="invalid_target"):
            policy.ask_ollama(MODEL, "Train fare", {})
        connection.assert_not_called()
    monkeypatch.setenv("WORKPLACE_EXPENSE_TARGET", "desktop")
    with patch.object(local, "HTTPConnection", return_value=reply({}, 302)):
        with pytest.raises(policy.PlannerUnavailable, match="server_error"):
            local.model_digest(MODEL)


def test_desktop_rejects_unverified_generation(monkeypatch):
    monkeypatch.setenv("WORKPLACE_EXPENSE_TARGET", "desktop")
    with patch.object(local, "model_digest", return_value=DIGEST):
        for invalid in (generation(eval_count=0), generation(remote_host="remote"),
                        generation(total_duration=None), generation(prompt_eval_count=False)):
            with patch.object(policy, "HTTPConnection", return_value=reply(invalid)):
                with pytest.raises(policy.PlannerUnavailable):
                    policy.ask_ollama(MODEL, "Train fare", {})


def test_mac_and_worker_must_see_the_same_model(monkeypatch):
    monkeypatch.setenv("WORKPLACE_EXPECTED_DIGEST", DIGEST)
    with patch.object(local, "model_digest", return_value="b" * 64), \
            patch.object(policy, "ask_ollama") as generate:
        with pytest.raises(local.PlannerUnavailable, match="model_mismatch"):
            probe.probe()
        generate.assert_not_called()


def test_probe_catches_a_tag_change_during_warmup(monkeypatch):
    monkeypatch.setenv("WORKPLACE_EXPECTED_DIGEST", DIGEST)
    monkeypatch.setenv("WORKPLACE_EXPENSE_TARGET", "desktop")
    monkeypatch.setenv("WORKPLACE_OLLAMA_MODEL", MODEL)
    with patch.object(local, "model_digest", side_effect=[DIGEST, "b" * 64]), \
            patch.object(policy, "HTTPConnection", return_value=reply(generation())):
        with pytest.raises(local.PlannerUnavailable, match="model_mismatch"):
            probe.probe()


def test_offline_uses_only_base_compose_and_checks_configuration(monkeypatch):
    monkeypatch.setattr("sys.argv", ["live_workers", "offline"])
    with patch.object(cli, "compose") as run, patch.object(cli, "host_digest") as lookup, \
            patch.object(cli, "check_mode") as confirm:
        cli.main()
        lookup.assert_not_called()
        run.assert_called_once_with([*cli.BASE, *cli.UP, "--build"])
        confirm.assert_called_once_with("deterministic", "naive-bayes")


def test_preflight_failure_leaves_running_stack_in_place(monkeypatch):
    monkeypatch.setattr("sys.argv", ["live_workers", "start"])
    with patch.object(cli, "host_digest", return_value=DIGEST), \
            patch.object(cli, "compose", side_effect=[None, subprocess.CalledProcessError(1, "run")]) as run:
        with pytest.raises(SystemExit, match="not switched"):
            cli.main()
    assert len(run.call_args_list) == 2
    assert all("up" not in c.args[0] for c in run.call_args_list)


def test_live_evidence_rejects_fallback_wrong_digest_and_policy_disagreement():
    trace = [{"tool": "receipt", "ok": True}, {"tool": "ledger", "ok": True},
             {"tool": "software", "ok": False, "result": "Software limit JPY 12,000. Claim JPY 13,000.",
              "inference": dict(input_tokens=123, output_tokens=6, server_ms=32, model_digest=DIGEST)}]
    run = dict(planner="ollama", model=MODEL, trace=trace, status="blocked")
    assert cli.validate(run, "software", DIGEST)["output_tokens"] == 6
    for change in (dict(planner="local"), dict(model="unknown"), dict(status="review")):
        with pytest.raises(SystemExit):
            cli.validate({**run, **change}, "software", DIGEST)
    with pytest.raises(SystemExit):
        cli.validate(run, "software", "b" * 64)
    trace[-1]["result"] = "Ambiguous policy."
    with pytest.raises(SystemExit, match="spending limit"):
        cli.validate(run, "software", DIGEST)
