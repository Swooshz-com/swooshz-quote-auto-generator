"""What the screens must do for someone at the keyboard and at every width staff use, in the real UI (#443 rows 17, 20,
21, 25 and 38): no key acts on the page a window covers, Tab stays inside the window, the teal outline shows only for the
keyboard, and no words run under the button beside them. Synthetic data, no paid AI."""
import json
import os
import subprocess
import unittest

from tests.rendered_browser_support import owned_browser_evidence_directory
from tests import test_webapp as fixtures

CASES = ["keys", "windows", "escape", "cards", "places", "amounts", "typing", "copying"]


class ScreenStandardsBrowserTest(unittest.TestCase):
    def test_every_screen_check_passes(self):
        with owned_browser_evidence_directory() as evidence_root:
            result = subprocess.run(
                [fixtures.require_node(self), "scripts/playwright-screen-standards.mjs"],
                env={**os.environ, "SQAG_OWNER_UAT_EVIDENCE_ROOT": evidence_root},
                text=True, capture_output=True, cwd=fixtures.ROOT, timeout=300,
            )
        self.assertEqual(result.returncode, 0, (result.stderr or result.stdout)[:4000])
        evidence = json.loads(result.stdout[result.stdout.index("{"):])
        self.assertEqual({name: case["status"] for name, case in evidence["cases"].items()}, {name: "PASS" for name in CASES})


if __name__ == "__main__":
    unittest.main()
