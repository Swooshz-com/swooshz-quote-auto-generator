import copy
import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path

from webapp import server


ROOT = Path(__file__).resolve().parents[1]


class CustomerCheckpointTests(unittest.TestCase):
    def test_production_navigation_save_and_restore_controls_without_provider(self):
        node = shutil.which("node")
        self.assertIsNotNone(node, "Node is required for the production navigation controls")
        texts = {"on two lines": "Synthetic hall\nstage and lights", "with two spaces": "Synthetic  hall", "with a hard space": "Synthetic\u00a0 hall"}
        saved = {name: {"text": text, "saved": server.quote_session_draft_state_value(text)} for name, text in texts.items()}
        result = subprocess.run(
            [node, "tests/customer_checkpoint_controls.cjs"], env={**os.environ, "SQAG_CHECKPOINT_TEXTS": json.dumps(saved)},
            cwd=ROOT, text=True, capture_output=True, timeout=60, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        proof = json.loads(result.stdout)
        self.assertEqual(proof["ai"], "switched off")
        # Each Next that has something to save sends one save: no editor open, reference B on Upload and then its Customer,
        # the three refused acknowledgements, the late one, a fresh quote, Next after Cancel and the accepted reference change.
        self.assertEqual(proof["synthetic_session_save_requests"], 10)
        self.assertGreaterEqual(len(proof["controls"]), 16)
        print(result.stdout, end="")

    def test_checkpoint_survives_production_draft_sanitization(self):
        checkpoint = {
            "version": 1, "sessionId": "quote-synthetic-checkpoint",
            "recoveryScope": "synthetic-scope",
            "pricingReferenceId": "synthetic-reference", "pricingReferenceSource": "company",
            "pricingReferenceDigest": "sha256:" + "a" * 64,
            "customer": {"client": {"name": "Synthetic Customer", "address": "A" * 4000},
                         "project": {"title": "Synthetic Exhibition", "show_name": "Synthetic Show"},
                         "quote_date": "2026-10-13", "project_number": "Synthetic-01"},
        }
        draft = {"customerStepCheckpoint": copy.deepcopy(checkpoint)}
        saved = server.quote_session_draft_state_value(draft)
        restored = json.loads(json.dumps(saved, sort_keys=True))
        self.assertEqual(restored["customerStepCheckpoint"], checkpoint)
        self.assertEqual(draft["customerStepCheckpoint"], checkpoint)
