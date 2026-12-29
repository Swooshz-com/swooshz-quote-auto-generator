"""Render the real Customer summary with synthetic, offline API responses."""
import contextlib
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import unittest


ROOT = Path(__file__).resolve().parents[1]


class CustomerSummaryTest(unittest.TestCase):
    def test_visible_customer_summary_authority_matrix(self):
        node = shutil.which("node")
        if not node or not (ROOT / "node_modules/playwright/package.json").is_file():
            if os.environ.get("CI"):
                self.fail("Node and Playwright are required for Customer summary regression.")
            self.skipTest("Node or Playwright is unavailable.")
        # Another run on this computer may hold the port the script used to insist on (#446 row 24).
        taken = self.enterContext(contextlib.closing(socket.socket()))
        with contextlib.suppress(OSError):
            taken.bind(("127.0.0.1", 18820))
            taken.listen()
        completed = subprocess.run(
            [node, "scripts/playwright-customer-summary.mjs"],
            cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=120,
        )
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        result = json.loads(completed.stdout)
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["passed"], [
            "fresh-local", "fresh-workspace", "repeated-entry",
            "saved-authority", "recovered-authority", "pending-selection",
            "applied-selection", "applied-selection-back", "applied-selection-typed", "applied-selection-own-currency",
            "reselected-reference", "reselected-reference-typed",
            "reselected-currency", "reselected-currency-typed", "reselected-currency-rate-typed",
            "applied-selection-after-change", "reopened-draft-new-tax", "reopened-draft-typed-tax",
            "out-of-order-profiles",
            "stale-visible-negative-controls",
        ])
        self.assertEqual(result["failed"], [])


if __name__ == "__main__":
    unittest.main()
