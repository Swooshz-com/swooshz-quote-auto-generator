"""The rows a Confirm sends, and the row Re leaves behind (#445): a line whose row was deleted in Output and that changed
since gets a row again, and a line of a copy that Re changed goes on waiting for its catalogue price. Also the group a copy
shows a line in, the prices Reset Draft on a copy asks for, and what staff read when a request that may have saved the quote
got no answer. The page's own functions on made-up quotes (tests/confirm_rows_harness.cjs): no browser, server or paid AI."""
import copy
import json
import subprocess
import unittest

from tests import test_webapp as existing
from webapp import server as webapp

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


def priced(line_id, variant="catalog", words="nos. synthetic stool", price=6, **fields):
    """A row as the server gives it, with this kind of price."""
    said = {"source_basis_line_id": line_id, "section": "Floors", "description": words, "unit": "nos", "pricing_keyword": ITEM["id"]}
    said.update({name: value for name, value in fields.items() if name in said})
    given = {"catalog": {"price": price, "currency": "SGD", "catalog_source": "company", "catalog_item_id": ITEM["id"], "catalog_digest": REFERENCE["digest_sha256"],
                         "catalog_section": "Floors", "catalog_description": ITEM["description"], "catalog_unit": "nos"},
             "manual": {"price": price, "currency": "SGD"}, "included": {"price": 0, "currency": "SGD"}}.get(variant, {})
    return {**said, "quantity": 4, "price_mode": "Included" if variant == "included" else "Priced", "status": "matched",
            "catalog_description": ITEM["description"], "pricing_reference_description": ITEM["description"], "catalog_unit_price": 6,
            **({"unit_price_override": price} if variant in ("catalog", "manual") else {}), "pricing_basis_currency": "SGD", "pricing_reference_source": "company",
            "pricing_reference_id": "synthetic", "pricing_basis_digest": REFERENCE["digest_sha256"],
            "pricing_authority": {"schema": "swooshz.pricing-authority.v1", "version": 1, "variant": variant, "context": said, **given}, **fields}


def quote(lines, rows, analysed=None, **fields):
    """A quote with these lines and Output rows. Its analysis gave the stool for each line, at its price."""
    analysed = analysed or lines
    return {"basisConfirmed": True, "quoteBasisSections": [{"id": "floors", "title": "Floors", "lines": lines}], "outputRows": rows, "lineItems": rows,
            "originalOutputRows": [priced(each["id"]) for each in analysed],
            "originalAnalysisSnapshot": {"quote_basis_sections": [{"id": "floors", "title": "Floors", "lines": analysed}],
                                         "line_items": [priced(each["id"]) for each in analysed],
                                         "pricing_analysis_seal": {"reference": {"id": "synthetic", "source": "company", "currency": "SGD", "digest": REFERENCE["digest_sha256"]}}},
            **fields}


