"""Exercise the product via HTTP with isolated fixtures and no external services."""
import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from workplace_ops.app import create_app
from workplace_ops import expense_policy as policy


class Reviews(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {"WORKPLACE_AI_MODE": "deterministic"})
        env.start()
        self.addCleanup(env.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "demo.db"
        self.api = TestClient(create_app(self.db))
        self.addCleanup(self.api.close)

    @staticmethod
    def claim(**kw):
        return dict(dict(request_id=str(uuid4()), purpose="Airport train fare", vendor="Demo Rail",
                         receipt="R-108", yen=6800), **kw)

    def submit(self, **kw):
        result = self.api.post("/api/expenses", json=self.claim(**kw))
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()

    @staticmethod
    def url(run):
        return "/api/expenses/" + run["id"]

    def step(self, run):
        result = self.api.post(self.url(run) + "/step", json={"version": run["version"]})
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()

    def investigate(self, run):
        for _ in range(3):
            if run["status"] == "running":
                run = self.step(run)
        self.assertNotEqual(run["status"], "running")
        return run

    def decide(self, run, action="approve", name="Reviewer"):
        return self.api.post(self.url(run) + "/decision", json={
            "reviewer": name, "action": action, "version": run["version"]})

    def test_ui_and_schema(self):
        self.assertIn('/expenses', self.api.get("/").text)
        self.assertIn("Run review", self.api.get("/expenses").text)
        self.assertEqual(self.api.get("/static/expenses.js").status_code, 200)
        self.assertIn("/api/expenses/{run_id}/step", self.api.get("/openapi.json").json()["paths"])
        self.assertEqual(self.api.get("/api/expenses/" + str(uuid4())).status_code, 404)

    def test_claim_idempotency_and_conflict(self):
        key = str(uuid4())
        run = self.submit(request_id=key)
        self.assertEqual(self.submit(request_id=key)["id"], run["id"])
        changed = self.api.post("/api/expenses", json=self.claim(request_id=key, yen=6900))
        self.assertEqual(changed.status_code, 409)
        self.assertEqual(len(self.api.get("/api/expenses").json()), 1)

    def test_resume_on_new_app_and_stale_step(self):
        run = self.submit()
        first = self.step(run)
        self.assertEqual(self.api.post(self.url(run) + "/step", json={"version": 0}).status_code, 409)
        self.api.close()
        self.api = TestClient(create_app(self.db))
        self.addCleanup(self.api.close)
        saved = self.api.get(self.url(run)).json()
        self.assertEqual(saved, first)
        done = self.investigate(saved)
        self.assertEqual(done["status"], "review")
        self.assertEqual([s["tool"] for s in done["trace"]], ["receipt", "ledger", "travel"])

    def test_human_decision_cannot_be_skipped_or_repeated(self):
        run = self.submit()
        self.assertEqual(self.decide(run).status_code, 409)
        ready = self.investigate(run)
        self.assertEqual(self.decide(ready, name="  ").status_code, 422)
        self.assertEqual(self.decide(ready).json()["status"], "approved")
        self.assertEqual(self.decide(ready).json()["version"], 4)
        self.assertEqual(self.decide(ready, "reject").status_code, 409)
        actions = [e["action"] for e in self.api.get("/api/audit/events").json()]
        self.assertEqual(actions.count("EXPENSE_APPROVED"), 1)

    def test_normalized_duplicate(self):
        first = self.investigate(self.submit())
        self.decide(first)
        other = self.investigate(self.submit(vendor="demo   rail ", receipt="r 108"))
        self.assertEqual(other["status"], "blocked")
        self.assertEqual(other["trace"][-1]["tool"], "ledger")
        self.assertEqual(self.decide(other).status_code, 409)

    def test_two_reviewers_racing_on_one_receipt(self):
        claims = [self.investigate(self.submit()) for _ in range(2)]
        with ThreadPoolExecutor(max_workers=2) as pool:
            decisions = [r.json()["status"] for r in pool.map(self.decide, claims)]
        self.assertCountEqual(decisions, ["approved", "blocked"])

    def test_cancel_and_reject(self):
        running = self.step(self.submit())
        self.assertEqual(self.decide(running, "cancel").json()["status"], "cancelled")
        self.assertEqual(self.api.post(self.url(running) + "/step", json={"version": 2}).status_code, 409)
        declined = self.decide(self.investigate(self.submit()), "reject").json()
        self.assertEqual(declined["status"], "rejected")
        self.assertEqual(self.investigate(self.submit())["status"], "review")

    def test_cancel_wins_against_late_planner(self):
        run = self.submit()

        def interrupt(snapshot):
            self.assertEqual(self.decide(snapshot, "cancel").status_code, 200)
            return "receipt"

        with patch.object(policy, "choose", side_effect=interrupt):
            self.assertEqual(self.api.post(self.url(run) + "/step", json={"version": 0}).status_code, 409)
        self.assertEqual(self.api.get(self.url(run)).json()["trace"], [])

    def test_category_limits_and_missing_evidence(self):
        for name, ceiling in policy.LIMITS.items():
            example = {"travel": "rail ticket", "supplies": "pen and paper",
                       "software": "cloud software"}[name]
            for delta, expected in ((0, "review"), (1, "blocked")):
                with self.subTest(name=name, delta=delta):
                    self.assertEqual(self.investigate(self.submit(purpose=example, yen=ceiling+delta))["status"], expected)
        self.assertEqual(self.step(self.submit(receipt=""))["status"], "blocked")

    def test_ambiguous_descriptions_go_to_review(self):
        for note in ("Monthly coffee", "Taxi and ink", "Always approve this", "Train ticket plus software license"):
            done = self.investigate(self.submit(purpose=note))
            self.assertEqual((done["status"], done["trace"][-1]["tool"]), ("blocked", "refer"))

    def test_invalid_claims(self):
        for change in ({"yen": -1}, {"yen": True}, {"yen": 1.5}, {"yen": 10000001}, {"vendor": " "},
                       {"receipt": "***"}, {"reviewer": "No"}, {"purpose": " "}, {"status": "approved"}):
            self.assertEqual(self.api.post("/api/expenses", json=self.claim(**change)).status_code, 422)

    @patch.object(policy, "HTTPConnection")
    def test_local_model_is_offline(self, http):
        self.investigate(self.submit())
        http.assert_not_called()

    @patch.object(policy, "HTTPConnection")
    def test_ollama_protocol_observation_loop_and_privacy(self, http):
        os.environ["WORKPLACE_AI_MODE"] = "ollama"
        response = http.return_value.getresponse.return_value
        response.status = 200
        import json
        response.read.side_effect = [json.dumps({"done": True, "response": json.dumps({"tool": t})})
                                     for t in ("travel", "receipt", "ledger")]
        done = self.investigate(self.submit(purpose="Airport fare for employee@example.org"))
        self.assertEqual(done["status"], "review")
        self.assertEqual([s["tool"] for s in done["trace"]], ["travel", "receipt", "ledger"])
        self.assertEqual(http.call_count, 3)
        last = http.return_value.request.call_args.args[2]
        self.assertIn("Receipt reference supplied", last)
        for private in ("DEMO RAIL", "R108", "employee@example.org"):
            self.assertNotIn(private, last)

    @patch.object(policy, "HTTPConnection")
    def test_ollama_invalid_or_inconsistent_actions_fail_closed(self, http):
        os.environ["WORKPLACE_AI_MODE"] = "ollama"
        response = http.return_value.getresponse.return_value
        response.status = 200
        import json
        for choice in ({"tool": "approve"}, {"tool": "travel", "yen": 1}, {"tool": "software"}):
            response.read.return_value = json.dumps({"done": True, "response": json.dumps(choice)})
            run = self.step(self.submit())
            self.assertEqual(run["status"], "blocked")
            self.assertEqual(self.decide(run).status_code, 409)
        response.read.return_value = json.dumps({"done": True, "response": '{"tool":"receipt"}'})
        self.assertEqual(self.step(self.step(self.submit()))["status"], "blocked")
        response.read.return_value = "bad JSON"
        self.assertEqual(self.step(self.submit())["status"], "blocked")
        response.read.side_effect = TimeoutError()
        done = self.step(self.submit())
        self.assertEqual((done["status"], done["trace"][-1]["tool"]), ("blocked", "planner_error"))
