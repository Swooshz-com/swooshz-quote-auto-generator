"""Staff read why an Excel uses the default quote template after the tagged one was deleted, in the real UI on database
storage (#443 row 19), also after a refresh while the file is made. Synthetic data, no paid AI."""
import os
import subprocess
import unittest

from tests.rendered_browser_support import owned_browser_evidence_directory
from tests import test_webapp as fixtures


class DeletedTemplateNoteBrowserTest(unittest.TestCase):
    def test_the_note_shows_with_the_file_and_after_a_refresh(self):
        with owned_browser_evidence_directory() as evidence_root:
            result = subprocess.run(
                [fixtures.require_node(self), "scripts/playwright-deleted-template-note.mjs"],
                env={**os.environ, "SQAG_OWNER_UAT_EVIDENCE_ROOT": evidence_root},
                text=True, capture_output=True, cwd=fixtures.ROOT, timeout=300,
            )
        self.assertEqual(result.returncode, 0, (result.stderr or result.stdout)[:4000])
        self.assertIn('"status": "PASS"', result.stdout)


if __name__ == "__main__":
    unittest.main()