class ConfirmRowsTest(unittest.TestCase):
    maxDiff = None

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

    def test_a_line_whose_words_hold_tags_is_read_once_everywhere(self):
        """The first tag of its words decides the line and the rest are its words (#334): on the card, in its count, for Confirm, in
        Output and on the server. Read again, the next tag would decide: a ticked line lost its row, one left out got a row."""
        decision = {"Include": "Include", "Exclude": "Exclude", "Extra": "Custom", "Custom": "Custom", "Confirm": "Confirm", "Note": "Confirm"}
        tags = [*decision, *map(str.upper, decision)]
        cases = [("", "")] + [(first, "") for first in tags] + [(first, f"{second}: ") for first in tags for second in tags]
        cases += [(first, f"{first}: {second}: ") for first in tags for second in tags]
        given, expected = [], []
        for own, accepted in (("Include", False), ("Exclude", False), ("Confirm", False), ("Custom", True)):
            for first, rest in cases:
                words = f"{rest}socket"
                given.append({"id": "row-1", "tag": own, "text": f"{first}: {words}" if first else words, "quantity": 2, "unit": "nos", "custom_confirmed": accepted})
                tag = decision[first.capitalize()] if first else own
                rows = ["row-1"] if tag == "Include" or (tag == "Custom" and accepted) else []
                expected.append({"shown": [[tag, words]], "card_count": len(rows), "count": len(rows), "rows": rows, "made": rows, "missing": rows,
                                 "waits": int(tag == "Confirm" or (tag == "Custom" and not accepted))})
        server = webapp.BASIS_CONFIRMATION
        for saved, page, wanted in zip(given, self.page(read=given)["read"], expected, strict=True):
            with self.subTest(tag=saved["tag"], words=saved["text"]):
                self.assertEqual(page, wanted)
                read = server.lines({"quoteBasisSections": [{"id": "floors", "title": "Floors", "lines": [saved]}]})
                self.assertEqual(([[each["tag"], each["text"]] for each in read], sum(map(server.line_is_undecided, read))), (wanted["shown"], wanted["waits"]))

    def pressed(self, lines, rows=(), beside=()):
        """Each line after X and after the tick, each on the line's own button and on its block's: (line, press, what is left)."""
        presses = [{"line": line, "tag": tag, "block": block, "rows": list(rows), "beside": list(beside)} for line in lines for tag in ("Exclude", "Include") for block in (False, True)]
        return [(press["line"], press["tag"], result) for press, result in zip(presses, self.page(presses=presses)["presses"], strict=True)]

    def test_x_and_the_tick_decide_a_line_whose_words_start_with_a_tag(self):
        """A tag in the words decides what is shown and billed, so a press takes it off (#334 row 93), and the whole quote is saved: the
        smaller save sends no words, and the line would be back as it was after a reload."""
        plain = ("Include: rubber mat", "Exclude: rubber mat", "Confirm: rubber mat", "Note: rubber mat", "include : rubber mat", "Include: Confirm: rubber mat")
        sized = ("Include: 12 sqm rubber mat", "12 sqm Include: rubber mat", "Include: 12 sqm Exclude: rubber mat")
        for line, tag, after in self.pressed([{"id": "row-1", "tag": own, "text": words} for words in plain + sized for own in ("Include", "Exclude", "Confirm")]):
            with self.subTest(line=line, press=tag):
                wanted = {"tag": tag, "text": "rubber mat", **({"quantity": 12, "unit": "sqm"} if line["text"] in sized else {})}
                self.assertEqual([{key: shown.get(key) for key in wanted} for shown in after["shown"]], [wanted])
                self.assertEqual(after["kept"], [{"quoteGenerated": False}])
                # As the server reads the saved line.
                [read] = webapp.BASIS_CONFIRMATION.lines({"quoteBasisSections": [{"id": "floors", "title": "Floors", "lines": [after["stored"]]}]})
                self.assertEqual({key: str(read.get(key)) for key in wanted}, {key: str(value) for key, value in wanted.items()})

    def test_a_block_press_reaches_a_line_whose_size_is_in_its_words(self):
        mat = {"id": "row-1", "tag": "Exclude", "text": "12 sqm Include: rubber mat", "pricing_keyword": ITEM["id"]}
        for _line, tag, after in self.pressed([mat], [priced("row-1", words="rubber mat", quantity=12, unit="sqm")]):
            with self.subTest(press=tag):
                self.assertEqual([(line["tag"], line["text"], line["quantity"]) for line in after["shown"]], [(tag, "rubber mat", 12)])

    def test_a_tick_asks_for_the_old_price_again_only_of_a_line_shown_as_left_out(self):
        """The first tag in the words says how the line is shown, not the line's own tag or a later one."""
        for words, own, left_out in (("Exclude: rubber mat", "Include", True), ("Include: rubber mat", "Exclude", False), ("Include: Exclude: rubber mat", "Include", False),
                                     ("Exclude: Include: rubber mat", "Include", True), ("rubber mat", "Exclude", True)):
            line = {"id": "row-1", "tag": own, "text": words, "quantity": 4, "unit": "nos", "pricing_keyword": ITEM["id"]}
            for _line, tag, after in self.pressed([line], [priced("row-1", words="rubber mat")]):
                with self.subTest(words=words, own=own, press=tag):
                    self.assertEqual(after["priceAgain"], left_out and tag == "Include")

    def test_a_block_press_passes_over_a_booth_size_the_block_does_not_show(self):
        booth = {"id": "row-2", "tag": "Include", "text": "Include: Booth size: 6m x 3m"}
        for _line, tag, after in self.pressed([{"id": "row-1", "tag": "Confirm", "text": "Include: rubber mat"}], beside=[booth]):
            with self.subTest(press=tag):
                self.assertEqual((after["stored"]["tag"], after["beside"]), (tag, [booth]))

    def test_a_press_keeps_every_word_of_a_line_that_reads_as_two(self):
        for line, tag, after in self.pressed([{"id": "row-1", "tag": "Exclude", "text": "Include: rubber mat; Note: laid by the client"}]):
            with self.subTest(press=tag):
                self.assertEqual(after["stored"]["text"], line["text"])

    def test_a_press_changes_only_the_tag_of_a_line_whose_words_start_with_none(self):
        words = ("rubber mat", "12 sqm rubber mat", "Included: 2 chairs", "Include the side panel", "Extra large counter", "Counter, include: 2 shelves", "TV (note: by client)",
                 "Opening hours 9:00 to 18:00", "White door; Note:", "Custom made: arch", "Size: 3m x 2m", "Note 2 keys")
        lines = [{"id": "row-1", "tag": own, "text": text, **size} for text in words for own in ("Include", "Exclude", "Confirm") for size in ({}, {"quantity": 2, "unit": "nos"})]
        for line, tag, after in self.pressed(lines):
            with self.subTest(line=line, press=tag, block=after["group"]):
                # A block's X also notes its block, so that the block's tick finds the line again (#209 row 122).
                noted = {"block_x": after["group"]} if after["group"] and tag == "Exclude" else {}
                self.assertEqual(after["stored"], line if line["tag"] == tag else {**line, "tag": tag, "custom_confirmed": False, **noted})
                self.assertEqual(after["kept"], [] if line["tag"] == tag else [{"quoteGenerated": False, "lineDecisions": ["row-1"]}])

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

    def test_a_line_without_a_row_is_in_the_same_group_on_a_copy_as_on_the_quote(self):
        lines = [line("row-1"), line("row-2")]
        catalogue = priced("row-2")
        in_lots = [{**lines[0], "unit": "lot"}, lines[1]]
        deleted, typed_unit = [["delete", "row-1"]], priced("row-1", "historical", unit="lot")
        cases = {
            # Its row deleted in Output of both: the line goes by what the analysis gave it.
            "at its price": ({"draft": quote(lines, [priced("row-1"), catalogue]), "does": deleted}, "Matched"),
            "price typed": ({"draft": quote(lines, [priced("row-1", "manual", price=99), catalogue]), "does": deleted}, "Matched"),
            "Included": ({"draft": quote(lines, [priced("row-1", "included"), catalogue]), "does": deleted}, "Matched"),
            "unit typed": ({"draft": quote(lines, [typed_unit, catalogue]), "does": deleted}, "Matched"),
            # Its row deleted, then its unit changed on Quote Basis, then copied.
            "unit changed after": ({"draft": quote(in_lots, [catalogue], analysed=lines, basisConfirmed=False)}, "Review"),
            # Its row is still there: the line goes by the row, before the copy is made and after.
            "unit typed, row kept": ({"draft": quote(lines, [typed_unit, catalogue])}, "Review"),
            "unit typed, row kept, Confirm open": ({"draft": quote(lines, [typed_unit, catalogue], basisConfirmed=False)}, "Review"),
            "unit typed after the copy": ({"draft": quote(lines, [priced("row-1"), catalogue]), "does": [["unit", ["row-1", "lot"]]]}, "Review"),
            "unit typed after Reset Draft on Output": ({"draft": quote(lines, [priced("row-1"), catalogue]), "does": [["resetOutput"], ["unit", ["row-1", "lot"]]]}, "Review"),
            # Reset Draft on Quote Basis puts the line back with its analysis' row.
            "put back": ({"draft": quote(lines, [priced("row-1", "manual", price=99), catalogue]), "does": [*deleted, ["resetBasis"]]}, "Matched"),
        }
        found = dict(zip(cases, self.page(copies=[case for case, _ in cases.values()])["copies"]))
        # A Reset Draft on Quote Basis also gives the standard service rows; only this quote's own lines count here.
        self.assertEqual({name: [{key: groups.get(key) for key in ("row-1", "row-2")} for groups in both] for name, both in found.items()},
                         {name: [{"row-1": group, "row-2": "Matched"}] * 2 for name, (_, group) in cases.items()})

    def test_reset_draft_on_output_moves_no_line_of_a_copy_that_waits_for_its_next_confirm(self):
        """Priced copy, one line X'd, Reset Draft on Output: the copy's lines stay where the quote's are (Reset Draft clears
        only the page it is on, INT-SQAG-202612260001)."""
        lines = [line("row-1"), line("row-2"), line("row-3")]
        draft = quote(lines, [priced(each["id"]) for each in lines])
        before, after = self.page(copies=[{"draft": draft, "does": does} for does in ([["exclude", "row-3"]], [["exclude", "row-3"], ["resetOutput"]])])["copies"]
        self.assertEqual(before[0]["row-1"], "Matched")
        self.assertEqual([before[1], *after], [before[0]] * 3)

    def test_a_reset_draft_on_output_the_server_refuses_or_never_answers_moves_no_line_of_a_copy(self):
        """Nor on a copy already confirmed. Pressed again, it gives every price."""
        lines = [line("row-1"), line("row-2"), line("row-3")]
        rows = [priced(each["id"]) for each in lines]
        draft, waits = quote(lines, rows), [["exclude", "row-3"]]
        for name, first in (("confirmed", []), ("waits for Confirm", waits)):
            for answer in ("refused", "lost"):
                with self.subTest(name, answer=answer):
                    before, after = self.page(copies=[{"draft": draft, "does": does} for does in (first, [*first, ["resetOutput", answer]])])["copies"]
                    self.assertEqual((before[1]["row-1"], before[1]["row-2"]), ("Matched", "Matched"))
                    self.assertEqual(after[1], before[1])
        given = [["row-1", "catalog", ITEM["id"], ITEM["description"], 6], ["row-2", "catalog", ITEM["id"], ITEM["description"], 6]]
        copies = [{"draft": quote(lines[:2], rows[:2], basisConfirmed=confirmed), "copied": True, "answers": answers} for confirmed in (True, False) for answers in (["refused"], ["refused", "given"])]
        self.assertEqual([[row[1] for row in found] if index % 2 == 0 else found for index, found in enumerate(self.page(resets=copies)["resets"])],
                         [["historical", "historical"], given] * 2)

    def test_a_line_keeps_its_group_on_a_copy_whatever_happens_to_it_there(self):
        """Each case needs its own part of what a copy notes of a line (copiedCatalogueMatches)."""
        lines = [line("row-1"), line("row-2")]
        rows = [priced("row-1"), priced("row-2")]
        typed = [priced("row-1", "manual", price=99), rows[1]]
        reworded = [{**lines[0], "text": "nos. synthetic stool, white"}, lines[1]]
        linked = [{**lines[0], "source_line_item_id": "row-9"}, lines[1]]
        own_id = quote(linked, [priced("row-9", "manual", price=99), rows[1]])
        own_id["originalAnalysisSnapshot"]["line_items"] = own_id["originalOutputRows"] = [priced("row-9"), rows[1]]
        cases = {
            "a copy of a copy": {"draft": quote(lines, rows, basisConfirmed=False), "times": 2},
            "a copy of a copy, its row deleted": {"draft": quote(lines, typed, basisConfirmed=False), "times": 2, "does": [["delete", "row-1"]]},
            "other details before the copy and after": {"draft": quote(reworded, rows, analysed=lines, basisConfirmed=False), "does": [["reword", ["row-1", "nos. synthetic stool, black"]]]},
            "X'd and ticked, its row under the line's second id": {"draft": own_id, "does": [["delete", "row-9"], ["tag", ["row-1", "Exclude"]], ["tag", ["row-1", "Include"]]]},
        }
        found = dict(zip(cases, self.page(copies=list(cases.values()))["copies"]))
        self.assertEqual(found, {name: [{"row-1": "Matched", "row-2": "Matched"}] * 2 for name in cases})

    def test_a_copy_of_a_copy_still_knows_what_the_analysis_gave_a_line_that_is_another_item_now(self):
        lines = [line("row-1")]
        table = {**ITEM, "id": "table", "description": "nos. synthetic table"}
        turned = [line("row-1", table["description"], pricing_keyword=table["id"], catalog_description=table["description"], pricing_reference_description=table["description"])]
        draft = quote(turned, [priced("row-1", words=table["description"], pricing_keyword=table["id"])], analysed=lines, basisConfirmed=False)
        draft["outputRows"][0]["pricing_authority"].update(catalog_item_id=table["id"], catalog_description=table["description"])
        # The first copy, confirmed: its analysis rows hold no price, only its note says that the stool had one.
        [noted] = self.page(sources=[quote(lines, [priced("row-1")])])["notes"][0]
        draft["originalAnalysisSnapshot"].update(line_items=[priced("row-1", "historical", pricing_keyword="", catalog_description="")],
                                                 copied_matches=[{"source_basis_line_id": "row-1", "analysed": noted["analysed"]}])
        groups = self.page(reference={**REFERENCE, "items": [ITEM, table]}, copies=[{"draft": draft, "does": does} for does in ([], [["resetBasis"]])])["copies"]
        self.assertEqual([[one["row-1"] for one in both] for both in groups], [["Matched"] * 2] * 2)

    def test_a_row_deleted_after_the_copys_own_confirm_leaves_its_line_matched_at_todays_list_price(self):
        """The list has another price for the item than when the source was analysed: the copy has today's."""
        lines, rows = [line("row-1"), line("row-2")], [priced("row-1"), priced("row-2")]
        draft = quote(lines, rows, basisConfirmed=False)
        draft["originalAnalysisSnapshot"]["line_items"] = [priced("row-1", price=5), priced("row-2", price=5)]
        [[_, now]] = self.page(copies=[{"draft": draft, "does": [["confirm", rows], ["delete", "row-1"]]}])["copies"]
        self.assertEqual(now, {"row-1": "Matched", "row-2": "Matched"})

    def test_reset_draft_on_a_copy_gives_no_list_price_to_a_row_that_held_none(self):
        """A typed price, Included and a row that asked for its price at the last Confirm stay so, as on the quote."""
        lines = [line("row-1"), line("row-2"), line("row-3"), line("row-4"), line("row-5", "Synthetic arch", pricing_keyword="")]
        no_item = {"pricing_keyword": "", "catalog_description": "", "pricing_reference_description": ""}
        # Its line was given an item only after the last Confirm.
        typed = priced("row-2", "manual", price=80, **no_item)
        included = {**priced("row-3", "historical", **no_item), "price_mode": "Included", "display_price": "Included"}
        rows = [priced("row-1"), typed, included, priced("row-4", "historical", unit="lot"), priced("row-5", "historical", "Synthetic arch", **no_item)]
        found = self.page(resets=[{"draft": quote(lines, rows, originalOutputRows=rows), "copied": copied} for copied in (False, True)])["resets"]
        self.assertEqual(found[1], found[0])
        self.assertEqual([(row[0], row[1], row[4]) for row in found[1]], [("row-1", "catalog", 6), ("row-2", "manual", 80), ("row-3", "historical", None), ("row-4", "historical", None), ("row-5", "historical", None)])

    def test_a_copy_an_earlier_release_made_still_goes_by_its_one_note(self):
        lines = [line("row-1")]
        [[_, now]] = self.page(copies=[{"draft": quote(lines, [], basisConfirmed=False)}])["copies"]
        self.assertEqual(now, {"row-1": "Matched"})
        copied = quote(lines, [priced("row-1", "historical", pricing_keyword="")], basisConfirmed=False)
        copied["originalAnalysisSnapshot"]["line_items"] = [priced("row-1", "historical", pricing_keyword="", catalog_description="")]
        notes = self.page(sources=[quote(lines, [priced("row-1")])])["notes"][0]
        for name, kept in {"both notes": notes, "one note": [{key: note[key] for key in ("source_basis_line_id", "match")} for note in notes]}.items():
            copied["originalAnalysisSnapshot"]["copied_matches"] = kept
            for does in ([["delete", "row-1"]], [["confirm", [priced("row-1", "manual", price=99)]], ["delete", "row-1"]]):
                self.assertEqual(self.page(copies=[{"draft": copied, "does": does}])["copies"][0], [{"row-1": "Matched"}] * 2, (name, does))

    def test_reset_draft_on_a_copy_gives_every_catalogue_row_its_price_as_on_the_quote(self):
        lines = [line("row-1"), line("row-2"), line("row-3", "Synthetic arch", pricing_keyword="", catalog_description="", pricing_reference_description="")]
        arch = priced("row-3", "manual", "Synthetic arch", 80, pricing_keyword="", catalog_description="", pricing_reference_description="")
        shown = [priced("row-1", "historical", unit="lot"), priced("row-2"), arch]
        draft = quote(lines, shown, originalOutputRows=[priced("row-1"), priced("row-2"), arch])  # the first was given in lots since
        # Also while the copy's Quote Basis waits for Confirm again: staff type nothing (INT-SQAG-202612250025).
        found = self.page(resets=[{"draft": draft}, {"draft": draft, "copied": True}, {"draft": {**draft, "basisConfirmed": False}, "copied": True}])["resets"]
        given = [["row-1", "catalog", ITEM["id"], ITEM["description"], 6], ["row-2", "catalog", ITEM["id"], ITEM["description"], 6]]
        self.assertEqual(found, [[*given, ["row-3", "manual", "", "", 80]]] * 3)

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
        self.assertEqual({name: answer["empty"] for name, answer in zip(cases, found)}, {name: empty for name, (_, empty) in cases.items()})

    def test_a_long_quote_does_not_compare_every_row_with_every_line(self):
        """Confirm held the page: 200 lines compared a row's group 20,100 times (#445)."""
        lines = [line(f"row-{number}", f"nos. synthetic stool {number}", quantity=number) for number in range(1, 201)]
        rows = [row(each["id"], words=each["text"]) for each in reversed(lines)]
        found, = self.page(aligned=[{"sections": [{"id": "floors", "title": "Floors", "lines": lines}], "rows": rows}])["aligned"]
        self.assertEqual([(row_id, quantity) for row_id, quantity, _ in found["kept"]], [(each["id"], each["quantity"]) for each in lines])
        self.assertLess(found["compared"], 5 * len(lines))

    def test_confirm_asks_no_price_again_for_a_row_that_stays_deleted(self):
        """Its price asked again would be a change to a finished quote that staff left as it is (#250)."""
        lines, rows = [line("row-1"), line("row-2")], [priced("row-1"), priced("row-2")]
        quote = {"lines": lines, "now": lines, "confirmed": rows, "rows": rows[1:]}
        older = copy.deepcopy(rows[0])
        older["pricing_authority"]["catalog_digest"] = "sha256:" + "0" * 64
        cases = {
            "deleted": (quote, ["row-1"]), "not deleted": ({**quote, "rows": rows}, []), "never confirmed": ({**quote, "confirmed": rows[1:]}, []),
            "its line changed since": ({**quote, "now": [{**lines[0], "quantity": 9}, lines[1]]}, []),
            "its line ticked again": ({**quote, "again": ["row-1"]}, []),
            "its price from an older pricing reference": ({**quote, "confirmed": [older, rows[1]]}, []),
            "its price lost since": ({**quote, "confirmed": [priced("row-1", "historical"), rows[1]]}, []),
            "never a catalogue row": ({**quote, "confirmed": [priced("row-1", "manual", pricing_keyword=""), rows[1]]}, ["row-1"]),
        }
        found = self.page(emptied=[case for case, _ in cases.values()])["emptied"]
        self.assertEqual({name: answer["settled"] for name, answer in zip(cases, found)}, {name: settled for name, (_, settled) in cases.items()})


if __name__ == "__main__":
    unittest.main()
