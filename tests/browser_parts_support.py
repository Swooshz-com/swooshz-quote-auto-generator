"""The parts of a browser script as tests: each part has a server and a browser of its own, and a class runs two at a time."""
from concurrent.futures import ThreadPoolExecutor
import os
import subprocess

from tests import test_webapp as fixtures
from tests.rendered_browser_support import owned_browser_evidence_directory


def run_part(test, part, script='playwright-duplicate-quote.mjs'):
    """One part of a browser script, on a server of its own: the app takes at most 30 quote saves a minute from one person."""
    with owned_browser_evidence_directory() as evidence_root:
        result = subprocess.run(
            [fixtures.require_node(test), f'scripts/{script}', part],
            env={**os.environ, 'SQAG_OWNER_UAT_EVIDENCE_ROOT': evidence_root},
            text=True, capture_output=True, cwd=fixtures.ROOT, timeout=600,
        )
    test.assertEqual(result.returncode, 0, (result.stderr or result.stdout)[:4000])
    test.assertIn('"status": "PASS"', result.stdout)


def part(*names):
    """A test of these parts of the script; each that fails is named."""
    def test(self):
        for name in names:
            with self.subTest(name):
                self.runs[name].result()
    test.parts = names
    return test


class BrowserParts:
    """Mixed into a TestCase that names its `script` and has a `part(...)` for each test."""
    script = ""

    @classmethod
    def setUpClass(cls):
        pool = ThreadPoolExecutor(2)
        cls.addClassCleanup(pool.shutdown, cancel_futures=True)
        cls.runs = {name: pool.submit(run_part, cls(test), name, cls.script)
                    for test, value in vars(cls).items() for name in getattr(value, "parts", ())}
