"""A quote in the currency of its pricing reference always has an exchange rate of 1, on the page and on the server, also
when it was saved with another one, and a rate typed for another currency stays (#260). Any other currency waits for a rate
staff type (#443 row 23, #209 row 63). Synthetic data, no network."""
import copy
import json
import subprocess
import unittest

from tests import test_webapp as fixtures

webapp = fixtures.webapp
LIVES = ("NEW_UNINITIALISED", "EXISTING", "RECOVERED")
WAITS = ("", None, 0, [])  # no rate yet, so no total either
OWN = "This quote is in SGD, the currency of its pricing reference, so its exchange rate is 1."
CHOOSE_FIRST = OWN + " For another currency, choose the currency first, then type its rate."
SAVED_WITH = OWN + " It was saved with 1.35."
FILES = " The files made before (Excel) may still have the prices at 1.35"
AT_1 = "This quote is in USD at an exchange rate of 1: SGD 100 is charged as USD 100."
STEPS = " If that is wrong, type the rate on the Customer step, press Next, then press Confirm Quotation Basis on the Quote Basis step and make the Excel again."
ASKED = AT_1 + STEPS
AT_CONFIRM = f"Check the exchange rate. {ASKED} If 1 is right, press Confirm Quotation Basis again. Code: NEEDS_INPUT."
OLD = {"currency": "USD", "rate": 1, "prices": "ref-sgd"}  # as the page put 1 in the box, with no record of a typed rate
CHECK = "Check the quote's commercial details first."
UNUSED = "{} custom currency needs its three letters, such as JPY. Type them, or choose a currency from the list. This quote is still in SGD."
GONE = "The pricing reference picked on Customer is no longer there{} Code: PRICING_REFERENCE_UNAVAILABLE."
GONE_KEEPS = GONE.format(", so the quote stays with the one it had. Pick another there if it should not.")
GONE_OWED = GONE.format(". Pick another one.")


