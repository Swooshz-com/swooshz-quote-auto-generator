import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class ChangedReferencePricesTest(unittest.TestCase):
    def test_typed_prices_are_kept_and_named_when_the_pricing_reference_changes_currency(self):
        node = shutil.which('node')
        self.assertIsNotNone(node, 'Node is required to run the page script.')
        completed = subprocess.run([node, 'tests/changed_reference_prices_harness.cjs'], cwd=ROOT, capture_output=True,
                                   text=True, encoding='utf-8', timeout=60)
        self.assertEqual(completed.returncode, 0, completed.stderr or completed.stdout)


if __name__ == '__main__':
    unittest.main()
