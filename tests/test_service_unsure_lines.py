"""Lines a Quotation API quote must not price or pass off as settled (#446 rows 9 and 11).

A canned AI reply goes through the real analysis, draft, price and export steps of a straight-through service
request (`tests/quote_steps_support.py`); only the network call is replaced. All data is made up.
"""
import copy
import csv
import dataclasses
import json
import unittest
from pathlib import Path
from unittest import mock

from tests import quote_steps_support as sup
from tests import test_webapp as existing
from tests.gateway_test_support import FixtureHttpResponse, responses_envelope
from tests.test_api_projection import ESTIMATE_OWNED, UNRESOLVED, money_draft
from webapp import api_projection, quote_steps

s = sup.s
PLATFORM = ("platform", "Synthetic raised platform", 36, "sqm")  # Like nothing in the reference.


def canned_reply(*lines, row_fields=None, line_fields=None):
    """A whole AI reply: each line (id, words, quantity, unit) with no pricing reference row named for it."""
    return {
        "project": {"booth_width": 6, "booth_depth": 6},
        "quote_basis_sections": [{"id": "graphics", "title": "Graphics", "lines": [
            {"id": line_id, "tag": "Custom", "text": text, "confidence_pct": 90, "quantity": quantity, "unit": unit,
             "pricing_keyword": None, **(line_fields or {})} for line_id, text, quantity, unit in lines]}],
        "line_items": [
            {"section": "Graphics", "description": text, "quantity": quantity, "unit": unit, "pricing_keyword": "",
             "source_basis_line_id": line_id, "price_mode": "Priced", "display_price": None, **(row_fields or {})}
            for line_id, text, quantity, unit in lines],
        "analysis_findings": [],
    }


def bracketed_reply(words, unit, tag, keyword):
    """The platform and one line named `named`, on this tag, both its line and row naming this keyword."""
    return canned_reply(PLATFORM, ("named", words, 4, unit), row_fields={"pricing_keyword": keyword or ""},
                        line_fields={"tag": tag, "pricing_keyword": keyword})


def reply_without_ids(*lines, tag="Confirm", no_id=None, rows=False):
    """The platform and these lines (words, quantity, unit), none of them with an id; `rows`: each has a row that names no line."""
    reply = canned_reply(PLATFORM, *((f"n{number}", *line) for number, line in enumerate(lines)))
    for line in reply["quote_basis_sections"][0]["lines"][1:]:
        del line["id"]
        line.update(tag=tag, **(no_id or {}))
    for row in reply["line_items"][1:]:
        del row["source_basis_line_id"]
    if not rows:
        del reply["line_items"][1:]
    return reply


TAGS = ("Confirm", "Include", "Custom", "Exclude", None)  # What the AI may write; `None`: a line without a tag.
SIGN, BRACKETED_SIGN = "Hanging ring sign", "[ Hanging ring sign ] - Two sided"
CARPET = "Booth floor area 6m x 6m needle punch carpet"
UNKNOWN = {"pricing_keyword": "no-such-row"}  # A pricing keyword the reference does not hold.
# Lines that used to leave the estimate unsaid: id, (words, quantity, unit), line fields, row fields (None: the reply
# has no row for the line) and the price status the line ends on. Each quantity differs, so none is a likely repeat.
LEFT_OUT_LINES = (
    ("no-unit", (SIGN, 4, None), {}, None, "unresolved"),
    ("by-others", (SIGN + " by others", 5, "nos"), {}, {}, "deferred"),
    ("excluded", (SIGN + ", excluded", 6, "nos"), {}, {}, "deferred"),
    ("not-included", (SIGN + ", not included", 7, "nos"), {}, None, "deferred"),
    ("part-of-a-piece", ("m length x 2 x 3 timber beam", 4.5, "nos"), {}, {}, "unresolved"),
    ("keyword-other-words", (BRACKETED_SIGN, 8, "nos"), UNKNOWN, {**UNKNOWN, "description": SIGN}, "deferred"),
    ("row-keyword-other-words", (SIGN + ", lit", 9, "nos"), {}, {**UNKNOWN, "description": SIGN}, "deferred"),
    ("row-keyword-same-words", (SIGN, 10, "nos"), {}, UNKNOWN, "deferred"),
    ("name-then-booth-size", ("[ Raised carpet ] - Booth floor area 6m x 6m", 36, "sqm"), {}, {}, "deferred"),
    # Opening with the booth's size does not make a line the booth's own fact (rows 28 and 32). Nor is a remark with other
    # words in it one, unless the AI marks it.
    ("booth-size-then-thing", (CARPET, 37, "sqm"), {}, {}, "deferred"),
    ("booth-size-then-thing-no-row", (CARPET, 38, "sqm"), {}, None, "deferred"),
    ("booth-size-in-the-name", ("[ Floor area carpet ] - 6m x 6m needle punch", 40, "sqm"), {}, {}, "deferred"),
    ("booth-fact-not-marked", ("Booth footprint 6m x 6m, max height 4m per Messe rules", 39, "sqm"), {}, {}, "deferred"),
)


def reply_with(cases, tag):
    """The platform and these lines (as in `LEFT_OUT_LINES`), each on this tag."""
    reply = canned_reply(PLATFORM, *((line_id, *line) for line_id, line, *_ in cases))
    lines, rows = reply["quote_basis_sections"][0]["lines"], reply["line_items"]
    for line, (_, _, line_fields, _, _) in zip(lines[1:], cases, strict=True):
        line.update(tag=tag, **line_fields)
    reply["line_items"] = [rows[0], *({**row, **row_fields} for row, (_, _, _, row_fields, _)
                                      in zip(rows[1:], cases, strict=True) if row_fields is not None)]
    return reply