class OwnCurrencyRateOnThePageTest(unittest.TestCase):
    """The page's own code. Every quote has one line of 36 sqm at 14.40: 518.40 at a rate of 1, 699.84 at 1.35."""

    def walks(self, cases):
        done = subprocess.run([fixtures.require_node(self), "tests/exchange_rate_page_harness.cjs"], input=json.dumps(cases), text=True,
                              encoding="utf-8", capture_output=True, timeout=60, cwd=fixtures.ROOT)
        self.assertEqual(done.returncode, 0, done.stderr[-3000:])
        return json.loads(done.stdout)

    def assert_each_life(self, currency, walk, expected):
        """The same steps on a new, a saved and a recovered quote; expected is (box, rate used, total, messages) after each."""
        cases = {life: {"life": life, "currency": currency, "walk": walk} for life in LIVES}
        for life, seen in self.walks(cases).items():
            with self.subTest(life=life):
                self.assertEqual([(step["box"], step["rate"], step["total"], step["said"]) for step in seen], expected)

    def test_back_in_the_references_currency_the_rate_is_1_and_the_typed_one_waits_for_its_own(self):
        self.assert_each_life("SGD", [["currency", "USD"], ["rate", "1.35"], ["currency", "SGD"], ["currency", "USD"], ["custom", " sgd "]], [
            WAITS, ("1.35", 1.35, 699.84, []), ("1", 1, 518.4, []), ("1.35", 1.35, 699.84, []), ("1", 1, 518.4, [])])

    def test_a_rate_typed_in_the_references_currency_does_not_count_and_staff_are_told(self):
        self.assert_each_life("SGD", [["rate", "1.35"], ["currency", "USD"]], [("1", 1, 518.4, [CHOOSE_FIRST]), WAITS])

    def test_each_currency_keeps_the_rate_typed_for_it_also_after_a_refresh(self):
        def step(kind, value, rate, total):
            return [kind, value], (str(rate), rate, total, [])

        # 518.40 x 1.35 = 699.84, x 3 = 1,555.20.
        usd, aud, sgd = (1.35, 699.84), (3, 1555.2), (1, 518.4)
        steps = [(["currency", "USD"], WAITS), step("rate", "1.35", *usd), step("currency", "SGD", *sgd), (["currency", "AUD"], WAITS), step("rate", "3", *aud),
                 step("currency", "SGD", *sgd), step("currency", "USD", *usd), step("currency", "SGD", *sgd), step("currency", "AUD", *aud),
                 # Straight from one to the other, and with a refresh of the tab in between.
                 step("currency", "USD", *usd), step("currency", "AUD", *aud), step("currency", "SGD", *sgd), step("refresh", None, *sgd), step("currency", "USD", *usd),
                 step("rate", "1.4", 1.4, 725.76), step("refresh", None, 1.4, 725.76), step("currency", "SGD", *sgd), step("currency", "USD", 1.4, 725.76)]
        self.assert_each_life("SGD", [walk for walk, _ in steps], [expected for _, expected in steps])

    def test_a_kept_rate_is_for_the_prices_and_the_quote_it_was_typed_for(self):
        def walk(*steps):
            return {"life": "NEW_UNINITIALISED", "currency": "SGD", "walk": [["currency", "USD"], ["rate", "1.35"], *steps]}

        seen = self.walks({
            "in the reference's own currency": walk(["reference", "ref-aud"], ["reference", "ref-usd"]),
            "other prices": walk(["currency", "SGD"], ["reference", "ref-aud"], ["currency", "USD"]),
            "other prices in the same currency": walk(["currency", "SGD"], ["reference", "ref-sgd-other"], ["currency", "USD"]),
            "another quote": walk(["currency", "SGD"], ["open", {"currency": "SGD", "rate": 1}], ["currency", "USD"]),
        })
        rates = {name: [(step["box"], step["rate"]) for step in steps[2:]] for name, steps in seen.items()}
        self.assertEqual(rates, {
            "in the reference's own currency": [("", None), ("1", 1)],
            "other prices": [("1", 1), ("", None), ("", None)],
            "other prices in the same currency": [("1", 1), ("1", 1), ("1.35", 1.35)],
            "another quote": [("1", 1), ("1", 1), ("", None)],
        })

    def test_an_emptied_rate_is_still_empty_after_a_refresh_and_next_waits(self):
        walk = [["currency", "USD"], ["rate", "1.35"], ["rate", ""], ["refresh", None], ["refresh", None], ["rate", "1"]]
        for life, seen in self.walks({life: {"life": life, "currency": "SGD", "walk": walk} for life in LIVES}).items():
            with self.subTest(life=life):
                self.assertEqual([(step["currency"], step["box"], step["rate"], step["next"]) for step in seen[2:]], [("USD", "", None, True)] * 3 + [("USD", "1", 1, False)])

    def test_reset_draft_and_load_on_quote_company_leave_currency_rate_and_tax(self):
        """They are Customer's. A quote at USD, 0.74 and 8% went out in SGD at the pricing reference's tax, without a word."""
        for step in ("companyReset", "loadEmptyProfile"):
            walk = [["currency", "USD"], ["rate", "0.74"], ["tax", "8"], [step, None]]
            for life, seen in self.walks({life: {"life": life, "currency": "SGD", "walk": walk} for life in LIVES}).items():
                with self.subTest(step, life=life):
                    # 518.40 x 0.74 = 383.616.
                    self.assertEqual({key: seen[-1][key] for key in ("currency", "rate", "tax", "total", "said")}, {"currency": "USD", "rate": 0.74, "tax": "8", "total": 383.62, "said": []})

    def test_reset_draft_on_quote_company_takes_the_old_cheque_payee_with_it(self):
        """No box shows it: an early release saved it with the company's other texts."""
        for life, seen in self.walks(self.opened(["companyReset", None], currency="SGD", rate=1, payee="Synthetic Payee")).items():
            with self.subTest(life=life):
                self.assertEqual([step.get("payee") for step in seen], ["Synthetic Payee", None])

    def test_a_new_quote_takes_nothing_over_from_the_one_before(self):
        walk = [["currency", "USD"], ["rate", "0.74"], ["tax", "8"], ["currency", "AUD"], ["rate", "3"], ["startAgain", None], ["currency", "USD"], ["currency", "AUD"]]
        for life, seen in self.walks({life: {"life": life, "currency": "SGD", "walk": walk} for life in LIVES}).items():
            with self.subTest(life=life):
                self.assertEqual([(step["currency"], step["rate"], step["tax"]) for step in seen[5:]], [("SGD", 1, "0"), ("USD", None, "0"), ("AUD", None, "0")])  # no pricing reference yet, so no tax

    def test_the_first_page_starts_at_the_defaults_whatever_the_browser_puts_in_the_boxes(self):
        """The page has no tax of its own in the box, and a browser can fill the boxes again as they were."""
        cases = {name: {"life": "NEW_UNINITIALISED", "currency": "SGD", "walk": [["firstPage", boxes]]}
                 for name, boxes in {"empty": {"quoteTaxRate": ""}, "filled": {"quoteCurrency": "USD", "quoteExchangeRate": "0.74", "quoteTaxRate": "8"}}.items()}
        self.assertEqual({name: [(step["currency"], step["box"], step["tax"]) for step in seen] for name, seen in self.walks(cases).items()}, {name: [("SGD", "1", "0")] for name in cases})

    def test_the_tax_box_says_the_tax_that_counts(self):
        # The total is held at 0 to 100, so the box is too: 518.40 with 100% on it is 1,036.80.
        steps = [("101", "100", 1036.8), ("-1", "0", 518.4), ("7.5", "7.5", 557.28), ("0", "0", 518.4), ("100", "100", 1036.8)]
        for life, seen in self.walks({life: {"life": life, "currency": "SGD", "walk": [["tax", typed] for typed, _, _ in steps] + [["tax", ""]]} for life in LIVES}).items():
            with self.subTest(life=life):
                self.assertEqual([(step["tax"], step["taxed"]) for step in seen[:-1]], [(shown, taxed) for _, shown, taxed in steps])
                # Emptied: a new quote counts its pricing reference's own tax; any other asks for one ("Review required").
                self.assertEqual(seen[-1]["tax"], "9" if life == "NEW_UNINITIALISED" else "")

    def test_the_tax_box_is_left_alone_while_staff_type(self):
        for life, seen in self.walks({life: {"life": life, "currency": "SGD", "walk": [["taxTyping", "101"]]} for life in LIVES}).items():
            with self.subTest(life=life):
                self.assertEqual(seen[-1]["tax"], "101")

    @staticmethod
    def kept(currency, price, first="In Output,"):
        return (f'The currency is still {currency}, as a price was typed in {currency} for "Synthetic carpet" ({currency} {price}). {first} press Use reference price or '
                "Included for this row. Then choose the currency, and type the price in it where the row needs one. Code: NEEDS_INPUT.")

    def assert_said(self, walk, last, expected):
        """The last steps' currency, what was said, the open message and whether the Excel is still current, for each life of a quote."""
        for life, seen in self.walks({life: {"life": life, "currency": "SGD", "walk": walk} for life in LIVES}).items():
            with self.subTest(life=life):
                self.assertEqual([(step["currency"], step["said"], step["window"], step["excel"]) for step in seen[-last:]], expected)

    def test_a_currency_refused_for_a_typed_price_says_so_at_every_choice_and_changes_nothing(self):
        """A choice in the list is two events: the message set at the first was gone at the second, which also put the Excel out of date."""
        words = self.kept("SGD", "20.00")
        refused, closed = ("SGD", [words], words, True), ("SGD", [], "", True)
        self.assert_said([["typed", 20], ["currency", "USD"], ["currency", "USD"], ["closeMessage", None], ["currency", "USD"], ["closeMessage", None], ["currency", "EUR"], ["currency", "__CUSTOM__"]],
                         7, [refused, refused, closed, refused, closed, refused, refused])

    def test_a_custom_currency_stays_when_another_is_refused(self):
        words = self.kept("JPY", "20.00")
        self.assert_said([["custom", "jpy"], ["rate", "110"], ["typed", 20], ["excelMade", None], ["currency", "SGD"], ["custom", "eur"], ["custom", "e"]], 3, [("JPY", [words], words, True)] * 3)

    def test_custom_and_back_to_the_quotes_own_currency_changes_nothing(self):
        self.assert_said([["currency", "__CUSTOM__"], ["currency", "SGD"]], 1, [("SGD", [], "", True)])

    def test_the_message_goes_once_a_currency_is_taken_or_another_quote_is_opened(self):
        words = self.kept("SGD", "20.00")
        self.assert_said([["typed", 20], ["currency", "USD"], ["includedLine", None], ["currency", "USD"]], 2, [("SGD", [], words, True), ("USD", [], "", False)])
        self.assert_said([["typed", 20], ["currency", "USD"], ["open", {"currency": "SGD", "rate": 1, "prices": "ref-sgd"}]], 1, [("SGD", [], "", True)])

    def test_while_output_is_closed_the_message_says_to_confirm_first(self):
        words = self.kept("SGD", "20.00", "Confirm the quotation basis first. Then, in Output,")
        self.assert_said([["typed", 20], ["analysedAgain", None], ["currency", "USD"]], 1, [("SGD", [words], words, False)])

    def test_the_message_goes_with_a_new_analysis(self):
        """It names a line and a price that the analysis may have written anew, and Output is closed until the next Confirm."""
        self.assert_said([["typed", 20], ["currency", "USD"], ["analysedAgain", None]], 1, [("SGD", [], "", False)])

    def test_one_foreign_currency_after_another_asks_for_its_own_rate(self):
        """#209 row 63: USD at 1.35, then THB, left THB at 1.35."""
        self.assert_each_life("SGD", [["currency", "USD"], ["rate", "1.35"], ["currency", "THB"], ["refresh", None], ["custom", "JPY"], ["rate", "1"], ["currency", "USD"], ["custom", "JPY"]], [
            WAITS, ("1.35", 1.35, 699.84, []), WAITS, WAITS, WAITS, ("1", 1, 518.4, []), ("1.35", 1.35, 699.84, []), ("1", 1, 518.4, [])])

    def test_a_saved_rate_comes_back_in_its_currency(self):
        for life, seen in self.walks(self.opened(["currency", "EUR"], ["currency", "USD"], ["reopen", None], currency="USD", rate=1.35, prices="ref-sgd")).items():
            with self.subTest(life=life):
                self.assertEqual([step["box"] for step in seen], ["1.35", "", "1.35", "1.35"])

    def test_a_picked_reference_has_its_own_rate_and_the_quote_counts_with_its_own_until_next(self):
        """A quote in USD at 1.35. A pricing reference in AUD is picked and 0.9 typed for it: (box, rate the quote has, whether Next waits)."""
        usd, waits, picked, taken = ("1.35", 1.35, False), ("", 1.35, True), ("0.9", 1.35, False), ("0.9", 0.9, False)
        aud = [["pick", "ref-aud"], ["rate", "0.9"]]
        for name, steps, expected in (
            ("taken", [["take", None]], [taken]),
            ("put back", [["pick", "ref-sgd"], ["take", None], ["pick", "ref-aud"]], [usd, usd, picked]),
            ("left for the Dashboard", [["dashboard", None]], [usd]),
            ("another in the quote's currency", [["pick", "ref-usd"], ["take", None]], [("1", 1.35, False), ("1", 1, False)]),
            ("left before Next", [["reopen", None]], [usd]),
            ("refreshed before Next", [["refresh", None], ["take", None]], [picked, taken]),
            ("gone to another currency meanwhile", [["moved", ["ref-aud", "EUR"]], ["rate", "1.1"], ["take", None]], [waits, ("1.1", 1.35, False), ("1.1", 1.1, False)]),
        ):
            for life, seen in self.walks({life: {"life": life, "currency": "SGD", "walk": [["currency", "USD"], ["rate", "1.35"], *aud, *steps]} for life in LIVES}).items():
                with self.subTest(name, life=life):
                    self.assertEqual([(step["box"], step["rate"], step["next"]) for step in seen[1:]], [usd, waits, picked, *expected])
                    self.assertEqual([text for step in seen for text in step["said"] if text != CHECK], [])

    def test_a_picked_reference_that_was_deleted_goes_and_staff_are_told_each_time(self):
        """Deleted in Settings, here or by another admin: the quote keeps its own, with its rate."""
        usd = [["currency", "USD"], ["rate", "1.35"]]
        for name, steps in (
            ("read again", [["pick", "ref-aud"], ["deleted", "ref-aud"]]),
            ("one after another", [["pick", "ref-aud"], ["deleted", "ref-aud"], ["closeMessage", None], ["pick", "ref-usd"], ["deleted", "ref-usd"]]),
            ("after a refresh", [["pick", "ref-aud"], ["refresh", "ref-aud"]]),
        ):
            for life, seen in self.walks({life: {"life": life, "currency": "SGD", "walk": [*usd, *steps]} for life in LIVES}).items():
                with self.subTest(name, life=life):
                    self.assertEqual({key: seen[-1][key] for key in ("list", "box", "rate", "said", "window")},
                                     {"list": "ref-sgd", "box": "1.35", "rate": 1.35, "said": [GONE_KEEPS], "window": GONE_KEEPS})

        for life, seen in self.walks({life: {"life": life, "currency": "SGD", "walk": [["pick", "ref-aud"], ["deleted", "ref-aud"], ["open", {"currency": "SGD", "rate": 1, "prices": "ref-sgd"}]]} for life in LIVES}).items():
            with self.subTest("another quote opened", life=life):
                self.assertEqual([step["window"] for step in seen[1:]], [GONE_KEEPS, ""])

    def test_a_picked_reference_that_was_deleted_while_a_choice_is_owed_asks_for_another(self):
        """The quote has none to stay with. After a refresh only the older review was said, nothing of the pick."""
        for name, steps in (("read again", [["deleted", "ref-aud"]]), ("after a refresh", [["refresh", "ref-aud"]])):
            for life, seen in self.walks(self.opened(["wentTo", "EUR"], ["pick", "ref-aud"], *steps, currency="USD", rate=1.35, prices="ref-sgd")).items():
                with self.subTest(name, life=life):
                    self.assertEqual((seen[2]["list"], seen[-1]["list"], seen[-1]["window"]), ("ref-aud", "", GONE_OWED))

    def test_a_picked_reference_stays_while_the_list_could_not_be_read(self):
        for life, seen in self.walks(self.opened(["pick", "ref-aud"], ["notRead", None], currency="USD", rate=1.35, prices="ref-sgd")).items():
            with self.subTest(life=life):
                self.assertEqual((seen[-1]["list"], [text for step in seen for text in step["said"] if "no longer there" in text]), ("ref-aud", []))

    def assert_asked_for(self, walk, currency):
        """The box ends empty for this currency, no rate counts, and Next waits."""
        for life, seen in self.walks({life: {"life": life, "currency": "SGD", "walk": walk} for life in LIVES}).items():
            with self.subTest(life=life):
                self.assertEqual((seen[-1]["currency"], seen[-1]["box"], seen[-1]["rate"], seen[-1]["next"]), (currency, "", None, True))

    def test_reset_draft_puts_no_1_in_the_box_for_another_currency_than_the_prices(self):
        """The quote's pricing reference went to AUD, so Reset Draft goes to AUD while the prices are still in SGD."""
        self.assert_asked_for([["open", {"currency": "SGD", "rate": 1, "prices": "ref-sgd"}], ["wentTo", "AUD"], ["customerReset", None], ["pick", "ref-sgd-other"], ["take", None], ["currency", "AUD"]], "AUD")

    def test_a_refresh_does_not_take_the_box_for_other_prices(self):
        """The 1 of SGD prices in SGD, after the quote's pricing reference went to USD. Nor does opening the quote again."""
        for again in (["refresh", {}], ["refresh", {"unread": True}], ["reopen", {"changed": True}]):
            with self.subTest(again=again):
                self.assert_asked_for([["currency", "USD"], ["wentTo", "USD"], ["currency", "SGD"], again, ["pick", "ref-sgd"], ["take", None]], "SGD")

    def test_a_quote_saved_by_a_page_that_did_not_keep_the_currencies_of_its_rate_opens_as_before(self):
        """Its rate counts for the two currencies it has when it is opened. A 1 is asked about, as in the quotes of the page before."""
        for step, options in (("refresh", {}), ("reopen", {"changed": True})):
            walk = [["currency", "USD"], ["wentTo", "USD"], ["currency", "SGD"], [step, {**options, "without": "exchangeRateIsFor"}], ["pick", "ref-sgd"], ["take", None]]
            for life, seen in self.walks({life: {"life": life, "currency": "SGD", "walk": walk} for life in LIVES}).items():
                with self.subTest(step, life=life):
                    self.assertEqual((seen[-1]["currency"], seen[-1]["box"], seen[-1]["rate"], seen[-1]["asks"]), ("SGD", "1", 1, True))

    def test_a_rate_stays_beside_a_deleted_pricing_reference_and_is_not_for_the_next_one(self):
        """The quote kept no record of its prices, so with the pricing reference goes what currency they are in."""
        for again in ([], [["refresh", "ref-sgd"]]):
            walk = [["deleted", "ref-sgd"], *again, ["pick", "ref-aud"], ["take", None]]
            for life, seen in self.walks(self.opened(*walk, currency="USD", rate=1.35)).items():
                with self.subTest(refresh=bool(again), life=life):
                    self.assertEqual([step["box"] for step in seen], ["1.35"] * (len(walk) - 1) + [""] * 2)

    def test_an_old_quote_opened_before_the_pricing_references_are_read_keeps_its_rate(self):
        for rate in (1, 1.35):
            again = ["reopen", {"unread": True, "without": "exchangeRateIsFor"}]
            for life, seen in self.walks(self.opened(again, currency="USD", rate=rate)).items():
                with self.subTest(rate=rate, life=life):
                    self.assertEqual((seen[-1]["box"], seen[-1]["rate"]), (str(rate), rate))

    def test_a_refresh_keeps_the_rates_of_the_quote_and_of_the_picked_reference_apart(self):
        steps = [["pick", "ref-aud"], ["rate", "22"], ["refresh", None], ["pick", "ref-sgd"]]
        for life, seen in self.walks(self.opened(*steps, currency="USD", rate=1.35)).items():
            with self.subTest(life=life):
                self.assertEqual([(step["box"], step["rate"]) for step in seen[-3:]], [("22", 1.35), ("22", 1.35), ("1.35", 1.35)])

    def test_the_1_of_a_reference_that_went_to_the_quotes_currency_is_not_the_rate_of_the_prices_before(self):
        """The quote kept no record of its prices. Opened again it is in its reference's currency, and 1.35 was typed for the SGD prices."""
        for again in ("refresh", "reopen"):
            steps = [[again, {"moved": "USD"}], ["pick", "ref-sgd-other"], ["take", None], ["currency", "USD"]]
            for life, seen in self.walks(self.opened(*steps, currency="USD", rate=1.35)).items():
                with self.subTest(again=again, life=life):
                    self.assertEqual([(step["currency"], step["box"], step["rate"]) for step in (seen[1], seen[-1])], [("USD", "1", 1), ("USD", "1.35", 1.35)])

    def test_reset_draft_puts_no_1_in_the_box_of_a_quote_whose_prices_nobody_knows(self):
        steps = [["customerReset", None], ["currency", "USD"], ["currency", "SGD"], ["pick", "ref-aud"], ["take", None]]
        for life, seen in self.walks(self.opened(["deleted", "ref-sgd"], *steps, currency="SGD", rate=1)).items():
            with self.subTest(life=life):
                self.assertEqual((seen[-1]["currency"], seen[-1]["box"], seen[-1]["rate"], seen[-1]["next"]), ("SGD", "", None, True))

    def test_a_1_from_before_the_first_pricing_reference_is_not_a_rate(self):
        """The box starts at 1. Staff chose USD and SGD again, and then a pricing reference in AUD."""
        for refresh in ([], [["refresh", None]]):
            with self.subTest(refresh=bool(refresh)):
                self.assert_asked_for([["startAgain", None], ["currency", "USD"], ["currency", "SGD"], *refresh, ["pick", "ref-aud"], ["take", None]], "SGD")

    def test_reset_draft_on_customer_drops_the_picked_reference(self):
        """It cleared the currency and the rate, and Next then took the picked one all the same."""
        for life, seen in self.walks({life: {"life": life, "currency": "SGD", "walk": [["pick", "ref-aud"], ["currency", "USD"], ["rate", "0.9"], ["customerReset", None], ["take", None]]} for life in LIVES}).items():
            with self.subTest(life=life):
                self.assertEqual([(step["list"], step["currency"], step["box"], step["rate"]) for step in seen], [
                    ("ref-aud", "SGD", "1", 1), ("ref-aud", "USD", "", None), ("ref-aud", "USD", "0.9", None), *[("ref-sgd", "SGD", "1", 1)] * 2])

    def test_a_reference_picked_for_a_quote_whose_currency_nobody_chose_needs_no_rate(self):
        """The quote goes to its currency with Next, so nobody is asked for a rate that is 1 by then."""
        for life, seen in self.walks({life: {"life": life, "currency": "SGD", "walk": [["pick", "ref-usd"], ["take", None], ["currency", "SGD"]]} for life in LIVES}).items():
            with self.subTest(life=life):
                self.assertEqual([(step["currency"], step["box"], step["rate"], step["next"]) for step in seen], [("SGD", "1", 1, False), ("USD", "1", 1, False), ("SGD", "", None, True)])

    def test_a_currency_chosen_beside_a_picked_reference_is_never_saved_at_a_rate_nobody_typed(self):
        """A finished quote went to THB at 1 in the background, with a picked reference's box empty or full: nobody typed that 1.
        Without a rate the server refuses the save, so the saved quote stays as it was, and staff read what to do."""
        rate_first = "Quote could not be saved. Enter an exchange rate above 0 on the Customer step. Code: NEEDS_INPUT."
        next_first = ("Quote could not be saved. The exchange rate on the Customer step is for the pricing reference picked there. Press Next there to use that one, "
                      "or choose this quote's own pricing reference again and enter its rate. Code: NEEDS_INPUT.")
        walk = [["currency", "THB"], ["notSaved", None], ["pick", "ref-aud"], ["notSaved", None], ["rate", "22"], ["notSaved", None], ["pick", "ref-sgd"], ["notSaved", None], ["pick", "ref-aud"], ["take", None]]
        for life, seen in self.walks({life: {"life": life, "currency": "SGD", "walk": walk} for life in LIVES}).items():
            with self.subTest(life=life):
                self.assertEqual([(step["box"], step["rate"], step["next"]) for step in seen], [
                    *[("", None, True)] * 4, *[("22", None, False)] * 2, *[("", None, True)] * 2, ("22", None, False), ("22", 22, False)])
                self.assertEqual([step["sent"] for step in seen if "sent" in step], [rate_first, next_first, next_first, rate_first])

    def test_a_refresh_beside_a_picked_reference_puts_no_1_in_the_box(self):
        for steps in ([], [["rate", "22"]]):
            for life, seen in self.walks({life: {"life": life, "currency": "SGD", "walk": [["currency", "THB"], ["pick", "ref-aud"], *steps, ["refresh", None], ["pick", "ref-sgd"]]} for life in LIVES}).items():
                with self.subTest(typed=bool(steps), life=life):
                    self.assertEqual((seen[-1]["currency"], seen[-1]["box"], seen[-1]["rate"], seen[-1]["next"]), ("THB", "", None, True))

    def test_a_rate_typed_for_a_picked_reference_is_never_saved_as_the_quotes_own(self):
        """A quote in USD at 1.5, 0.22 typed for a picked reference and no Next: it went out at 0.22."""
        for name, steps in (("put back", [["pick", "ref-sgd"]]), ("opened again", [["reopen", None]])):
            for life, seen in self.walks(self.opened(["pick", "ref-aud"], ["rate", "0.22"], *steps, currency="USD", rate=1.5, prices="ref-sgd")).items():
                with self.subTest(name, life=life):
                    self.assertEqual([(step["box"], step["rate"], step["total"]) for step in seen], [("1.5", 1.5, 777.6), ("", 1.5, 777.6), ("0.22", 1.5, 777.6), ("1.5", 1.5, 777.6)])

    def test_a_rate_typed_for_a_picked_reference_leaves_the_quotes_files_current(self):
        for life, seen in self.walks({life: {"life": life, "currency": "SGD", "walk": [["currency", "USD"], ["rate", "1.35"], ["excelMade", None], ["pick", "ref-aud"], ["rate", "0.9"]]} for life in LIVES}).items():
            with self.subTest(life=life):
                self.assertEqual([step["excel"] for step in seen[2:]], [True] * 3)

    def test_a_rate_typed_beside_an_unfinished_custom_currency_is_not_the_one_of_the_quotes_currency(self):
        """THB at 25; Custom, 12 and 30 typed; THB again. The box said 30 and the opened quote 25."""
        thb = ("25", 25, 12960)
        for name, steps, expected in (
            ("chosen again", [["currency", "THB"], ["reopen", None]], [thb, thb]),
            ("refreshed", [["refresh", None]], [thb]),
            ("left with it", [["keepOpen", None], ["reopen", None]], [thb, thb]),
            ("finished", [["custom", "JPY"], ["currency", "THB"]], [("", None, 0), thb]),
        ):
            for life, seen in self.walks(self.opened(["custom", "12"], ["rate", "30"], *steps, currency="THB", rate=25, prices="ref-sgd")).items():
                with self.subTest(name, life=life):
                    self.assertEqual([(step["box"], step["rate"], step["total"]) for step in seen], [thb, ("", 25, 12960), ("30", 25, 12960), *expected])
                    self.assertFalse(seen[1]["next"], "a rate is asked for before the currency has its letters")

    def test_an_unfinished_custom_currency_holds_a_press_but_nothing_typed_in_another_box(self):
        """Each letter typed elsewhere took the cursor to the currency list, and was not saved."""
        walk = [["custom", "12"], ["client", "Synthetic Exhibitions"], ["leave", None], ["custom", "JPY"], ["rate", "1"], ["leave", None]]
        for life, seen in self.walks({life: {"life": life, "currency": "SGD", "walk": walk} for life in LIVES}).items():
            with self.subTest(life=life):
                self.assertEqual([seen[step]["sent"] for step in (1, 2, 5)], [
                    {"saved": ["Synthetic Exhibitions"] * 2}, {"left": False, "bubble": UNUSED.format('Currency "12" is not used: a')}, {"left": True, "bubble": ""}])
                self.assertEqual([step["said"] for step in seen], [[]] * 6)

    def test_next_says_why_a_custom_currency_is_not_used_each_time(self):
        """In the message window, also after its X, and it goes once the currency has its letters."""
        for text, start in (("12", 'Currency "12" is not used: a'), ("JP", 'Currency "JP" is not used: a'), ("", "A")):
            why = f"This step is blocked. {UNUSED.format(start)} Code: NEEDS_INPUT."
            walk = [["custom", text], ["next", None], ["closeMessage", None], ["next", None]]
            for life, seen in self.walks({life: {"life": life, "currency": "SGD", "walk": walk} for life in LIVES}).items():
                with self.subTest(text, life=life):
                    self.assertEqual([(step["window"], step["currency"]) for step in seen], [("", "SGD"), (why, "SGD"), ("", "SGD"), (why, "SGD")])

    def test_a_quote_saved_at_a_rate_of_1_nobody_typed_says_so(self):
        """When it is opened and after each refresh, and so does its copy."""
        for name, saved, said in (
            ("saved before", OLD, [ASKED]),
            ("opened for reading", {**OLD, "viewOnly": True}, [AT_1]),
            ("in SGD, its prices in USD", {"currency": "SGD", "rate": 1, "prices": "ref-usd", "own": "USD"}, ["This quote is in SGD at an exchange rate of 1: USD 100 is charged as SGD 100." + STEPS]),
            ("1 is right", {**OLD, "meant": ["SGD USD"]}, []),
            ("1 is right for another currency", {**OLD, "meant": ["SGD EUR"]}, [ASKED]),
            ("another rate", {**OLD, "rate": 1.35}, []),
            ("the reference's own currency", {"currency": "SGD", "rate": 1, "prices": "ref-sgd"}, []),
            ("saved without a currency", {"currency": "", "rate": 1, "prices": "ref-sgd"}, []),
            ("its pricing reference is gone: the page asks for one first", {**OLD, "gone": True}, []),
            ("nobody knows what its prices are in", {"currency": "USD", "rate": 1, "gone": True}, []),
        ):
            for life, seen in self.walks(self.opened(["refresh", None], **saved)).items():
                with self.subTest(name, life=life):
                    self.assertEqual([step["said"] for step in seen], [said, said])
            # Duplicate leaves staff on the Dashboard; the copy says it when they open it.
            own, saved = saved.get("own", "SGD"), {key: value for key, value in saved.items() if key != "own"}
            for life, seen in self.walks({life: {"life": life, "currency": own, "walk": [["duplicate", saved], ["reopen", None]]} for life in LIVES}).items():
                with self.subTest(name + ", duplicated", life=life):
                    self.assertEqual([[text for text in step["said"] if "exchange rate of 1" in text] for step in seen], [[], [ASKED] if name == "opened for reading" else said])

    def test_next_asks_for_the_rate_when_it_reads_that_the_reference_went_to_another_currency(self):
        """Not that the quote could not be saved: staff have a box to fill in, and what they typed to check."""
        for life, seen in self.walks({life: {"life": life, "currency": "SGD", "walk": [["currency", "GBP"], ["rate", "0.58"], ["nextReads", "EUR"]]} for life in LIVES}).items():
            with self.subTest(life=life):
                self.assertEqual((seen[2]["box"], seen[2]["sent"], seen[2]["window"]),
                    ("", {"notSaved": ""}, "This step is blocked. Check the quote's commercial details first. Complete Customer details: Exchange rate above 0. Code: NEEDS_INPUT."))

    def test_a_new_quote_without_a_pricing_reference_says_nothing_of_the_rate(self):
        """Its rate is 1, and nobody knows yet what its prices will be in."""
        seen = self.walks({"new": {"life": "NEW_UNINITIALISED", "currency": "SGD", "walk": [["noReference", None], ["refresh", None]]}})["new"]
        self.assertEqual([(step["box"], step["window"]) for step in seen], [("1", "")] * 2)

    def test_a_1_staff_typed_is_not_asked_about_again(self):
        """Not on the quote as it is opened, refreshed or confirmed, nor after another currency in between."""
        cases = self.opened(["rate", "1"], ["confirm", {}], ["reopen", None], ["refresh", None], ["currency", "SGD"], ["reopen", None], ["currency", "USD"], ["rate", "1.35"], ["rate", "1"], ["reopen", None], ["confirm", {}], **OLD)
        for life, seen in self.walks(cases).items():
            with self.subTest(life=life):
                self.assertEqual([(step["currency"], step["box"], step["said"]) for step in seen], [
                    ("USD", "1", [ASKED]), *[("USD", "1", [])] * 4, *[("SGD", "1", [])] * 2, ("USD", "", []), ("USD", "1.35", []), *[("USD", "1", [])] * 3])
                self.assertEqual([seen[step]["sent"]["went"] for step in (2, -1)], [True, True])

    def test_a_1_typed_for_a_picked_reference_is_meant_for_that_one_only(self):
        """The quote's own 1 is still asked about, until Next takes the picked one. Then Confirm only asks about the typed price."""
        cases = self.opened(["pick", "ref-aud"], ["typedRate", "1"], ["confirm", {}], ["take", None], ["confirm", {}], ["confirm", {}], **OLD)
        for life, seen in self.walks(cases).items():
            with self.subTest(life=life):
                self.assertEqual((seen[2]["sent"]["meant"], seen[3]["window"], seen[6]["sent"]["went"]), (["AUD USD"], AT_CONFIRM, True))

    def test_only_a_whole_1_typed_for_another_currency_is_kept_as_meant(self):
        walk = [["typedRate", "1"], ["custom", "12"], ["typedRate", "1"], ["currency", "USD"], ["typedRate", "1.35"], ["typedRate", "1"], ["typedRate", "0.75"]]
        for life, seen in self.walks({life: {"life": life, "currency": "SGD", "walk": walk} for life in LIVES}).items():
            with self.subTest(life=life):
                self.assertEqual([step["sent"].get("meant") for step in seen if "sent" in step], [None, None, None, ["SGD USD"], None])

    def test_confirm_asks_once_about_a_rate_of_1_nobody_typed(self):
        """The next press goes on, and nobody is asked about that quote again. Another quote in the same tab is."""
        cases = self.opened(["confirm", {}], ["confirm", {}], ["reopen", None], ["confirm", {}], ["open", OLD], ["confirm", {}], ["open", OLD], ["confirm", {}], ["rate", "1.35"], ["confirm", {}], **OLD)
        for life, seen in self.walks(cases).items():
            with self.subTest(life=life):
                self.assertEqual([(step["sent"], step["window"]) for step in seen if "sent" in step], [
                    ({"went": went, "running": went}, "" if went else AT_CONFIRM) for went in (False, True, True, False, False, True)])
                self.assertEqual([step["said"] for step in seen if "sent" not in step], [[ASKED], [], [ASKED], [ASKED], []])

    def test_the_second_press_of_a_double_click_is_not_the_answer(self):
        """It said for good that 1 is right, before anybody could read the question. Nor is a key held down."""
        presses = [{"after": after} for after in (5000, 150, 900, 900, 1000)]
        for life, seen in self.walks(self.opened(*[["confirm", press] for press in presses], **OLD)).items():
            with self.subTest(life=life):
                self.assertEqual([(step["sent"]["went"], step["window"]) for step in seen[1:]], [*[(False, AT_CONFIRM)] * 4, (True, "")])

    def test_a_double_click_on_a_page_that_is_slow_to_answer_is_not_the_answer(self):
        """The page gets to the second press seconds later, or still has to show the question then. What counts is when staff pressed."""
        presses = [{"late": 1500}, {"after": 150, "late": 4000, "draws": 3000}, {"after": 6000}, {"after": 5000}]
        for life, seen in self.walks(self.opened(*[["confirm", press] for press in presses], **OLD)).items():
            with self.subTest(life=life):
                self.assertEqual([(step["sent"]["went"], step["window"]) for step in seen[1:]], [(False, AT_CONFIRM)] * 3 + [(True, "")])

    def test_a_press_without_a_time_of_the_pages_clock_still_answers(self):
        """None, zero, or a date's: it counts from when the page got to it, so nobody is asked for ever."""
        for time in (None, 0, "soon", 1798502179000):
            presses = [{"time": time}, {"after": 150, "time": time}, {"after": 1500, "time": time}]
            for life, seen in self.walks(self.opened(*[["confirm", press] for press in presses], **OLD)).items():
                with self.subTest(time=time, life=life):
                    self.assertEqual([step["sent"]["went"] for step in seen[1:]], [False, False, True])

    def test_a_confirm_taken_up_again_after_a_refresh_asks_only_what_nobody_answered(self):
        """One pressed in the page of the version before asks, and leaves nothing running; one staff answered goes on."""
        resume = ["confirm", {"resume": True}]
        for name, steps, went in (("not asked yet", [resume], False), ("answered", [["confirm", {}], ["confirm", {}], ["refresh", None], resume], True)):
            for life, seen in self.walks(self.opened(*steps, **OLD)).items():
                with self.subTest(name, life=life):
                    self.assertEqual((seen[-1]["sent"], seen[-1]["window"]), ({"went": went, "running": went}, "" if went else AT_CONFIRM))

    def test_a_reference_that_went_to_another_currency_asks_for_its_rate(self):
        """An admin changed its currency from SGD, or from the quote's own USD, to EUR. The quote stays in USD: staff chose that."""
        for own, rate in (("SGD", 1.35), ("USD", 1)):
            cases = self.opened(["wentTo", "EUR"], ["pick", "ref-" + own.lower()], ["rate", "1.1"], ["take", None], own=own, currency="USD", rate=rate, prices="ref-" + own.lower())
            for life, seen in self.walks(cases).items():
                with self.subTest(own=own, life=life):
                    self.assertEqual([(step["box"], step["rate"]) for step in seen], [(str(rate), rate), (str(rate), rate), ("", rate), ("1.1", rate), ("1.1", 1.1)])
        for life, seen in self.walks(self.opened(["changedReference", "EUR"], currency="USD", rate=1.35, prices="ref-sgd")).items():
            with self.subTest("no rate typed yet", life=life):
                self.assertEqual((seen[-1]["box"], seen[-1]["rate"], seen[-1]["recorded"]), ("", None, "intentional_empty"))

    def test_a_quote_whose_currency_nobody_chose_goes_with_its_reference_to_another_currency(self):
        """Both at a rate of 1, so nothing waits for a rate, and the record the quote keeps of itself holds one."""
        for life, seen in self.walks(self.opened(["changedReference", "EUR"], ["reopen", None], currency="SGD", rate=1, prices="ref-sgd", currencyTyped=False)).items():
            with self.subTest(life=life):
                self.assertEqual([(step["currency"], step["box"], step["rate"], step["next"], step["recorded"]) for step in seen], [("SGD", "1", 1, False, "captured"), *[("EUR", "1", 1, False, "captured")] * 2])

    def test_a_rate_stays_when_nobody_knows_what_the_prices_were_in(self):
        """The quote's pricing reference is gone and it kept no record of it: staff choose another and are asked to check."""
        for life, seen in self.walks(self.opened(["onlyReference", "ref-aud"], ["pick", "ref-aud"], ["take", None], currency="USD", rate=1.35, gone=True)).items():
            with self.subTest(life=life):
                self.assertEqual([(step["box"], step["said"]) for step in seen if step["box"] != "1.35" or step["said"]], [("1.35", [CHECK])])

    def opened(self, *steps, own="SGD", **saved):
        return {life: {"life": life, "currency": own, "walk": [["open", saved], *steps]} for life in LIVES}

    def test_a_quote_saved_with_another_rate_opens_at_1_and_its_old_excel_is_not_offered(self):
        for name, cases, expected in (
            ("its own currency", self.opened(currency="SGD", rate=1.35), {"box": "1", "rate": 1, "total": 518.4, "excel": False, "said": [f"{SAVED_WITH}{FILES} until you make them again."]}),
            ("opened for reading", self.opened(currency="SGD", rate=1.35, viewOnly=True), {"box": "1", "rate": 1, "total": 518.4, "excel": True, "said": [f"{SAVED_WITH}{FILES}."]}),
            ("at 1", self.opened(currency="SGD", rate=1), {"box": "1", "rate": 1, "total": 518.4, "excel": True, "said": []}),
            ("another currency", self.opened(currency="USD", rate=1.35), {"box": "1.35", "rate": 1.35, "total": 699.84, "excel": True, "said": []}),
            # 518.40 x 12000; a number field drops "12,000", so the rate was gone.
            ("a rate in thousands", self.opened(currency="IDR", rate=12000), {"box": "12000", "rate": 12000, "total": 6220800, "excel": True, "said": []}),
            # 518.40 x 0.73915 = 383.17536; at the four decimals once shown, 0.7392, it was 383.20.
            ("a rate with five decimals", self.opened(currency="USD", rate=0.73915), {"box": "0.73915", "rate": 0.73915, "total": 383.18, "excel": True, "said": []}),
        ):
            for life, seen in self.walks(cases).items():
                with self.subTest(name, life=life):
                    self.assertEqual([{key: step[key] for key in expected} for step in seen], [expected])

    def test_after_a_refresh_only_a_quote_opened_for_reading_says_it_again(self):
        # Its Excel at 1.35 stays on offer there. One opened to work on no longer offers its Excel, so nothing is left to say.
        for view_only, excel, again in ((True, True, [f"{SAVED_WITH}{FILES}."]), (False, False, [])):
            for life, seen in self.walks(self.opened(["refresh", None], ["refresh", None], currency="SGD", rate=1.35, viewOnly=view_only)).items():
                with self.subTest(view_only=view_only, life=life):
                    self.assertEqual([(step["rate"], step["total"], step["excel"], step["said"]) for step in seen[1:]], [(1, 518.4, excel, again)] * 2)

    def test_the_quotes_own_record_says_which_currency_its_prices_are_in(self):
        for name, saved, expected in (
            # The page holds the SGD list as the selected one in each.
            ("prices in USD, quote in SGD", {"currency": "SGD", "prices": "ref-usd"}, ("1.35", 1.35, [])),
            ("prices in USD, quote in USD", {"currency": "USD", "prices": "ref-usd"}, ("1", 1, [f"{SAVED_WITH}{FILES} until you make them again.".replace("SGD", "USD")])),
            ("recorded and deleted since", {"currency": "SGD", "prices": "ref-sgd", "gone": True}, ("1", 1, [f"{SAVED_WITH}{FILES} until you make them again."])),
            # Nobody knows what the prices were in, so the rate may be a real one: it stays, and the quote waits for review.
            ("deleted and never recorded", {"currency": "SGD", "gone": True}, ("1.35", 1.35, [])),
        ):
            for life, [seen] in self.walks(self.opened(rate=1.35, **saved)).items():
                with self.subTest(name, life=life):
                    self.assertEqual((seen["box"], seen["rate"], seen["said"]), expected)

    def test_a_typed_price_stays_when_the_rate_is_corrected_and_confirm_names_it_once_it_no_longer_counts(self):
        """Typed at 15.00 in SGD: 540.00 for 36 sqm, whatever the rate was. An older price has no currency of its own: 14.40."""
        named = 'This quote no longer uses the currency of the price typed in Output for "Synthetic carpet" (SGD {}), so it no longer counts. Confirm again to go on, then enter its price in Output.'
        saved = {"currency": "SGD", "rate": 1.35, "prices": "ref-sgd", "currencyTyped": False}
        for name, typed, price, total in (("names its currency", [["typed", 15]], "15.00", 540), ("older", [], "14.40", 518.4)):
            for currency, after in (("SGD", (price, total, "")), ("EUR", ("???", 0, named.format(price)))):
                walk = [*typed, ["open", saved], ["changedReference", currency]]
                for life, seen in self.walks({life: {"life": life, "currency": "SGD", "walk": walk} for life in LIVES}).items():
                    with self.subTest(name, reference_now_in=currency, life=life):
                        self.assertEqual([(step["rate"], step["price"], step["total"], step["uncounted"]) for step in seen[-2:]], [(1, price, total, ""), (1, *after)])

    def test_a_duplicate_says_that_its_rate_is_1(self):
        expected = {"SGD": (1, 518.4, [SAVED_WITH]), "USD": (1.35, 699.84, [])}
        copies = self.walks({f"{currency} {life}": {"life": life, "currency": "SGD", "walk": [["duplicate", {"currency": currency, "rate": 1.35}]]}
                             for currency in expected for life in LIVES})
        for name, [seen] in copies.items():
            with self.subTest(name):
                self.assertEqual((seen["rate"], seen["total"], [text for text in seen["said"] if "exchange rate" in text]), expected[name[:3]])


