import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from unittest import mock

from tests import test_webapp as existing
from webapp import server as webapp

ROOT = Path(__file__).resolve().parents[1]
VINYL = "synthetic-floors-synthetic-vinyl-floor-finish"


class ChangedReferencePricesTest(unittest.TestCase):
    def check(self, case):
        node = shutil.which('node')
        self.assertIsNotNone(node, 'Node is required to run the page script.')
        completed = subprocess.run([node, 'tests/changed_reference_prices_harness.cjs', case], cwd=ROOT, capture_output=True,
                                   text=True, encoding='utf-8', timeout=60)
        self.assertEqual(completed.returncode, 0, completed.stderr or completed.stdout)

    def test_typed_prices_and_included_stay_with_their_rows(self):
        self.check('rows')

    def test_a_typed_price_in_another_currency_is_not_called_a_price(self):
        self.check('labels')

    def test_confirm_is_held_once_for_typed_prices_that_no_longer_count(self):
        self.check('hold')

    def test_confirm_names_each_typed_price_that_no_longer_counts(self):
        self.check('message')

    def test_the_message_is_true_when_only_the_quotes_own_currency_changed(self):
        self.check('clearCompany')

    def test_an_xd_line_holds_no_other_currency_back(self):
        self.check('xdLine')

    def test_a_refused_currency_names_each_line_with_a_typed_price(self):
        self.check('currencyKept')

    def test_a_line_that_has_its_price_is_not_named(self):
        self.check('pricedLines')

    def test_an_item_picked_after_a_price_was_typed_asks_for_its_own_price(self):
        self.check('pickedItem')

    def test_the_first_price_typed_after_a_lost_item_stays(self):
        self.check('lostItem')

    def test_a_long_message_names_twenty_lines(self):
        self.check('longQuote')

    def test_the_servers_answer_does_not_replace_a_typed_price(self):
        self.check('serverAnswer')

    def test_typed_prices_are_kept_while_the_reference_is_deleted(self):
        self.check('deletedReference')

    def test_a_new_quote_forgets_what_the_last_one_was_told(self):
        self.check('newQuote')


class SavedLinesWithoutARowTest(unittest.TestCase):
    def test_a_saved_price_follows_the_price_list_only_when_staff_confirm_again(self):
        fixture = existing.WebappServerTest()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        path = webapp.pricing_references_root() / "synthetic-exhibition-fixture-pricing" / "pricing-catalog.json"
        original = path.read_text(encoding="utf-8")
        raw = {"analysis_findings": [], "blocking_clarification_questions": [], "quote_basis_sections": [{"id": "floors", "title": "Synthetic Floors", "lines": [
            {"id": line_id, "tag": "Confirm", "text": "synthetic vinyl floor finish", "quantity": quantity, "unit": "sqm", "confidence_pct": 85, "pricing_keyword": VINYL}
            for line_id, quantity in (("hall", 20), ("bar", 30))]}],
            "line_items": [{"section": "Synthetic Floors", "source_basis_line_id": "hall", "description": "synthetic vinyl floor finish", "quantity": 20, "unit": "sqm", "pricing_keyword": VINYL}]}
        with mock.patch.dict(os.environ, fixture._ledger_env(), clear=False), existing.LocalRunnerServer() as runner:
            headers = fixture._ledger_runner_headers(runner)
            payload = fixture._ledger_draft_payload("quote-saved-without-a-row")
            request = fixture._ledger_carry_draft(payload, fixture._ledger_draft(runner, headers, payload, raw))
            for line_id in ("hall", "bar"):
                fixture._ledger_line(request, line_id)["tag"] = "Include"
            fixture._ledger_sync(request)
            saved = fixture._ledger_post(runner, headers, "/api/quote-sessions", request)
            self.assertEqual(saved["status"], 200, saved["text"][-800:])
            reopened = fixture._ledger_reopened(request, fixture.http_json(runner, "GET", "/api/quote-sessions/quote-saved-without-a-row"))
            for line_id in ("hall", "bar"):
                self.assertEqual(fixture._ledger_price(fixture._ledger_normalize(runner, headers, reopened), line_id), 10.40)
            changed = json.loads(original)
            next(item for item in changed["items"] if item["id"] == VINYL)["sale_unit_price"] = 12.5
            path.write_text(json.dumps(changed), encoding="utf-8")
            self.addCleanup(path.write_text, original, encoding="utf-8")
            # The page as it was: refused as a whole. The page with the new list: no price, neither the old nor the new, until its Confirm asks.
            self.assertEqual(fixture._ledger_post(runner, headers, "/api/line-items/normalize", request)["status"], 400)
            request["quote_session"]["draft_state"]["quoteDetails"]["commercial_snapshot"]["pricing_basis"]["digest"] = webapp.pricing_reference_catalog_digest(changed)
            for line_id in ("hall", "bar"):
                self.assertIsNone(fixture._ledger_price(fixture._ledger_normalize(runner, headers, request), line_id))
            saved = fixture._ledger_post(runner, headers, "/api/quote-sessions", request)
            for line_id in ("hall", "bar"):
                saved = fixture._ledger_select(runner, headers, request, line_id, VINYL, fixture._ledger_revision(saved, line_id))
                self.assertEqual(saved["body"]["selections"], [{"source_basis_line_id": line_id, "status": "selected"}])
                self.assertEqual(fixture._ledger_price(saved["body"]["line_items"], line_id), 12.5)


if __name__ == '__main__':
    unittest.main()
