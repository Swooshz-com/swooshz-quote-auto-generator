"""A pricing reference list the page cannot trust never overwrites saved quote recovery; a deleted reference opens the quote."""
import json
import subprocess
import unittest

from tests.test_webapp import ROOT, require_node


class StartupProfileRecoveryTest(unittest.TestCase):
    def test_startup_prerequisite_and_persistence_fence(self):
        completed = subprocess.run(
            [require_node(self), "tests/startup_profile_recovery_harness.cjs"],
            cwd=ROOT, text=True, capture_output=True, timeout=15,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(json.loads(completed.stdout), {"status": "PASS", "cases": 5, "referenceCases": 19, "contentCases": 49, "completionCases": 9, "earlyCases": 18, "keptCases": 17, "filesGoneCases": 12, "baseCompletionRed": True, "headCompletionGreen": True})
