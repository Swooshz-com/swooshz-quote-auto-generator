"""Half a cent rounds up, as on paper (#390): the same in the server, on the page and in the quote file, tax included.

A quote saved while amounts were still multiplied as binary numbers keeps its own line amounts: the owned-quote tests in
test_webapp.py hold the server to that, and the browser check `half-cents` (scripts/e2e-quote-flow.mjs) follows one such
quote from the screen to both files.

In a quote with an exchange rate a line is its quantity times the unit price the quote shows (#334). A quote saved before
that keeps its line amounts too; the browser check `converted-amounts` follows one.

A pricing reference's unit price, cost times markup, follows the same rule, and one saved earlier keeps its prices until an
admin saves a change to it.
"""
from fractions import Fraction
import json
from pathlib import Path
import random
import subprocess
import tempfile
import unittest

from scripts import generate_quote as generator
from tests import test_webapp as fixtures
from webapp import quote_engine
from webapp import server as webapp

# Quantity, unit price, the amount on paper, and the amount binary numbers gave.
LOST_HALF_CENTS = (
    (40.5, 2946.45, 119331.23, 119331.22), (8.7, 40.25, 350.18, 350.17), (2.5, 0.09, 0.23, 0.22), (0.1, 1.15, 0.12, 0.11), (8.25, 0.74, 6.11, 6.1),
)

# The page's own rounding functions, run on [value, multiplier, saved] lists read from stdin.
PAGE_AMOUNTS = r"""
const source = require("fs").readFileSync("webapp/static/app.js", "utf8");
const taken = source.match(/^function roundCommercialCents\([\s\S]*?^}/m)[0];
const round = new Function(`${taken}; return roundCommercialCents;`)();
const asked = JSON.parse(require("fs").readFileSync(0, "utf8"));
console.log(JSON.stringify(asked.map((numbers) => round(...numbers))));
"""
# And its rule for a line at an exchange rate, run on lists of named numbers.
PAGE_CONVERTED_LINES = r"""
const source = require("fs").readFileSync("webapp/static/app.js", "utf8");
const taken = ["roundCommercialCents", "numberOrNull", "convertedLineAmount"].map((name) => source.match(new RegExp(`^function ${name}\\([\\s\\S]*?^}`, "m"))[0]);
const convert = new Function(`${taken.join("\n")}; return convertedLineAmount;`)();
const asked = JSON.parse(require("fs").readFileSync(0, "utf8"));
console.log(JSON.stringify(asked.map(({ unit_price: unitPrice, basis_amount: basisAmount, ...numbers }) => convert({ ...numbers, unitPrice, basisAmount }))));
"""


def on_paper(first, second):
    """The product to the cent, half a cent up, worked out in whole numbers only."""
    return int(Fraction(str(first)) * Fraction(str(second)) * 100 + Fraction(1, 2)) / 100


def made_up_amounts():
    """Quantities and prices a quote can hold, half of them landing on exactly half a cent."""
    pick = random.Random(390)
    pairs = [(quantity, price) for quantity, price, *_ in LOST_HALF_CENTS]
    for _ in range(2000):
        pairs.append((pick.randrange(1, 100000) / 100, pick.randrange(1, 1000000) / 100))
        pairs.append((pick.randrange(1, 4000) + 0.5, (2 * pick.randrange(1, 250000) + 1) / 100))
    return pairs


def page_answers(test, script, asked):
    result = subprocess.run([fixtures.require_node(test), "-e", script], input=json.dumps(asked), text=True,
                            capture_output=True, cwd=fixtures.ROOT, timeout=60)
    test.assertEqual(result.returncode, 0, result.stderr[:2000])
    return json.loads(result.stdout)


