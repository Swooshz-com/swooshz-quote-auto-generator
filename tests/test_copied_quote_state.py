"""scripts/lib/copied-quote-state.mjs decides what a duplicated quote may differ in from its source (#445).
The browser tests compare real copies with it; these check that it still reports what a copy must not change."""
import json
import subprocess
import unittest

from tests import test_webapp as fixtures

# Prints the paths copiedQuoteStateDifferences reports for each named [source, copy] pair read from stdin.
COMPARE = '''
import { copiedQuoteStateDifferences } from "./scripts/lib/copied-quote-state.mjs";
let input = "";
for await (const chunk of process.stdin) input += chunk;
const pairs = JSON.parse(input);
console.log(JSON.stringify(Object.fromEntries(Object.entries(pairs)
  .map(([name, [source, copy]]) => [name, copiedQuoteStateDifferences(source, copy).map((difference) => difference.path)]))));
'''
SOURCE_RECEIPT, COPY_RECEIPT = "a" * 64, "b" * 64


def quote(session_id, **draft_state):
    return {"session_id": session_id, "draft_state": draft_state}


def basis_quote(session_id, path, row):
    """A quote still at Quote Basis (no Output, so nothing is priced) with one row in the named list."""
    if path == "originalAnalysisSnapshot.line_items":
        return quote(session_id, outputRows=[], originalAnalysisSnapshot={"line_items": [row]})
    return quote(session_id, **{"outputRows": [], path: [row]})


