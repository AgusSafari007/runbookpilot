"""End-to-end tests for RunbookPilot against the offline backend.

Run from the repo root:  python -m unittest discover -s tests -v
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from runbookpilot import guardrails
from runbookpilot.agent import TriageAgent
from runbookpilot.data import load_incidents, load_runbooks
from runbookpilot.sie_local import LocalSIEBackend


class TestRetrievalAccuracy(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.agent = TriageAgent(LocalSIEBackend(), load_runbooks())
        cls.incidents = load_incidents()

    def test_every_incident_matches_its_runbook(self):
        for incident in self.incidents:
            with self.subTest(incident=incident["id"]):
                result = self.agent.triage(incident)
                self.assertIsNotNone(result.chosen)
                self.assertEqual(result.chosen["id"], incident["expected_runbook_id"])
                self.assertTrue(result.confident)

    def test_extraction_finds_the_service(self):
        for incident in self.incidents:
            with self.subTest(incident=incident["id"]):
                result = self.agent.triage(incident)
                services = {e["text"] for e in result.entities if e["label"] == "service"}
                self.assertIn(incident["service"], services)

    def test_severity_is_assigned(self):
        for incident in self.incidents:
            with self.subTest(incident=incident["id"]):
                result = self.agent.triage(incident)
                self.assertIn(result.severity, ("SEV1", "SEV2", "SEV3", "SEV4"))

    def test_every_plan_has_steps(self):
        for incident in self.incidents:
            with self.subTest(incident=incident["id"]):
                result = self.agent.triage(incident)
                self.assertGreaterEqual(len(result.plan), 3)


class TestGuardrails(unittest.TestCase):
    def test_destructive_steps_need_approval(self):
        cases = [
            ("Delete every pod in the namespace", "kubectl delete pods --all -n cache"),
            ("Remove all logs at once", "rm -rf /var/lib/docker/containers/*/*.log"),
            ("Terminate idle sessions", "SELECT pg_terminate_backend(pid)"),
            ("Purge the dead-letter queue", "kafka-topics.sh --delete --topic billing-dlq"),
        ]
        for text, command in cases:
            with self.subTest(command=command):
                verdict = guardrails.check_step(text, command)
                self.assertEqual(verdict.tier, guardrails.TIER_APPROVAL)

    def test_diagnostic_steps_are_ok(self):
        verdict = guardrails.check_step("Check current memory usage versus limits",
                                        "kubectl top pods -n production --sort-by=memory")
        self.assertEqual(verdict.tier, guardrails.TIER_OK)

    def test_plans_flag_at_least_one_approval_step(self):
        agent = TriageAgent(LocalSIEBackend(), load_runbooks())
        flagged = 0
        for incident in load_incidents():
            result = agent.triage(incident)
            flagged += sum(1 for s in result.plan if s.tier == guardrails.TIER_APPROVAL)
        self.assertGreaterEqual(flagged, 2)


class TestLocalBackend(unittest.TestCase):
    def test_encode_is_deterministic(self):
        backend = LocalSIEBackend()
        a = backend.encode(["database connection pool exhausted", "tls certificate expired"])
        b = backend.encode(["database connection pool exhausted", "tls certificate expired"])
        self.assertEqual(a, b)

    def test_score_ranks_relevant_doc_first(self):
        backend = LocalSIEBackend()
        scores = backend.score(
            "pods OOMKilled exit code 137 memory limit",
            ["TLS certificate expired x509 handshake", "Pod OOMKilled memory pressure exit code 137"],
        )
        self.assertGreater(scores[1], scores[0])


if __name__ == "__main__":
    unittest.main()