class HalfCentTest(unittest.TestCase):
    def page_amounts(self, asked):
        return page_answers(self, PAGE_AMOUNTS, asked)

    def test_the_server_the_page_and_paper_agree_on_every_amount(self):
        pairs = made_up_amounts()
        paper = [on_paper(*pair) for pair in pairs]
        self.assertEqual([quote_engine.row_basis_amount(*pair) for pair in pairs], paper)
        self.assertEqual(self.page_amounts(pairs), paper)

    def test_a_saved_amount_stays_only_where_the_old_sum_gave_it(self):
        asked, kept = [], []
        for quantity, price, paper, before in LOST_HALF_CENTS:
            for saved, amount in ((before, before), (paper, paper), (round(before - 0.01, 2), paper), (round(paper + 0.01, 2), paper), (None, paper)):
                asked.append((quantity, price, saved))
                kept.append(amount)
        self.assertEqual([quote_engine.row_basis_amount(*numbers) for numbers in asked], kept)
        self.assertEqual(self.page_amounts(asked), kept)

    def test_the_excel_files_formulas_give_the_amounts_already_shown(self):
        # 9% of 119,705.50 is 10,773.495; 7.1% of it is 8,499.0905.
        rows = [{"description": "Synthetic wall", "quantity": 40.5, "unit": "sqm", "price_mode": "Priced", "unit_price_override": 2946.45},
                {"description": "Synthetic counter", "quantity": 1, "unit": "nos", "price_mode": "Priced", "unit_price_override": 374.27}]
        for rate, tax in ((0.09, 10773.5), (0.071, 8499.09)):
            with self.subTest(rate=rate):
                brief = {"currency": "SGD", "tax": {"label": "GST", "rate": rate}, "line_items": rows}
                lines = generator.prepare_lines(brief, [], allow_ambiguous=True)
                self.assertEqual([line.amount for line in lines], [119331.23, 374.27])
                # The server and the page show the tax of the same subtotal at the rate the formula prints.
                self.assertEqual(generator.tax_cents(119705.5, rate), tax)
                self.assertEqual(self.page_amounts([[119705.5, generator.tax_rate_text(rate)]]), [tax])


def made_up_converted_lines():
    """(quantity, unit price in the price list's currency, exchange rate) of lines a quote can hold."""
    pick = random.Random(334)
    lines = [(5, 14.4, 1.3499), (22, 6, 1.3499), (8.7, 40.25, 1.3499), (5, 14.4, 0.73915), (3, 1.01, 1.37)]
    for _ in range(2000):
        quantity = pick.choice((pick.randrange(1, 60), pick.randrange(10, 5000) / 10, pick.randrange(100, 20000) / 100))
        lines.append((quantity, pick.randrange(1, 300000) / 100, pick.choice((1.3499, 0.73915, 3, 0.0000812, 11873.25))))
    return lines


def line_numbers(quantity, unit_price, rate, basis_amount, saved=None):
    return {"quantity": quantity, "unit_price": unit_price, "rate": rate, "basis_amount": basis_amount, "saved": saved}