class TypedPriceSentToTheServerTest(unittest.TestCase):
    """The page's own request, answered by the server's own code. Staff type 41.50 in the quote's currency."""

    walks = OwnCurrencyRateOnThePageTest.walks

    def requests(self, currencies):
        fixture = fixtures.WebappServerTest("test_local_mutable_storage_defaults_stay_inside_repo")
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        reference = webapp.exact_pricing_reference_authority(fixtures.valid_payload())["detail"]
        self.assertEqual(reference["currency"], "SGD")
        cases = {(currency, life): {"life": life, "currency": "SGD", "reference": reference, "walk": [["currency", currency], *([] if currency == "SGD" else [["rate", "1.35"]]), ["typed", 41.5], ["asked", None]]}
                 for currency in currencies for life in LIVES}
        seen = self.walks({" ".join(name): case for name, case in cases.items()})
        for name in cases:
            sent = seen[" ".join(name)][-1]["sent"]
            self.assertEqual(sent.get("quote_currency"), name[0], "the page names another currency than its quote's")
            # A page opened before the update names the currency only in the quote it sends (#445).
            for page, request in (("this page", sent), ("a page left open", {key: value for key, value in sent.items() if key != "quote_currency"})):
                yield (*name, page), request

    def priced(self, request, **options):
        return [row["pricing_authority"] for row in webapp.price_line_items(copy.deepcopy(request), **options).line_items]

    def test_the_server_keeps_a_price_typed_in_any_currency_as_a_copy_or_a_confirm_sends_it(self):
        for name, request in self.requests(("SGD", "USD", "EUR")):
            for keep_rows, step in ((True, "a copy"), (False, "a confirm")):
                with self.subTest(name, step=step):
                    self.assertEqual([(one["variant"], one.get("price"), one.get("price_currency")) for one in self.priced(request, keep_rows=keep_rows)],
                                     [("manual", 41.5, name[0])])

    def test_a_price_typed_in_one_currency_never_counts_in_another(self):
        for name, request in self.requests(("USD",)):
            for now in ("EUR", "SGD"):
                request["quote_session"]["draft_state"]["quoteDetails"]["currency"] = now
                if "quote_currency" in request:
                    request["quote_currency"] = now
                for keep_rows in (True, False):
                    with self.subTest(name, quote_now_in=now, keep_rows=keep_rows):
                        self.assertEqual([(one["variant"] in ("none", "historical"), one.get("price")) for one in self.priced(request, keep_rows=keep_rows)], [(True, None)])

    def test_a_request_that_names_no_currency_anywhere_is_answered_as_before(self):
        """Without a quote it is in its price list's currency; a quote that lost its currency waits for staff to check it."""
        for request, currency in (({"pricing_reference": {"currency": "USD"}}, "USD"), ({"pricing_reference": {}}, webapp.DEFAULT_CURRENCY_LABEL)):
            self.assertEqual(webapp.quote_currency_from_payload(request), currency)
        for name, request in self.requests(("USD",)):
            request.pop("quote_currency", None)
            for lost in ("", None):
                request["quote_session"]["draft_state"]["quoteDetails"]["currency"] = lost
                with self.subTest(name, lost=lost):
                    self.assertEqual((webapp.quote_currency_from_payload(request), webapp.quote_commercial_state(request)["review_required"]), ("", True))


