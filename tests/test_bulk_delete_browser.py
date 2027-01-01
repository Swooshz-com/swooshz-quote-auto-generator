"""Deleting several quotes from the Dashboard when some deletes fail (#517), in the real UI on database storage: a real
deletion hold, a quote that became another member's, one deleted in another tab, lost and cut-off replies, a list that
cannot be read, the open quote, a session that ends part way, and a phone. The words staff read are checked as a table.
Synthetic data, no paid AI."""
import json
import os
import subprocess
import unittest

from tests.rendered_browser_support import owned_browser_evidence_directory
from tests import test_webapp as fixtures

GENERIC = "Failed. Please try again. Contact support if this keeps happening."
CASES = ["retry", "held", "notMine", "otherTab", "lostReply", "listFails", "openQuote", "allSucceed", "selectAll", "sessionEnds",
         "goneOnRetry", "phone"]


def picked(number, customer="Synthetic Customer", project="Synthetic Booth"):
    """A quote's list entry as the page keeps it when the delete dialog opens."""
    return {"session_id": f"quote-{number:02d}synthetic", "customer_summary": {"customer_name": customer, "project_name": project}}


LONG = "Synthetic Exhibition Services International Holdings"
# (total, deleted, still listed, the ones in neither, list read, reference) -> what staff read
MESSAGES = [
    ((1, 0, 1, [], True, ""), f"This quote was not deleted. {GENERIC} Code: INTERNAL_ERROR."),
    ((1, 0, 0, [picked(1)], True, ""), "This quote could not be confirmed as deleted. It is no longer in the list: Synthetic Customer, Synthetic Booth "
     "(Ref QUOTE-01). Contact support if this keeps happening. Code: NOT_FOUND."),
    ((1, 0, 1, [], False, "ERR-0BAD5170"),
     f"This quote could not be confirmed as deleted because the quote list could not be read. {GENERIC} Reference: ERR-0BAD5170. Code: INTERNAL_ERROR."),
    ((4, 3, 1, [], True, "ERR-0BAD5170"), f"1 of the 4 selected quotes was not deleted. {GENERIC} Reference: ERR-0BAD5170. Code: INTERNAL_ERROR."),
    ((5, 1, 2, [picked(1), picked(2, "Another Customer", "Another Booth")], True, ""), "2 of the 5 selected quotes were not deleted. 2 of the 5 selected quotes could not be confirmed as deleted. "
     "They are no longer in the list: Synthetic Customer, Synthetic Booth (Ref QUOTE-01); Another Customer, Another Booth (Ref QUOTE-02). "
     f"{GENERIC} Code: INTERNAL_ERROR."),
    ((2, 1, 0, [picked(1)], True, "ERR-0BAD5170"), "1 of the 2 selected quotes could not be confirmed as deleted. It is no longer in the list: "
     "Synthetic Customer, Synthetic Booth (Ref QUOTE-01). Contact support if this keeps happening. Reference: ERR-0BAD5170. Code: NOT_FOUND."),
    ((3, 2, 1, [], False, ""), "2 of the 3 selected quotes were deleted. The other one could not be confirmed as deleted because the quote list "
     f"could not be read. {GENERIC} Code: INTERNAL_ERROR."),
    ((3, 0, 3, [], False, ""), f"None of the 3 selected quotes could be confirmed as deleted because the quote list could not be read. {GENERIC} Code: INTERNAL_ERROR."),
    # A quote with no name reads as its card does; one the page kept no entry for has only its reference.
    ((2, 0, 0, [picked(1, "", " "), {"session_id": "quote-02synthetic"}], True, ""), "2 of the 2 selected quotes could not be confirmed as deleted. "
     "They are no longer in the list: Untitled customer, Untitled quote (Ref QUOTE-01); (Ref QUOTE-02). Contact support if this keeps happening. "
     "Code: NOT_FOUND."),
    # The dialog does not scroll on a phone, so long names are shortened and only the first five are said.
    ((30, 0, 0, [picked(1, LONG, "W" * 60)] + [picked(number) for number in range(2, 31)], True, ""),
     "30 of the 30 selected quotes could not be confirmed as deleted. They are no longer in the list: "
     "Synthetic Exhibition Services Interna..., WWWWWWWWWWWWWWWWW... (Ref QUOTE-01); "
     + "; ".join(f"Synthetic Customer, Synthetic Booth (Ref QUOTE-0{number})" for number in range(2, 6))
     + " and 25 more. Contact support if this keeps happening. Code: NOT_FOUND."),
]
MESSAGE_SCRIPT = r"""
const fs = require("fs");
const source = fs.readFileSync("webapp/static/app.js", "utf8");
const take = (name) => { const start = source.indexOf(`\nfunction ${name}(`); return source.slice(start, source.indexOf("\n}\n", start) + 3); };
const constant = source.match(/^const GENERIC_FAILURE_MESSAGE = .*$/m)[0];
const character = source.match(/^const WHOLE_CHARACTER = .*$/m)[0];
const codes = source.slice(source.indexOf("\nconst ERROR_CODES = "), source.indexOf("]);", source.indexOf("\nconst ERROR_CODES = ")) + 3);
const texts = ["FAILURE_REASON_MESSAGES", "FAILURE_CODE_MESSAGES", "JOB_GONE_MESSAGE"]
  .map((name) => source.match(new RegExp(`^const ${name} = [^]*?;$`, "m"))[0]).join("\n");
const say = new Function([constant, character, codes, texts, ...["errorReferenceFrom", "errorCodeFrom", "withErrorCode", "withErrorCodes", "failureMessage",
  "genericFailureMessage", "safeQuoteSessionId", "dashboardSessionCustomerText", "dashboardSessionProjectText", "dashboardShortSessionReference",
  "shortText", "quoteSessionDeleteNames", "quoteSessionDeleteOutcomeMessage"].map(take),
  "return quoteSessionDeleteOutcomeMessage;"].join("\n"))();
console.log(JSON.stringify(JSON.parse(process.argv[1]).map(([total, deleted, listed, missing, listRead, reference]) => say({
  total, deleted, listed, missing, listRead, failure: reference ? { error_reference: reference } : {} }))));
"""


class BulkDeleteBrowserTest(unittest.TestCase):
    def test_only_confirmed_deletes_count_and_the_rest_are_still_tried(self):
        with owned_browser_evidence_directory() as evidence_root:
            result = subprocess.run(
                [fixtures.require_node(self), 'scripts/playwright-bulk-delete.mjs'],
                env={**os.environ, 'SQAG_OWNER_UAT_EVIDENCE_ROOT': evidence_root},
                text=True, capture_output=True, cwd=fixtures.ROOT, timeout=600,
            )
        self.assertEqual(result.returncode, 0, (result.stderr or result.stdout)[-4000:])
        evidence = json.loads(result.stdout[result.stdout.index('{'):])
        self.assertEqual(evidence['status'], 'PASS')
        self.assertEqual({name: case['status'] for name, case in evidence['cases'].items()}, {name: 'PASS' for name in CASES})

    def test_the_words_claim_no_more_than_was_confirmed(self):
        result = subprocess.run([fixtures.require_node(self), '-e', MESSAGE_SCRIPT, json.dumps([case for case, _ in MESSAGES])],
                                text=True, capture_output=True, cwd=fixtures.ROOT, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])
        for (case, expected), said in zip(MESSAGES, json.loads(result.stdout), strict=True):
            with self.subTest(case=case):
                self.assertEqual(said, expected)


if __name__ == '__main__':
    unittest.main()
