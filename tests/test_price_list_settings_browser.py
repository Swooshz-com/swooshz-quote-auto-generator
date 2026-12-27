"""Settings > Pricing Reference in the real page, on database storage (#443): what the admin sees is what the price list
saves. Synthetic data, no paid AI."""
import json
import os
import subprocess
import unittest

from tests.rendered_browser_support import owned_browser_evidence_directory
from tests import test_webapp as fixtures

CASES = ["importHasNoNameYet", "listThatDoesNotLoad", "importWhileManageLoads", "importBeforeManageLoads", "importTabWhileManageLoads",
         "sectionLetterByLetter", "removeAfterSection", "undoAfterSection", "addRowAfterSection",
         "boxKeepsTheTyping", "remarkStaysInternal", "excelHoldsNoRemark"]


class PriceListSettingsBrowserTest(unittest.TestCase):
    def test_a_price_list_saves_what_the_admin_sees(self):
        with owned_browser_evidence_directory() as evidence_root:
            result = subprocess.run(
                [fixtures.require_node(self), "scripts/playwright-price-list-settings.mjs"],
                env={**os.environ, "SQAG_OWNER_UAT_EVIDENCE_ROOT": evidence_root},
                text=True, encoding="utf-8", capture_output=True, cwd=fixtures.ROOT, timeout=300,
            )
        self.assertEqual(result.returncode, 0, (result.stderr or result.stdout)[-4000:])
        evidence = json.loads(result.stdout[result.stdout.index("{"):])
        self.assertEqual((evidence["status"], list(evidence["cases"])), ("PASS", CASES))


if __name__ == "__main__":
    unittest.main()
