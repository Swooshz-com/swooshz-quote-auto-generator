"""The parts of scripts/playwright-signed-out-elsewhere.mjs as tests: each has a server and a browser of its own, so those of one
test file run side by side."""
from concurrent.futures import ThreadPoolExecutor
import os
import subprocess

from tests.rendered_browser_support import owned_browser_evidence_directory
from tests import test_webapp as fixtures


class SignedOutElsewhereParts:
    """Mixed into a TestCase that names the checks of each of its parts in `checks`."""
    checks = {}

    @classmethod
    def setUpClass(cls):
        node = fixtures.require_node(cls())
        pool = ThreadPoolExecutor(len(cls.checks))
        cls.addClassCleanup(pool.shutdown, cancel_futures=True)
        cls.runs = {part: pool.submit(cls.run_script, node, part) for part in cls.checks}

    @staticmethod
    def run_script(node, part):
        with owned_browser_evidence_directory() as evidence_root:
            return subprocess.run(
                [node, 'scripts/playwright-signed-out-elsewhere.mjs', part],
                env={**os.environ, 'SQAG_OWNER_UAT_EVIDENCE_ROOT': evidence_root},
                text=True, encoding='utf-8', capture_output=True, cwd=fixtures.ROOT, timeout=600,
            )

    def passes(self, part):
        result = self.runs[part].result()
        self.assertEqual(result.returncode, 0, (result.stderr or result.stdout)[:4000])
        self.assertIn('"status": "PASS"', result.stdout)
        for name in self.checks[part]:
            self.assertIn(f'"{name}": true', result.stdout, name)
