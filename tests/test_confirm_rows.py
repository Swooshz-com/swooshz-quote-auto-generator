"""The rows a Confirm sends, and the row Re leaves behind (#445): a line whose row was deleted in Output and that changed
since gets a row again, and a line of a copy that Re changed goes on waiting for its catalogue price. Also what staff read
when a request that may have saved the quote got no answer. The page's own functions on made-up quotes (tests/confirm_rows_harness.cjs): no browser, server or paid AI."""
import json
import subprocess
import unittest

from tests import test_webapp as existing

ITEM = {"id": "synthetic-stool", "description": "nos. synthetic stool", "section": "Floors", "unit": "nos", "catalog_unit_price": 6}
REFERENCE = {"id": "synthetic", "source": "company", "currency": "SGD", "digest_sha256": "sha256:" + "1" * 64, "items": [ITEM]}


def line(line_id, words="nos. synthetic stool", **fields):
    return {"id": line_id, "tag": "Include", "text": words, "quantity": 4, "unit": "nos", "confidence": 95, "pricing_keyword": ITEM["id"],
            "catalog_description": ITEM["description"], "pricing_reference_description": ITEM["description"], **fields}


def row(line_id, variant="none", words="nos. synthetic stool", **fields):
    return {"source_basis_line_id": line_id, "section": "Floors", "description": words, "quantity": 4, "unit": "nos", "price_mode": "Priced",
            "pricing_keyword": ITEM["id"], "catalog_description": ITEM["description"], "pricing_reference_description": ITEM["description"],
            "pricing_authority": {"version": 1, "variant": variant, "section": "Floors", "description": words, "unit": "nos",
                                  **({"price": 6, "currency": "SGD", "catalog_item_id": ITEM["id"], "pricing_reference_id": "synthetic",
                                      "pricing_reference_source": "company", "catalog_digest": REFERENCE["digest_sha256"]} if variant == "catalog" else {})},
            **fields}