class ServiceUnsureLinesTest(unittest.TestCase):
    def setUp(self):
        self.world = self.enterContext(sup.composed_world())
        storage = self.world.fixture.storage
        self.reference_id = self.world.authority.pricing_reference_id
        reference = storage.pricing_reference_detail(self.reference_id, source="company")
        storage.save_pricing_reference({**reference, "items": [*reference["items"], existing.with_required_pricing_metadata({
            "id": "straight-wall", "section": "Graphics", "description": "Straight timber wall", "unit_hint": "m",
            "internal_cost": 60, "markup_multiplier": 2})]})
        self.printed = {}
        self.world.fixture.generator.side_effect = self.generator

    def generator(self, command, **kwargs):
        """The real workbook generator, keeping what it did with each row."""
        done = sup.real_generator(command, **kwargs)
        with (Path(command[command.index("--out") + 1]) / "pricing_matches.csv").open(encoding="utf-8", newline="") as stream:
            self.printed = {row["source_basis_line_id"]: row for row in csv.DictReader(stream)}
        return done

    def quote(self, reply, *, sends=1, sizes=None):
        """One straight-through request on this reply: its record and the caller's estimate money by line id. A line with
        no size makes the draft ask the AI once more (`sends`), which answers with `sizes` (words: quantity, unit)."""
        def answer(request):
            body = json.loads(request.data)
            asked = body["input"][0]["content"][0]["text"].split("Context JSON: ", 1)
            said = reply if sizes is None or not asked[0].startswith("Quantity prediction") else {"quantities": [
                {"id": line["id"], "quantity": sizes[line["text"]][0], "unit": sizes[line["text"]][1]} for line in json.loads(asked[1])["lines"]
                if line["text"] in sizes]}
            return FixtureHttpResponse(responses_envelope(body["model"], json.dumps(said)))

        self.printed = {}
        with sup.real_provider_path(self.world, answer) as opener:
            accepted = self.world.create(self.world.straight())
            self.world.runner.run_once()
        self.assertEqual(opener.sends, sends)
        record = self.world.request(accepted.request_id)
        priced = record.json("priced_json")
        rows = priced["line_items"]
        money = api_projection.estimate_money(priced["outcome"], rows, currency="SGD", tax=None)
        return record, money, {row["source_basis_line_id"]: line for row, line in zip(rows, money["lines"], strict=True)}

    def offered(self, record, *, staff=False, **changes):
        """The lines the server offers to price later for this drafted quote, its rows changed by line id."""
        payload = {**self.world.steps._payload(record), **quote_steps.confirmed_basis(record.json("basis_json")),
                   "session_id": quote_steps.deferral_session_id(record)}
        auth = self.world.fixture.auth
        if not staff:
            payload = self.world.cores.pin_price_list(payload, self.world.cores.price_list(payload, auth))
        rows = [{**row, **changes.get(row["source_basis_line_id"], {})} for row in payload["line_items"]]
        # Each row's own price record follows its words, so only the comparison with the line can refuse it.
        rows = [{**row, "pricing_authority": {**row["pricing_authority"], "context": s.pricing_authority_context(row)}}
                for row in rows]
        return {row["source_basis_line_id"] for row in s.project_deferred_pricing(payload, rows, auth, offer=True)
                if row.get("unmatched_pricing_offer")}

    def test_a_line_whose_price_must_be_worked_out_from_a_listed_row_is_to_be_discussed(self):
        # The reference lists the straight wall at 120.00 a metre and nothing for the curved one. Staff see the
        # listed row as a possible match to pick or refuse; an API quote has no one to, and dropped the line.
        for words, quantity, unit in (("Curved timber wall", 4, "m"), ("Straight timber wall, curved", 4, "m"),
                                      ("Curved timber wall", 9, "sqm")):
            with self.subTest(words=words, unit=unit):
                record, money, lines = self.quote(canned_reply(PLATFORM, ("curve", words, quantity, unit)))
                self.assertEqual(set(lines), {"platform", "curve"}, "a line left the estimate unsaid")
                self.assertEqual((lines["curve"]["price_status"], lines["curve"]["price"]), ("deferred", UNRESOLVED))
                self.assertEqual((money["totals"]["known_subtotal"], money["totals"]["total"],
                                  money["totals"]["unresolved_line_count"]), (None, None, 2))
                # The workbook prints it so, with no amount.
                self.assertEqual((self.printed["curve"]["status"], self.printed["curve"]["amount"]), ("deferred-pricing", "Price to be discussed"))
                # Staff still pick or refuse the listed row first, where the page shows it: one sold by the metre is no match for sqm.
                self.assertEqual(self.offered(record, staff=True), {"platform"} if unit == "m" else {"platform", "curve"})

    def test_every_line_of_the_basis_is_in_the_estimate(self):
        # #446 rows 23 and 25: a line with no offer got no row, so the caller's estimate left it out and counted one
        # unsettled line too few. A line whose size is known is priced later; any other stops the export. The tag the AI
        # gave decides nothing: row 32's bracketed carpet was priced later on Custom only.
        for tag in ("Custom", "Confirm", "Include"):
            record, money, lines = self.quote(reply_with(LEFT_OUT_LINES, tag))
            with self.subTest(tag=tag, check="none is missing"):
                self.assertEqual(set(lines), {"platform", *(line_id for line_id, *_ in LEFT_OUT_LINES)})
                self.assertEqual(money["totals"]["unresolved_line_count"], len(LEFT_OUT_LINES) + 1)
                self.assertEqual((money["totals"]["known_subtotal"], money["totals"]["total"]), (None, None))
                self.assertEqual(record.state, "needs_input")
            rows = {row["source_basis_line_id"]: row for row in record.json("priced_json")["line_items"]}
            for line_id, (words, quantity, unit), _, _, status in LEFT_OUT_LINES:
                with self.subTest(tag=tag, line=line_id):
                    self.assertEqual((lines[line_id]["price_status"], lines[line_id]["price"]), (status, UNRESOLVED))
                    # Its own size, never one nobody gave, and no price.
                    self.assertEqual((rows[line_id].get("quantity"), rows[line_id].get("unit")), (quantity, unit))
                    self.assertEqual(rows[line_id]["pricing_authority"]["variant"], "none")

    def test_a_line_with_no_unit_is_null_to_the_caller_and_named_by_the_export_check(self):
        record, _, _ = self.quote(reply_with(LEFT_OUT_LINES[:1], "Custom"))
        priced, auth = record.json("priced_json"), self.world.fixture.auth
        row = priced["line_items"][1]
        view = api_projection.VIEWS["EstimateLine"].project(row, {**ESTIMATE_OWNED, "price": UNRESOLVED})
        self.assertEqual((view["description"], view["quantity"], view["unit"]), (SIGN, 4, None))
        payload = {**self.world.steps._payload(record), **priced}
        self.assertIn("Line item 2 needs a positive quantity and a unit.",
                      self.world.cores.generation_errors(self.world.cores.pin_price_list(payload, priced["price_list"]), auth))

    def test_a_line_the_ai_marks_as_not_ours_is_to_be_discussed_or_stops_without_a_size(self):
        # Owner answer INT-SQAG-202612240011. The draft never takes an exclusion from the AI, so both lines are open.
        record, money, lines = self.quote(reply_with([
            ("not-ours", (SIGN + " by others", 5, "nos"), {}, None, "deferred"),
            ("no-size", (SIGN, None, None), {}, None, "unresolved")], "Exclude"))
        self.assertEqual((record.state, money["totals"]["unresolved_line_count"]), ("needs_input", 3))
        self.assertEqual({line_id: (line["price_status"], line["price"]) for line_id, line in lines.items()},
                         {"platform": ("deferred", UNRESOLVED), "not-ours": ("deferred", UNRESOLVED),
                          "no-size": ("unresolved", UNRESOLVED)})

    def test_a_floor_line_with_no_size_is_sized_as_any_line_is(self):
        # It was never asked for, so the caller saw a line with no size and the quote stopped.
        record, _, lines = self.quote(reply_with([("floor", (CARPET, None, None), {}, None, "deferred")], "Confirm"), sends=2)
        self.assertEqual(lines["floor"]["price_status"], "deferred")
        row = next(row for row in record.json("priced_json")["line_items"] if row["source_basis_line_id"] == "floor")
        self.assertEqual((row["description"], row["quantity"], row["unit"]), (CARPET, 1, "nos"))

    def test_a_range_or_the_pieces_of_a_set_gives_no_amount(self):
        # #446 rows 95 and 98: the first number in the words was the quantity, 10 m at 120.00 and 3 sets at 300.00.
        storage = self.world.fixture.storage
        reference = storage.pricing_reference_detail(self.reference_id, source="company")
        storage.save_pricing_reference({**reference, "items": [*reference["items"], existing.with_required_pricing_metadata({
            "id": "sofa", "section": "Graphics", "description": "Sofa", "unit_hint": "nos", "internal_cost": 150, "markup_multiplier": 2})]})
        named = {"range": "straight-wall", "set": "sofa", "joined": "sofa", "plain": "sofa"}
        words = {"range": "10 m run to 12 m run straight timber wall", "set": "3 pcs sofa set", "joined": "3pcs sofa set", "plain": "2 nos sofa, grey"}
        # Asked again, the AI gives no size, and then another number than the words start with.
        for sizes in ({}, {words["range"]: (11, "m"), words["set"]: (1, "nos"), words["joined"]: (1, "nos")}):
            with self.subTest(sizes=sizes):
                reply = canned_reply(PLATFORM, *((line_id, text, None, "") for line_id, text in words.items()))
                for entry in (*reply["quote_basis_sections"][0]["lines"][1:], *reply["line_items"][1:]):
                    entry["pricing_keyword"] = named[entry.get("id") or entry["source_basis_line_id"]]
                _record, _money, lines = self.quote(reply, sends=2, sizes=sizes)
                self.assertEqual({line_id: (lines[line_id]["price_status"] == "priced", self.printed[line_id]["amount"] in {"", "Price to be discussed"}) for line_id in words},
                                 {"range": (False, True), "set": (False, True), "joined": (False, True), "plain": (True, False)})
                self.assertEqual(self.printed["plain"]["amount"], "600.00")

    @staticmethod
    def with_a_price(row):
        """No listed item matches this row, so a test gives it a price."""
        row = {**{key: value for key, value in row.items() if key != "deferred_pricing"}, "unit_price_override": 100, "status": "manual-price"}
        return {**row, "pricing_authority": s.build_pricing_authority("manual", row, price=100)}

    def export(self, record, priced):
        """The real export step and generator on these priced rows: how it ended, and the amounts it printed by line id."""
        self.printed = {}
        done = self.world.steps._export(dataclasses.replace(record, priced_json=json.dumps(priced)), ("xlsx",), None)
        return done.status, done.error_code, {line_id: row["amount"] for line_id, row in self.printed.items()}

    def test_a_quote_with_a_priced_line_is_never_made_without_the_others(self):
        # Without a row for the line, the quote would complete and leave it out.
        record, _, _ = self.quote(reply_with(LEFT_OUT_LINES, "Custom"))
        priced = record.json("priced_json")
        rows = {row["source_basis_line_id"]: row for row in priced["line_items"]}
        platform = self.with_a_price(rows["platform"])
        status = {line_id: line_status for line_id, *_, line_status in LEFT_OUT_LINES}
        later = [line_id for line_id in status if status[line_id] == "deferred"]
        for line_ids in (later, *([line_id] for line_id in status if line_id not in later)):
            with self.subTest(lines=line_ids):
                status, error, printed = self.export(record, {**priced, "line_items": [platform, *(rows[line_id] for line_id in line_ids)]})
                if line_ids == later:
                    self.assertEqual((status, printed), ("ok", {"platform": "3,600.00", **dict.fromkeys(later, "Price to be discussed")}))
                else:
                    self.assertEqual((status, error), ("needs_input", "NEEDS_INPUT"))

    def test_a_line_without_an_id_that_cannot_be_priced_later_stops_a_quote_with_a_priced_line(self):
        # The quote was made without these lines, and nothing said so. The same lines with an id already stop it.
        for tag, line in (("Confirm", ("Glass shelf", 5, None)), ("Exclude", (SIGN, None, None))):
            with self.subTest(tag=tag):
                record, _, _ = self.quote(reply_without_ids(line, tag=tag))
                priced = record.json("priced_json")
                [platform] = [row for row in priced["line_items"] if row["source_basis_line_id"] == "platform"]
                with_price = {**priced, "line_items": [self.with_a_price(platform), *(
                    row for row in priced["line_items"] if row is not platform)]}
                self.assertEqual(self.export(record, with_price)[:2], ("needs_input", "NEEDS_INPUT"))

    def said(self, reply, **options):
        """What the caller reads of every line but the platform, and how many lines wait for a price."""
        record, money, lines = self.quote(reply, **options)
        rows = [row for row in record.json("priced_json")["line_items"] if row["source_basis_line_id"] != "platform"]
        return sorted((row["description"], row["quantity"], row.get("unit"), lines[row["source_basis_line_id"]]["price_status"])
                      for row in rows), money["totals"]["unresolved_line_count"]

    def test_a_line_the_analysis_gives_no_id_is_in_the_estimate(self):
        # Row 29: every step finds a line by its id. Lines without one were missing, and two in the same words became one.
        lines = ((SIGN, 4, "nos"), (SIGN, 9, "nos"), ("Glass shelf", 5, None))
        want = [("Glass shelf", 5, None, "unresolved"), (SIGN, 4, "nos", "deferred"), (SIGN, 9, "nos", "deferred")]
        for tag, no_id in (*((tag, None) for tag in TAGS), *(("Confirm", {"id": value}) for value in (None, "", "  "))):
            with self.subTest(tag=tag, no_id=no_id):
                self.assertEqual(self.said(reply_without_ids(*lines, tag=tag, no_id=no_id)), (want, 4))
        self.quote(reply_without_ids((SIGN, 4, "nos")))
        self.assertEqual(sorted((row["description"], row["amount"]) for row in self.printed.values()),
                         [(SIGN, "Price to be discussed"), (PLATFORM[1], "Price to be discussed")])

    def test_a_row_that_names_no_line_still_stops_the_draft_when_its_line_has_no_id(self):
        # The server never ties the two together by the id it gave the line, and the caller is told.
        other = {**canned_reply(PLATFORM, ("x", "Glass shelf", 5, "nos"))["line_items"][1]}
        for rows in ([], [other]):
            reply = reply_without_ids((SIGN, 4, "nos"), rows=True)
            reply["line_items"] += rows
            with self.subTest(rows=len(rows)):
                with sup.real_provider_path(self.world, lambda request: FixtureHttpResponse(
                        responses_envelope(json.loads(request.data)["model"], json.dumps(reply)))):
                    accepted = self.world.create(self.world.straight())
                    self.world.runner.run_once()
                self.assertEqual(self.world.request(accepted.request_id).state, "failed")

    def test_an_id_the_server_gives_a_line_is_never_one_the_reply_uses(self):
        reply = reply_without_ids((SIGN, 4, "nos"), ("Glass shelf", 5, "nos"))
        reply["quote_basis_sections"][0]["lines"][2]["id"] = "line-1"
        record, _, _ = self.quote(reply)
        self.assertEqual({row["source_basis_line_id"]: row["description"] for row in record.json("priced_json")["line_items"]},
                         {"platform": PLATFORM[1], "line-1": "Glass shelf", "line-2": SIGN})
        # A row that names a line the reply does not hold is still refused, never tied to the line without an id.
        reply = reply_without_ids((SIGN, 4, "nos"))
        reply["line_items"].append({**reply["line_items"][0], "source_basis_line_id": "line-1", "quantity": 7})
        named = s.with_an_id_on_every_line(copy.deepcopy(reply))
        self.assertEqual(named["quote_basis_sections"][0]["lines"][1]["id"], "line-2")
        with self.assertRaises(s.OpenAIAnalysisError) as refused:
            s.admit_provider_quote_draft(named, require_confidence=True)
        self.assertEqual(refused.exception.diagnostics["response_contract_reason"], "item_identity_unresolved")

    def test_lines_without_an_id_each_get_the_size_the_ai_gives_them(self):
        # Each was asked for under an empty id, and all took the size of the first. So did lines with only the other id.
        sizes = {SIGN: (4, "nos"), "Lounge carpet": (30, "sqm"), "Glass shelf": (7, "nos")}
        for fields in ({}, {"source_line_item_id": True}):
            with self.subTest(fields=fields):
                reply = reply_without_ids(*((words, None, None) for words in sizes))
                for number, line in enumerate(reply["quote_basis_sections"][0]["lines"][1:]):
                    line.update({key: f"own-{number}" for key in fields})
                self.assertEqual(self.said(reply, sends=2, sizes=sizes), (sorted(
                    (words, quantity, unit, "deferred") for words, (quantity, unit) in sizes.items()), 4))

    def test_the_tag_the_ai_gives_a_line_decides_nothing(self):
        # Rows 30 and 32: the same line was priced later on one tag and stopped the quote on another.
        lines = (("carpet", "[ Floor area carpet ] - 6m x 6m needle punch", 40, "sqm"), ("plain", CARPET, 37, "sqm"),
                 ("arch", "[ Lit arch ] - 28 nos two sided", 28, None), ("wall", "[ Straight timber wall ] - Curved run", 6, "m"))
        for tag in TAGS:
            with self.subTest(tag=tag):
                self.assertEqual(self.said(canned_reply(PLATFORM, *lines, line_fields={"tag": tag})), ([
                    (CARPET, 37, "sqm", "deferred"), ("Floor area carpet - 6m x 6m needle punch", 40, "sqm", "deferred"),
                    ("Lit arch - two sided", 28, "nos", "deferred"), ("Straight timber wall - Curved run", 6, "m", "deferred")], 5))

    def test_the_booths_own_facts_and_notes_are_no_lines_of_the_estimate(self):
        reply = canned_reply(PLATFORM, ("size", "Booth floor area 6m x 6m", 36, "sqm"),
                             ("note", "Ceiling height to be confirmed", 1, "nos"))
        reply["quote_basis_sections"][0]["lines"][2]["note"] = True
        _, money, lines = self.quote(reply)
        self.assertEqual((set(lines), money["totals"]["unresolved_line_count"]), ({"platform"}, 1))

    def test_staff_get_an_offer_only_where_nothing_is_left_to_settle(self):
        # Staff see these lines on the page and settle each one there. A line that opens with the booth's size is an
        # ordinary line, with the offer any line like it has. So is one for which the AI names an item the list does not hold.
        record, _, _ = self.quote(reply_with(LEFT_OUT_LINES, "Custom"))
        self.assertEqual(self.offered(record, staff=True),
                         {"platform", "booth-size-then-thing", "booth-size-then-thing-no-row", "booth-fact-not-marked",
                          "keyword-other-words", "row-keyword-other-words", "row-keyword-same-words"})

    def test_a_line_that_writes_its_name_in_brackets_is_to_be_discussed(self):
        # PR 701 G2 M1: the draft takes the brackets off the row or, for an unknown keyword, off the line, so the two
        # read differently and the line dropped out. The prompt asks the AI to write a listed name this way.
        kinds = {"a listed name": ("[ Straight timber wall ]", "m", "Straight timber wall"),
                 "like a listed name": ("[ Straight timber wall ] - Curved run", "m", "Straight timber wall - Curved run"),
                 "a name not listed": ("[ Hanging ring sign ] - Two sided", "nos", "Hanging ring sign - Two sided"),
                 "two names": ("[ Hanging ring sign ] - [ Lit ] - Blue", "nos", "Hanging ring sign - [ Lit ] - Blue")}
        for kind, (words, unit, printed) in kinds.items():
            for tag, keyword in (("Custom", None), ("Confirm", None), ("Custom", "no-such-row"), ("Confirm", "no-such-row")):
                with self.subTest(kind=kind, tag=tag, keyword=keyword):
                    _, money, lines = self.quote(bracketed_reply(words, unit, tag, keyword))
                    self.assertEqual(set(lines), {"platform", "named"}, "a line left the estimate unsaid")
                    self.assertEqual((lines["named"]["price_status"], lines["named"]["price"]), ("deferred", UNRESOLVED))
                    self.assertEqual((money["totals"]["known_subtotal"], money["totals"]["total"],
                                      money["totals"]["unresolved_line_count"]), (None, None, 2))
                    row = self.printed["named"]
                    self.assertEqual((row["status"], row["amount"]), ("deferred-pricing", "Price to be discussed"))
                    self.assertEqual(row["description"], printed)  # Its name too (#446 row 26).
                    if unit == "nos":  # Nothing like it is listed, so its bucket is the one it has without brackets.
                        self.assertEqual(lines["named"]["bucket"], "unmatched")

    def test_a_name_in_brackets_is_printed_once_and_two_things_never_read_the_same(self):
        # #446 row 26: both signs printed "Two sided", and each was flagged as a likely repeat of the other.
        words = {  # id: (words, quantity, unit), printed
            "ring": (("[ Hanging ring sign ] - Two sided", 4, "nos"), "Hanging ring sign - Two sided"),
            "square": (("[ Hanging square sign ] - Two sided", 4, "nos"), "Hanging square sign - Two sided"),
            "other-letters": (("[ \u5a92\u4f53\u5899 ] - Two sided", 4, "nos"), "\u5a92\u4f53\u5899 - Two sided"),
            # The name is not printed twice, nor a size in its place, nor the line's own quantity.
            "said-already": (("[ Bar stool ] - Red bar stool with footrest", 5, "nos"), "Red bar stool with footrest"),
            "size-only": (("[ 8m x 9m ] - raised floor", 6, "sqm"), "raised floor"),
            "own-count": (("[ Lit arch ] - 7 nos two sided", 7, "nos"), "Lit arch - two sided"),
            "only-its-count": (("[ Acrylic plinth ] - 9 nos", 9, "nos"), "Acrylic plinth"),
            "other-count": (("[ Lit arch ] - 3 nos two sided", 8, "nos"), "Lit arch - 3 nos two sided"),
            "per-piece": (("[ Glass shelf ] - 3 nos per cabinet", 12, "nos"), "Glass shelf - 3 nos per cabinet"),
            "chains": (("[ Truss ring ] - 2 sets of steel chains", 10, "nos"), "Truss ring - 2 sets of steel chains"),
            "each-side": (("[ Fabric banner ] - 2 sqm each side", 11, "nos"), "Fabric banner - 2 sqm each side"),
        }
        for tag, keyword in (("Custom", None), ("Confirm", None), ("Custom", "no-such-row"), ("Confirm", "no-such-row")):
            with self.subTest(tag=tag, keyword=keyword):
                reply = canned_reply(PLATFORM, *((line_id, *line) for line_id, (line, _) in words.items()),
                                     row_fields={"pricing_keyword": keyword or ""},
                                     line_fields={"tag": tag, "pricing_keyword": keyword})
                record, _, lines = self.quote(reply)
                self.assertEqual({line_id: row["description"] for line_id, row in self.printed.items()},
                                 {"platform": PLATFORM[1], **{line_id: printed for line_id, (_, printed) in words.items()}})
                self.assertFalse(record.json("basis_json").get("analysis_findings"))
                self.assertEqual({(line["bucket"], line["price_status"]) for line in lines.values()}, {("unmatched", "deferred")})

    def test_a_count_in_the_detail_of_a_line_with_no_size_is_kept(self):
        # The draft gives the line 1 nos, so the row keeps the count its line opens the detail with.
        for tag, keyword in (("Custom", None), ("Confirm", None), ("Custom", "no-such-row"), ("Confirm", "no-such-row")):
            with self.subTest(tag=tag, keyword=keyword):
                reply = canned_reply(PLATFORM, ("arch", "[ Lit arch ] - 4 nos two sided", None, None),
                                     row_fields={"pricing_keyword": keyword or ""},
                                     line_fields={"tag": tag, "pricing_keyword": keyword})
                _, _, lines = self.quote(reply, sends=2)
                self.assertEqual((lines["arch"]["price_status"], self.printed["arch"]["description"]),
                                 ("deferred", "Lit arch - 4 nos two sided"))

    def test_a_unit_beside_the_count_goes_to_a_line_that_has_none(self):
        # The words lose the count they state twice, so the line and its row keep the unit that stood beside it.
        for tag in TAGS:
            for unit in ("nos", "sqm"):
                with self.subTest(tag=tag, unit=unit):
                    _, _, lines = self.quote(canned_reply(PLATFORM, ("arch", f"[ Lit arch ] - 28 {unit} two sided", 28, None),
                                                          line_fields={"tag": tag}))
                    row = self.printed["arch"]
                    self.assertEqual((lines["arch"]["price_status"], row["description"], row["quantity"]),
                                     ("deferred", "Lit arch - two sided", f"28 {unit}"))
            # A count that is not the line's own, or that has no unit beside it, gives none.
            for words in ("5 nos two sided", "28 two sided"):
                with self.subTest(tag=tag, words=words):
                    self.assertEqual(self.said(canned_reply(PLATFORM, ("arch", f"[ Lit arch ] - {words}", 28, None), line_fields={"tag": tag})),
                                     ([(f"Lit arch - {words}", 28, None, "unresolved")], 2))

    def test_a_unit_counts_when_only_the_count_follows_the_name(self):
        # The words lost "28 nos" as the count they state twice, and the unit went with it: the quote stopped.
        for tag in TAGS:
            for said, unit in (("28 nos", "nos"), ("28 sqm", "sqm"), ("28 pcs.", "nos")):
                with self.subTest(tag=tag, said=said):
                    _, _, lines = self.quote(canned_reply(PLATFORM, ("arch", f"[ Cane arch ] - {said}", 28, None),
                                                          line_fields={"tag": tag}))
                    self.assertEqual(lines["arch"]["price_status"], "deferred")
                    row = self.printed["arch"]
                    self.assertEqual((row["description"], row["quantity"]), ("Cane arch", f"28 {unit}"))
        # A count that is not the line's own gives none, nor does one at the end of a line without brackets.
        for words, shown in (("[ Cane arch ] - 5 nos", "Cane arch - 5 nos"), ("Cane arch - 28 nos", "Cane arch - 28 nos")):
            with self.subTest(words=words):
                self.assertEqual(self.said(canned_reply(PLATFORM, ("arch", words, 28, None))),
                                 ([(shown, 28, None, "unresolved")], 2))

    def test_a_row_that_names_an_unlisted_item_keeps_the_unit_the_words_give(self):
        # #446 row 49: such a row was passed on before it took its line's unit, so the quote stopped for a unit the line shows.
        lines = [("bare", "[ Cane arch ] - 28 nos", 28, None), ("detail", "[ Lit arch ] - 29 nos two sided", 29, None),
                 ("area", "[ Cork floor ] - 30 sqm", 30, None), ("listed", "[ Straight timber wall ] - 31 m length", 31, None)]
        for tag in TAGS:
            for line_fields in ({}, UNKNOWN):
                with self.subTest(tag=tag, on_the_line=line_fields):
                    record, _, answered = self.quote(canned_reply(PLATFORM, *lines, row_fields=UNKNOWN, line_fields={"tag": tag, **line_fields}))
                    self.assertEqual({line["price_status"] for line in answered.values()}, {"deferred"})
                    self.assertEqual({line_id: (row["description"], row["quantity"]) for line_id, row in self.printed.items() if line_id != "platform"},
                                     {"bare": ("Cane arch", "28 nos"), "detail": ("Lit arch - two sided", "29 nos"),
                                      "area": ("Cork floor", "30 sqm"), "listed": ("Straight timber wall", "31 m length")})

    def test_the_name_stays_when_the_row_holds_only_the_name(self):
        # The AI may give the row the name alone. That name was then taken for a listed one, and off the line.
        for tag in ("Custom", "Confirm"):
            with self.subTest(tag=tag):
                reply = canned_reply(PLATFORM, ("ring", BRACKETED_SIGN, 4, "nos"),
                                     ("square", "[ Hanging square sign ] - Two sided", 4, "nos"), line_fields={"tag": tag})
                for row, name in zip(reply["line_items"][1:], (SIGN, "Hanging square sign"), strict=True):
                    row["description"] = name
                record, _, _ = self.quote(reply)
                self.assertEqual({line_id: (row["description"], row["status"]) for line_id, row in self.printed.items()},
                                 {"platform": (PLATFORM[1], "deferred-pricing"),
                                  "ring": ("Hanging ring sign - Two sided", "deferred-pricing"),
                                  "square": ("Hanging square sign - Two sided", "deferred-pricing")})
                self.assertFalse(record.json("basis_json").get("analysis_findings"))

    def test_a_quote_saved_before_keeps_its_receipt_and_gets_the_name_back_on_confirm(self):
        record, _, _ = self.quote(canned_reply(PLATFORM, ("ring", "[ Hanging ring sign ] - Two sided", 4, "nos")))
        auth = self.world.fixture.auth
        payload = {**self.world.steps._payload(record), **quote_steps.confirmed_basis(record.json("basis_json")),
                   "session_id": quote_steps.deferral_session_id(record)}
        payload = self.world.cores.pin_price_list(payload, self.world.cores.price_list(payload, auth))
        [line] = [line for section in payload["quote_basis_sections"] for line in section["lines"] if line["id"] == "ring"]
        [row] = [row for row in payload["line_items"] if row["source_basis_line_id"] == "ring"]
        self.assertEqual(line["text"], "[ Hanging ring sign ] - Two sided")
        # Until now the row read "Two sided" and its receipt was bound to those words, as a line that reads so still is.
        row.update(description="Two sided")
        row["pricing_authority"] = s.build_pricing_authority("none", row)

        def offer():
            [token] = [offered["unmatched_pricing_offer"] for offered in
                       s.project_deferred_pricing(payload, payload["line_items"], auth, offer=True)
                       if offered["source_basis_line_id"] == "ring"]
            return token

        receipt = offer()
        words, line["text"] = line["text"], "Two sided"
        self.assertEqual(offer(), receipt)
        line.update(text=words, tag="Custom", custom_pricing=True, custom_confirmed=True)
        row["deferred_pricing"] = receipt
        [kept] = [kept for kept in s.normalize_line_items_for_quote_basis_review(payload, auth_session=auth)
                  if kept["source_basis_line_id"] == "ring"]
        self.assertEqual((kept["description"], kept.get("deferred_pricing")), ("Hanging ring sign - Two sided", receipt))

    def test_the_name_of_a_listed_item_the_server_refused_stays(self):
        # The line is not that item, so it holds no item and no price, but it keeps every word of its name (#446 row 52).
        reply = canned_reply(PLATFORM, ("wall", "[ Straight timber wall ] - Curved acrylic counter", 4, "nos"))
        for part in (reply["quote_basis_sections"][0]["lines"][1], reply["line_items"][1]):
            part["pricing_keyword"] = "straight-wall"
        self.quote(reply)
        self.assertEqual(self.printed["wall"]["description"], "Straight timber wall - Curved acrylic counter")

    def test_a_name_stays_where_the_ai_ties_the_line_to_another_listed_item(self):
        # #446 row 47: both of these read only "in oak".
        items = self.world.fixture.storage.pricing_reference_detail(self.world.authority.pricing_reference_id, source="company")["items"]
        [other] = [item["id"] for item in items if item["id"] != "straight-wall"][:1]
        words = {"wall": "Straight timber wall - in oak", "sofa": "Two seater sofa - in oak"}
        for unit in ("nos", "m"):
            with self.subTest(unit=unit):
                self.quote(canned_reply(PLATFORM, *((line_id, f"[ {text.replace(' - ', ' ] - ')}", 4, unit) for line_id, text in words.items()),
                                        row_fields={"pricing_keyword": other}, line_fields={"pricing_keyword": other}))
                self.assertEqual({line_id: self.printed[line_id]["description"] for line_id in words}, words)

    def test_a_staff_offer_needs_the_line_and_its_row_to_read_the_same(self):
        # An API draft keeps the brackets of a Custom line that has its unit; a staff draft takes them off (test_staff_bracketed_lines).
        for words, unit, tag, keyword, offer in (
                ("[ Hanging ring sign ] - Two sided", "nos", "Confirm", None, True),
                ("[ Straight timber wall ]", "m", "Confirm", None, False),
                ("[ Hanging ring sign ] - Two sided", "nos", "Custom", None, False),
                ("[ Hanging ring sign ] - Two sided", "nos", "Confirm", "no-such-row", True)):
            with self.subTest(words=words, tag=tag, keyword=keyword):
                record, _, _ = self.quote(bracketed_reply(words, unit, tag, keyword))
                self.assertEqual("named" in self.offered(record, staff=True), offer)

    def test_brackets_never_join_two_different_lines(self):
        # The words of a line and its row are compared so that one line's receipt never settles another.
        line = "[ Hanging ring sign ] - Two sided"
        record, _, _ = self.quote(canned_reply(PLATFORM, ("named", line, 4, "nos")))
        for words, quantity, same in ((line, 4, True), ("Two sided", 4, True),
                                      ("[ Hanging ring sign ] - One sided", 4, False), ("One sided", 4, False),
                                      ("[ Hanging square sign ] - Two sided", 4, False), ("[ Two sided ]", 4, False),
                                      ("Hanging ring sign - Two sided", 4, True), ("Hanging square sign - Two sided", 4, False),
                                      ("Hanging ring sign", 4, False), ("[ Hanging ring sign ]", 4, False),
                                      (line, 5, False), ("Two sided", 5, False)):
            with self.subTest(words=words, quantity=quantity):
                changed = {"description": words, "quantity": quantity}
                self.assertEqual("named" in self.offered(record, named=changed), same)
                # Staff: only the very same words, as before.
                self.assertEqual("named" in self.offered(record, staff=True, named=changed), (words, quantity) == (line, 4))

    def test_a_price_the_ai_states_is_never_taken(self):
        # The reply has no place for a price or a working: whatever the model adds is left out, not charged.
        authority = {"variant": "manual", "price": 180, "currency": "SGD"}
        for name, fields in (("override", {"row_fields": {"unit_price_override": 180}}),
                             ("price", {"row_fields": {"price": 180, "pricing_basis_amount": 720}}),
                             ("authority", {"row_fields": {"pricing_authority": authority}}),
                             ("display", {"row_fields": {"display_price": "180.00"}}),
                             ("included", {"row_fields": {"price_mode": "Included", "display_price": "Included"}}),
                             ("working", {"line_fields": {"derivation": {"base": "straight-wall", "factor": 1.5}}})):
            with self.subTest(field=name):
                record, money, lines = self.quote(canned_reply(("curve", "Curved timber wall", 4, "m"), **fields))
                self.assertEqual([line["price"] for line in lines.values()], [UNRESOLVED])
                self.assertIsNone(money["totals"]["known_subtotal"])
                [row] = record.json("priced_json")["line_items"]
                self.assertEqual(row["pricing_authority"]["variant"], "none")
                self.assertNotIn("180", json.dumps({key: value for key, value in row.items() if key != "deferred_pricing"}))

    def test_likely_duplicates_are_in_review_for_a_caller(self):
        # PR 534 G2 L2: staff read a note about these two lines; a caller saw two settled lines.
        twice = [(line_id, "Hanging ring sign", 1, "nos") for line_id in ("view-a", "view-b")]
        record, money, lines = self.quote(canned_reply(PLATFORM, *twice))
        self.assertEqual([finding["line_ids"] for finding in record.json("basis_json")["analysis_findings"]],
                         [["view-a", "view-b"]])
        # Both lines stay, and only they are marked.
        self.assertEqual({line_id: line["bucket"] for line_id, line in lines.items()},
                         {"platform": "unmatched", "view-a": "review", "view-b": "review"})
        self.assertEqual({line["price_status"] for line in lines.values()}, {"deferred"})
        self.assertEqual(set(lines["view-a"]), {"bucket", "price_status", "price"})
        # Lines that say where each one stands are not duplicates.
        _, _, lines = self.quote(canned_reply(("left", "Hanging ring sign, left", 1, "nos"),
                                              ("right", "Hanging ring sign, right", 1, "nos")))
        self.assertEqual({line["bucket"] for line in lines.values()}, {"unmatched"})

    def test_a_flagged_line_keeps_its_price_and_the_total_stays_the_same(self):
        # Owner, INT-SQAG-202612130005 Q5: a duplicate is flagged, never merged or dropped. The price
        # core's answer is given here, so that flagged and not flagged differ in nothing else; the step and projection are real.
        # `tests/test_service_price_grants.py` prices a flagged pair by the real grant.
        draft = money_draft(drop=("p4", "p5"))
        record, _, _ = self.quote(canned_reply(PLATFORM))
        money = {}
        for flagged in ((), ("p1", "p3")):
            basis = {**{key: draft[key] for key in ("project", "quote_basis_sections", "line_items")},
                     "analysis_findings": [{"id": "duplicate-rows-1", "line_ids": list(flagged), "confidence_pct": 50}]}
            cores = mock.Mock(wraps=self.world.cores)
            cores.price.side_effect = lambda payload, auth: s.LineItemPricing(copy.deepcopy(draft["line_items"]))
            with mock.patch.object(self.world.steps, "_cores", cores):
                done = self.world.steps._price(dataclasses.replace(record, basis_json=json.dumps(basis)))
            self.assertEqual(done.status, "ok")
            money[flagged] = api_projection.estimate_money(done.data["outcome"], done.data["line_items"],
                                                           currency="SGD", tax={"label": "GST", "rate": "0.09"})
        plain, marked = money.values()
        self.assertEqual([line["bucket"] for line in plain["lines"]], ["matched"] * 3)
        self.assertEqual([line["bucket"] for line in marked["lines"]], ["review", "matched", "review"])
        self.assertEqual([(line["price_status"], line["price"]) for line in marked["lines"]],
                         [(line["price_status"], line["price"]) for line in plain["lines"]])
        self.assertEqual((marked["totals"], marked["tax"]), (plain["totals"], plain["tax"]))
        self.assertEqual(marked["totals"]["total"], "627.84")


if __name__ == "__main__":
    unittest.main()