class ConvertedLineTest(unittest.TestCase):
    """At an exchange rate a line is its quantity times the unit price the quote shows (#334, INT-SQAG-202612180007)."""

    def server_and_page(self, asked):
        server = [webapp.converted_line_amount(**numbers) for numbers in asked]
        self.assertEqual(page_answers(self, PAGE_CONVERTED_LINES, asked), server)
        return server

    def written(self, numbers):
        """The unit price and the amount the Excel and the PDF show."""
        row = {"description": "Synthetic wall", "quantity": numbers["quantity"], "unit": "sqm", "price_mode": "Priced",
               "unit_price_override": numbers["unit_price"], "pricing_basis_amount": numbers["basis_amount"],
               "approved_quote_amount": numbers["saved"]}
        brief = {"currency": "USD", "exchange_rate": numbers["rate"], "line_items": [row]}
        [_section, entry] = generator.render_quote_entries(generator.prepare_lines(brief, [], allow_ambiguous=True), brief)
        return entry["unit_price"], entry["amount"]

    def test_the_server_the_page_the_files_and_paper_agree(self):
        lines = made_up_converted_lines()
        shown = [on_paper(price, rate) for _, price, rate in lines]
        paper = [on_paper(quantity, price) for (quantity, *_), price in zip(lines, shown)]
        # 5 x 19.44, 22 x 8.10, 8.7 x 54.33, 5 x 10.64 and 3 x 1.38.
        self.assertEqual(paper[:5], [97.2, 178.2, 472.67, 53.2, 4.14])
        asked = [line_numbers(*line, on_paper(*line[:2])) for line in lines]
        self.assertEqual(self.server_and_page(asked), paper)
        self.assertEqual([self.written(numbers) for numbers in asked], list(zip(shown, paper)))

    def test_an_amount_saved_by_the_earlier_rule_stays_everywhere(self):
        # 72.00 x 1.3499 = 97.1928: an earlier release saved 97.19. Any other amount, and a line at another rate, is worked out anew.
        cases = [(line_numbers(5, 14.4, 1.3499, 72.0, saved), amount)
                 for saved, amount in ((97.19, 97.19), (97.2, 97.2), (97.18, 97.2), (None, 97.2))]
        cases.append((line_numbers(5, 14.4, 1.35, 72.0, 97.19), 97.2))
        # Older still, a half cent lost: 17 x 40.25 = 684.25, at 0.74 that is 506.345, saved as 506.34.
        cases.append((line_numbers(17, 40.25, 0.74, 684.25, 506.34), 506.34))
        asked, amounts = [numbers for numbers, _ in cases], [amount for _, amount in cases]
        self.assertEqual(self.server_and_page(asked), amounts)
        self.assertEqual([self.written(numbers)[1] for numbers in asked], amounts)

    def test_a_line_with_no_price_or_quantity_to_show_is_converted_whole(self):
        asked = [line_numbers(None, None, 1.35, 72.0), line_numbers(5, None, 1.35, 72.0), line_numbers(None, 14.4, 1.35, 72.0),
                 line_numbers(5, 14.4, 1.35, None)]
        self.assertEqual(self.server_and_page(asked), [97.2, 97.2, 97.2, None])

    def test_a_line_in_the_quotes_own_currency_stays_quantity_times_price(self):
        # Rate 1: a quote in its price list's currency, and a price typed in the quote's currency.
        self.assertEqual(self.server_and_page([line_numbers(3, 24.1, 1, 72.3), line_numbers(40.5, 2946.45, 1, 119331.23)]), [72.3, 119331.23])

    def test_the_numbers_are_passed_by_name(self):
        # Five numbers in a row can be swapped without an error, and the amount is then quietly wrong.
        with self.assertRaises(TypeError):
            webapp.converted_line_amount(5, 14.4, 1.3499, 72.0)


def made_up_costs():
    """Costs and markups a pricing reference can hold; 105 of the 302 pairs land on exactly half a cent."""
    pick = random.Random(391)
    pairs = [(1.15, 1.3), (5.35, 0.5)]
    for _ in range(150):
        pairs.append(((2 * pick.randrange(1, 5000) + 1) / 100, pick.choice((0.5, 1.1, 1.3, 1.5, 1.7, 2.5))))
        pairs.append((pick.randrange(1, 500000) / 100, pick.randrange(100, 400) / 100))
    return pairs


def saved_reference(pairs):
    return webapp.normalize_pricing_reference_payload({
        "id": "synthetic-half-cents", "label": "Synthetic half cents", "currency": "SGD", "items": [
            fixtures.with_required_pricing_metadata({
                "id": f"panel-{index}", "section": "Structures", "description": f"Synthetic panel number {index}",
                "unit_hint": "nos", "internal_cost": cost, "markup_multiplier": markup,
            }) for index, (cost, markup) in enumerate(pairs)]})


def generator_rows(catalog):
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "pricing-catalog.json"
        path.write_text(json.dumps(catalog), encoding="utf-8")
        return generator.extract_price_rows(path)