class CopiedQuoteStateTest(unittest.TestCase):
    UNPRICED_LISTS = ("lineItems", "originalOutputRows", "pricingMatches", "originalAnalysisSnapshot.line_items")

    def differences(self, pairs):
        result = subprocess.run(
            [fixtures.require_node(self), "--input-type=module", "-e", COMPARE],
            input=json.dumps(pairs), text=True, capture_output=True, cwd=fixtures.ROOT, timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stderr[:2000])
        return json.loads(result.stdout)

    def test_status_of_an_unpriced_row_is_compared(self):
        # PR 613 G2d L6: the status check on rows without prices could be turned off and no test failed.
        def row(status, variant):
            return {"source_basis_line_id": "line-1", "status": status, "pricing_authority": {"variant": variant}}

        pairs = {}
        for path in self.UNPRICED_LISTS:
            for status in ("quantity-review", "included", "manual-price"):
                pairs[f"{path} {status}"] = [basis_quote("q-source", path, row("unmatched", "none")),
                                             basis_quote("q-copy", path, row(status, "none"))]
            # A row without its source's catalogue price reads "unmatched"; that is the one change allowed.
            pairs[f"{path} allowed"] = [basis_quote("q-source", path, row("matched", "catalog")),
                                        basis_quote("q-copy", path, row("unmatched", "none"))]
            pairs[f"{path} kept"] = [basis_quote("q-source", path, row("matched", "catalog")),
                                     basis_quote("q-copy", path, row("matched", "none"))]
        for name, found in self.differences(pairs).items():
            path, case = name.split(" ")
            with self.subTest(name):
                self.assertEqual(found, [] if case == "allowed" else [f"draft_state.{path}[0].status"])

    def test_copy_holds_a_receipt_of_its_own_wherever_its_source_holds_one(self):
        def pair(path, field, copy_fields):
            row = {"source_basis_line_id": "line-1", "status": "unmatched"}
            return [basis_quote("q-source", path, {**row, field: SOURCE_RECEIPT}), basis_quote("q-copy", path, {**row, **copy_fields})]

        pairs, expected = {}, {}
        for path in (*self.UNPRICED_LISTS, "outputRows"):
            for field in ("unmatched_pricing_offer", "deferred_pricing"):
                for case, copy_fields in (("own", {field: COPY_RECEIPT}), ("the source's", {field: SOURCE_RECEIPT}), ("none", {})):
                    name = f"{path} {field} {case}"
                    pairs[name] = pair(path, field, copy_fields)
                    expected[name] = [] if case == "own" else [f"draft_state.{path}[0].{field}"]
        self.assertEqual(self.differences(pairs), expected)

    def test_only_an_included_row_may_differ_in_leftover_prices(self):
        row = {"source_basis_line_id": "line-1", "status": "", "catalog_unit_price": 5}
        bare = {"source_basis_line_id": "line-1", "status": ""}
        output = lambda session_id, value: quote(session_id, outputRows=[value])
        found = self.differences({
            "included": [output("q-source", {**row, "price_mode": "Included"}), output("q-copy", {**bare, "price_mode": "Included"})],
            "priced": [output("q-source", {**row, "price_mode": "Priced"}), output("q-copy", {**bare, "price_mode": "Priced"})],
            "empty": [output("q-source", {**row, "unit_price_override": None}), output("q-copy", {**row, "unit_price_override": ""})],
            "zero": [output("q-source", {**row, "unit_price_override": 0}), output("q-copy", {**row, "unit_price_override": ""})],
        })
        self.assertEqual(found, {"included": [], "priced": ["draft_state.outputRows[0].catalog_unit_price"], "empty": [],
                                 "zero": ["draft_state.outputRows[0].unit_price_override"]})

    def test_only_the_source_may_hold_the_numbers_of_an_ended_price(self):
        # The source's record keeps a re-worded row's old numbers, which Output does not show; a copy never holds them.
        def pair(source_variant, copy_variant, **numbers):
            row = {"source_basis_line_id": "line-1", "status": "unmatched"}
            return [quote("q-source", outputRows=[{**row, "pricing_authority": {"variant": source_variant}, "effective_unit_price": 5}]),
                    quote("q-copy", outputRows=[{**row, "pricing_authority": {"variant": copy_variant}, **numbers}])]

        price = "draft_state.outputRows[0].effective_unit_price"
        self.assertEqual(self.differences({
            "left out": pair("historical", "historical"),
            "copied": pair("historical", "historical", effective_unit_price=6),
            "still priced": pair("manual", "manual"),
            "the source's own": pair("historical", "historical", effective_unit_price=5),
            "held by the copy alone": pair("historical", "historical", approved_quote_amount=5),
        }), {"left out": [], "copied": [price], "still priced": [price],
             "the source's own": [price],
             "held by the copy alone": ["draft_state.outputRows[0].approved_quote_amount"]})

    def test_status_of_an_output_row_is_the_sources_own(self):
        def output(session_id, status, **row):
            return quote(session_id, outputRows=[{"source_basis_line_id": "line-1", "status": status, **row}])

        manual = {"pricing_authority": {"variant": "manual"}}
        included = {"price_mode": "Included"}
        status = ["draft_state.outputRows[0].status"]
        self.assertEqual(self.differences({
            "typed price": [output("q-source", "unmatched", **manual), output("q-copy", "manual-price", **manual)],
            "included": [output("q-source", "included", **included), output("q-copy", "", **included)],
        }), {"typed price": status, "included": status})

    def test_the_row_kept_for_a_line_out_of_output_is_compared_without_its_price(self):
        # #445: a copy dropped these rows, so a line X'd and ticked back in was gone from it without a word.
        shown = {"source_basis_line_id": "line-1", "status": "matched"}
        kept = {"source_basis_line_id": "line-2", "description": "Synthetic chair", "status": "matched",
                "catalog_unit_price": 6, "pricing_authority": {"variant": "catalog"}}
        bare = {"source_basis_line_id": "line-2", "description": "Synthetic chair", "status": "unmatched"}
        copied = lambda *rows: [quote("q-source", outputRows=[shown], lineItems=[shown, kept]),
                                quote("q-copy", outputRows=[shown], lineItems=[shown, *rows])]
        found = self.differences({"kept": copied(bare), "dropped": copied(), "reworded": copied({**bare, "description": "Chair"})})
        self.assertEqual(found, {"kept": [], "dropped": ["draft_state.lineItems"], "reworded": ["draft_state.lineItems[1].description"]})

    def test_copy_names_the_pricing_reference_its_source_was_analysed_against(self):
        source = quote("q-source", originalAnalysisSnapshot={"pricing_analysis_seal": {"reference": {"id": "ref-1"}}})
        found = self.differences({
            "same": [source, quote("q-copy", originalAnalysisSnapshot={"pricing_analysis_seal": None, "pricing_reference": {"id": "ref-1"}})],
            "other": [source, quote("q-copy", originalAnalysisSnapshot={"pricing_analysis_seal": None, "pricing_reference": {"id": "ref-2"}})],
            "lost": [source, quote("q-copy", originalAnalysisSnapshot={"pricing_analysis_seal": None})],
        })
        self.assertEqual(found["same"], [])
        self.assertTrue(found["other"] and found["lost"], found)


if __name__ == "__main__":
    unittest.main()
