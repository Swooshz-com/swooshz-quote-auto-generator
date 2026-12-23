"""Half a cent rounds up, as on paper (#390): the same in the server, on the page and in the quote file, tax included.

A quote saved while amounts were still multiplied as binary numbers keeps its own line amounts: the owned-quote tests in
test_webapp.py hold the server to that, and the browser check `half-cents` (scripts/e2e-quote-flow.mjs) follows one such
quote from the screen to both files.
"""
from fractions import Fraction
import json
import random
import subprocess
import unittest

from scripts import generate_quote as generator
from tests import test_webapp as fixtures
from webapp import quote_engine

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


class HalfCentTest(unittest.TestCase):
    def page_amounts(self, asked):
        result = subprocess.run([fixtures.require_node(self), "-e", PAGE_AMOUNTS], input=json.dumps(asked), text=True,
                                capture_output=True, cwd=fixtures.ROOT, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr[:2000])
        return json.loads(result.stdout)

    def test_the_server_the_page_and_paper_agree_on_every_amount(self):
        pairs = made_up_amounts()
        paper = [on_paper(*pair) for pair in pairs]
        self.assertEqual([quote_engine.row_basis_amount(*pair) for pair in pairs], paper)
        self.assertEqual([quote_engine.row_quote_amount(*pair) for pair in pairs], paper)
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


if __name__ == "__main__":
    unittest.main()