class OwnCurrencyRateOnTheServerTest(unittest.TestCase):
    """3 sqm at 14.40 are 43.20, and 47.09 with GST. At a rate of 1.35 they were 58.32 and 63.57."""

    def setUp(self):
        self.fixture = fixtures.WebappServerTest("test_local_mutable_storage_defaults_stay_inside_repo")
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def saved(self, currency, rate, amount, **more):
        return self.fixture.owned_quote_currency_pricing_payload(price=14.4, basis=43.2, approved=amount, currency=currency, exchange_rate=rate, tagged=False, **more)

    def test_a_saved_quote_is_priced_filed_and_shown_at_1(self):
        for currency, rate, amount, expected in (("SGD", 1.35, 58.32, (1, 43.2, 47.09)), ("SGD", 1, 43.2, (1, 43.2, 47.09)), ("USD", 1.35, 58.32, (1.35, 58.32, 63.57))):
            for variant in ("catalog", "manual"):
                for override in (True, False):
                    with self.subTest(currency=currency, rate=rate, variant=variant, override=override):
                        payload = self.saved(currency, rate, amount, variant=variant, override=override)
                        as_sent = copy.deepcopy(payload)
                        self.assertEqual((webapp.quote_commercial_review_preflight(payload), webapp.validate_generation_payload(payload)), (None, []))
                        brief = webapp.payload_to_brief(payload)
                        self.assertEqual((brief["exchange_rate"], brief["line_items"][0]["approved_quote_amount"]), expected[:2])
                        card = webapp.quote_session_commercials(payload, payload["quote_session"])
                        self.assertEqual((card["exchange_rate"], card["subtotal"], card["grand_total"]), expected)
                        self.assertEqual(payload, as_sent)

    def test_an_amount_the_saved_rate_does_not_give_still_waits_for_review(self):
        for rate in (1.35, 1):
            with self.subTest(rate=rate):
                self.assertTrue(webapp.quote_commercial_state_errors(self.saved("SGD", rate, 99.99, variant="catalog", override=False)))

    def test_a_new_quote_from_a_page_left_open_is_priced_at_1(self):
        def new(currency, rate, subtotal, total, reference="SGD"):
            payload = {**fixtures.valid_payload(), "quote_currency": currency, "quote_exchange_rate": rate, "quote_session": {"commercials": {
                "currency": currency, "exchange_rate": rate, "tax_label": "GST", "tax_rate": 0.09, "subtotal": subtotal, "tax_amount": 0, "grand_total": total}}}
            payload["pricing_reference"] = {**payload["pricing_reference"], "currency": reference}
            payload["line_items"] = [{"section": "Floors", "quantity": "3", "unit": "sqm", "description": "Synthetic typed line", "pricing_keyword": "",
                                      "price_mode": "Priced", "unit_price_override": 14.4, "source_basis_line_id": "line-1"}]
            card = webapp.quote_session_commercials(payload, payload["quote_session"])
            return (webapp.normalize_line_items(copy.deepcopy(payload))[0]["approved_quote_amount"], webapp.payload_to_brief(copy.deepcopy(payload))["exchange_rate"],
                    card["exchange_rate"], card["grand_total"])

        # The page added its total up at 1.35, so none is shown until the quote is saved again.
        self.assertEqual(new("SGD", 1.35, 58.32, 63.57), (43.2, 1, 1, None))
        self.assertEqual(new(" sgd ", 1.35, 58.32, 63.57), (43.2, 1, 1, None))
        # One that names no currency is made in the reference's.
        self.assertEqual(new("", 1.35, 58.32, 63.57), (43.2, 1, 1, None))
        self.assertEqual(new("SGD", 1, 43.2, 47.09), (43.2, 1, 1, 47.09))
        self.assertEqual(new("USD", 1.35, 58.32, 63.57), (58.32, 1.35, 1.35, 63.57))
        self.assertEqual(new("SGD", 1.35, 58.32, 63.57, reference="USD"), (58.32, 1.35, 1.35, 63.57))


if __name__ == "__main__":
    unittest.main()