def prices(items):
    return {item["id"]: item.get("sale_unit_price") for item in items}


class ReferencePriceTest(unittest.TestCase):
    def test_a_price_from_cost_and_markup_is_the_one_on_paper_everywhere(self):
        pairs = made_up_costs()
        paper = {f"panel-{index}": on_paper(*pair) for index, pair in enumerate(pairs)}
        reference = saved_reference(pairs)
        self.assertEqual(prices(reference["items"]), paper)
        catalog = webapp.pricing_reference_catalog_payload(reference)
        self.assertEqual({row.pricing_id: row.sale_unit_price for row in generator_rows(catalog)}, paper)
        # Items without a stored price: the server and the Excel writer each work it out.
        for item in reference["items"]:
            del item["sale_unit_price"]
        self.assertEqual(prices(webapp.pricing_reference_catalog_payload(reference)["items"]), paper)
        self.assertEqual({row.pricing_id: row.sale_unit_price for row in generator_rows(reference)}, paper)

    def quoted_line(self, cost, markup, stored):
        """Five of an item whose reference was saved earlier at `stored`, as the server prices it and the Excel writer reads it."""
        reference = saved_reference([(cost, markup)])
        reference["items"][0]["sale_unit_price"] = stored
        catalog = webapp.pricing_reference_catalog_payload(reference)
        self.assertEqual(prices(catalog["items"]), {"panel-0": stored})
        digest = webapp.projected_catalog_digest(catalog)
        self.assertEqual(webapp.pricing_reference_catalog_digest(catalog), digest)
        [item] = catalog["items"]
        trusted = {"id": reference["id"], "source": "company", "currency": "SGD", "digest": digest}
        row = {"section": item["section"], "quantity": 5, "unit": "nos", "description": item["description"],
               "pricing_keyword": item["id"], "price_mode": "Priced"}
        row["pricing_authority"] = webapp.build_pricing_authority(
            "catalog", row, price=webapp.pricing_reference_sale_unit_price(item), catalog_item=item,
            reference_authority={"id": trusted["id"], "source": "company", "detail": {"digest_sha256": digest, "currency": "SGD"}})
        self.assertEqual(row["pricing_authority"]["price"], stored)
        [line] = generator.prepare_lines({"currency": "SGD", "_pricing_authority_enforced": True, "line_items": [row]},
                                         generator_rows(catalog), False, trusted_pricing_reference=trusted)
        return line

    def test_a_reference_saved_a_cent_low_keeps_its_price_and_still_gives_its_excel(self):
        # Not a new behaviour: it fails when the Excel writer works 1.50 out for itself and refuses the line saved at 1.49.
        line = self.quoted_line(1.15, 1.3, 1.49)
        self.assertEqual((line.match_status, line.amount), ("matched", 7.45))

    def test_a_price_stored_by_an_earlier_rounding_rule_gives_its_excel(self):
        # References saved between June and September 2026 hold Python's own rounding: 2.67, where 5.35 x 0.5 is 2.68.
        line = self.quoted_line(5.35, 0.5, 2.67)
        self.assertEqual((line.match_status, line.amount), ("matched", 13.35))

    def test_only_a_saved_change_works_a_references_prices_out_again(self):
        existing = saved_reference([(1.15, 1.3), (10, 1.5)])
        for item, stored in zip(existing["items"], (1.49, 15.0)):
            item["sale_unit_price"] = stored
        self.assertTrue(webapp.pricing_reference_payload_matches_existing_pack(existing, existing))
        changed = {**existing, "items": [existing["items"][0], {**existing["items"][1], "internal_cost": 12}]}
        self.assertFalse(webapp.pricing_reference_payload_matches_existing_pack(changed, existing))
        self.assertEqual(prices(webapp.normalize_pricing_reference_payload(changed)["items"]), {"panel-0": 1.5, "panel-1": 18.0})


if __name__ == "__main__":
    unittest.main()