class ConfirmRowsTest(unittest.TestCase):
    def page(self, **given):
        done = subprocess.run([existing.require_node(self), "tests/confirm_rows_harness.cjs"], cwd=existing.ROOT, capture_output=True,
                              text=True, encoding="utf-8", check=False, input=json.dumps({"reference": REFERENCE, **given}))
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def test_every_line_without_a_row_is_sent_one_so_the_server_can_price_it(self):
        lines = [line("row-1"), line("row-2"), line("row-3")]
        resized = [lines[0], lines[1], {**lines[2], "quantity": 5}]
        result = self.page(confirms=[
            # The second and third say the same as the first, and only the first still has its row.
            {"lines": lines, "now": resized, "rows": [row("row-1")]},
            {"lines": lines, "now": resized, "rows": []},
            {"lines": lines, "now": lines, "rows": [row("row-1"), row("row-2"), row("row-3")]},
        ])["confirms"]
        self.assertEqual([[(sent["id"], sent["quantity"]) for sent in confirm["sent"]] for confirm in result],
                         [[("row-1", 4), ("row-2", 4), ("row-3", 5)], [("row-1", 4), ("row-2", 4), ("row-3", 5)], [("row-1", 4), ("row-2", 4), ("row-3", 4)]])
        # The page itself gives no price: it asks for one.
        self.assertLessEqual({sent["price"] for confirm in result for sent in confirm["sent"]}, {"none", "historical"})
        # A refused Confirm leaves the quote as staff had it, without rows they deleted.
        self.assertEqual([[sent["id"] for sent in confirm["after_a_refusal"]] for confirm in result], [["row-1"], [], ["row-1", "row-2", "row-3"]])

    def test_a_row_of_an_older_quote_that_names_no_line_still_counts_as_its_lines(self):
        old = {key: value for key, value in row("").items() if key != "source_basis_line_id"}
        result = self.page(confirms=[{"lines": [line("row-1")], "now": [line("row-1")], "rows": [old]}])["confirms"][0]
        self.assertEqual(len(result["sent"]), 1)

    def test_a_copied_line_re_changes_goes_on_waiting_for_its_catalogue_price(self):
        analysed = [{"id": "floors", "title": "Floors", "lines": [line("row-1")]}]
        source = {"quoteBasisSections": analysed, "outputRows": [row("row-1", "catalog")], "lineItems": [],
                  "originalAnalysisSnapshot": {"quote_basis_sections": analysed, "line_items": []}}
        changed = {
            "size": {"quantity": 7}, "details": {"text": "nos. synthetic stool - in blue"}, "unit": {"unit": "sqm"},
            "other item": {"text": "Bar stool made to size", "pricing_keyword": "", "tag": "Custom", "custom_pricing": True},
        }
        given = {"row": row("row-1", "historical"), "before": line("row-1"), "analysed": analysed}
        revised = self.page(sources=[source], revisions=[{**given, "line": {**line("row-1"), **change}} for change in changed.values()]
                            + [{**given, "copied": [], "line": {**line("row-1"), "quantity": 7}}])["revised"]
        self.assertEqual(dict(zip([*changed, "not a copy"], [(found["price"], found["quantity"]) for found in revised])), {
            "size": ("historical", 7), "details": ("historical", 4), "unit": ("none", 4), "other item": ("none", 4), "not a copy": ("none", 7)})

    def test_a_request_without_an_answer_is_not_called_a_change_in_another_tab(self):
        lost, failed, changed = self.page(held=["CONNECTION_LOST", "INTERNAL_ERROR", ""])["dialogs"]
        for message, code in ((lost, "CONNECTION_LOST"), (failed, "INTERNAL_ERROR")):
            self.assertTrue(message.startswith("The server did not answer, so this page cannot tell whether your last change was saved. Reopen the quote"), message)
            self.assertTrue(message.endswith(f"Code: {code}."), message)
            self.assertNotIn("another tab", message)
        self.assertIn("another tab", changed)
        self.assertTrue(changed.endswith("Code: BASIS_STALE."), changed)

    def test_a_refused_request_for_prices_leaves_the_quote_as_it_was_and_says_why(self):
        def refused(status, code, **data):
            return {"ok": False, "status": status, "data": {"status": "blocked", "errors": ["Synthetic refusal."], "error_code": code, **data}}

        undecided = refused(409, "NEEDS_INPUT", basis_undecided=True)
        answers = {"400": refused(400, "INVALID_REQUEST"), "401": refused(401, "AUTH_REQUIRED"), "404": refused(404, "NOT_FOUND"), "413": refused(413, "NEEDS_INPUT", limit_message="Too long."),
                   "429": refused(429, "RATE_LIMITED"), "undecided": undecided, "elsewhere": {"ok": False, "status": 409, "data": {"status": "conflict"}},
                   "lost": {"ok": False, "status": 0, "data": {"fetch_failed": True}}, "failed": refused(500, "INTERNAL_ERROR"), "unreadable": {"ok": True, "status": 200, "data": {}}}
        found = dict(zip(answers, self.page(answers=list(answers.values()))["answers"]))
        for name in ("400", "401", "404", "413", "429", "undecided"):  # nothing was saved: the draft is still the one the server holds
            self.assertEqual(found[name][:3], [True, "saved-version", ""], name)
        # Whether it was saved is not known: staff go on, and the next save goes on from it when it was (test_quote_page_saves).
        for name in ("lost", "failed"):
            self.assertEqual(found[name][:3], [False, "saved-version", ""], name)
        self.assertEqual({name: found[name][:3] for name in ("elsewhere", "unreadable")}, {"elsewhere": [False, False, ""], "unreadable": [False, False, "INTERNAL_ERROR"]})
        said = {name: " ".join(messages) for name, (_, _, _, messages, _) in found.items()}
        start = "The prices of the rows Reset Draft put back were not given. "
        self.assertEqual({name: said[name] for name in ("401", "413", "429", "elsewhere", "lost")}, {
            "401": start + "You are signed out. Sign in, then try again. Code: AUTH_REQUIRED.",
            "413": start + "Too long. Code: NEEDS_INPUT.",
            "429": start + "Too many requests in a short time. Wait a minute, then press Reset Draft again. Code: RATE_LIMITED.",
            "elsewhere": "",  # the "Quote not saved" dialog says it
            "lost": start + "The server did not answer. Press Reset Draft again. Code: CONNECTION_LOST."})
        self.assertFalse([name for name, words in said.items() if "another tab" in words])
        self.assertEqual({after for *_, after in found.values()}, {""}, "the mark of one quote followed staff to the next")

    def test_a_confirm_that_would_leave_output_empty_is_known_before_it_is_sent(self):
        lines, rows = [line("row-1"), line("row-2", "nos. synthetic table")], [row("row-1"), row("row-2", words="nos. synthetic table")]
        quote = {"lines": lines, "now": lines, "confirmed": rows, "rows": []}
        cases = {
            "every row deleted": (quote, True), "one row left": ({**quote, "rows": rows[1:]}, False),
            "one line changed since": ({**quote, "now": [{**lines[0], "quantity": 9}, lines[1]]}, False),
            "one line X'd and ticked again": ({**quote, "again": ["row-1"]}, False),
            "the only changed line X'd": ({**quote, "now": [{**lines[0], "quantity": 9, "tag": "Exclude"}, lines[1]]}, True),
            "never confirmed": ({**quote, "confirmed": []}, False),
        }
        found = self.page(emptied=[case for case, _ in cases.values()])["emptied"]
        self.assertEqual(dict(zip(cases, found)), {name: empty for name, (_, empty) in cases.items()})


if __name__ == "__main__":
    unittest.main()
