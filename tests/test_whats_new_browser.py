"""What's new in the top bar (#198): the bell, its New dot, the panel of folds and the older updates in a real browser, on the
internal password harness so the top bar matches live. Synthetic notes, loopback only, no paid AI."""
import os
import subprocess
import unittest

from tests.rendered_browser_support import owned_browser_evidence_directory
from tests import test_webapp as fixtures


class WhatsNewBrowserTest(unittest.TestCase):
    def test_bell_dot_panel_folds_and_older_updates(self):
        with owned_browser_evidence_directory() as evidence_root:
            result = subprocess.run(
                [fixtures.require_node(self), 'scripts/playwright-whats-new.mjs'],
                env={**os.environ, 'SQAG_OWNER_UAT_EVIDENCE_ROOT': evidence_root},
                text=True, capture_output=True, cwd=fixtures.ROOT, timeout=600,
            )
        self.assertEqual(result.returncode, 0, (result.stderr or result.stdout)[:4000])
        self.assertIn('"status": "PASS"', result.stdout)
        for case in ('B1-', 'B2-', 'B3-', 'B4-', 'B5-', 'B5-wrong-shape-', 'B6-', 'B7-', 'B7-escape-closes-a-dialog-', 'B8-', 'B9-', 'B10-', 'B11-', 'B12-', 'B13-', 'B14-', 'B15-', 'B16-', 'B17-', 'B18-', 'real-route-'):
            self.assertIn('"id": "' + case, result.stdout)


if __name__ == '__main__':
    unittest.main()
