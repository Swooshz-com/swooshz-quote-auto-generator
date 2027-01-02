"""Re asks when its answer leaves out a size staff plainly asked for, and never takes an hour for a size (#334 rows 75 and 76).

Made-up lines, messages and AI answers through the route's own reading of an answer: no live system or paid AI. The booth here is 6m x 6m, so
6 and 36 are stated by every quote and no hour below uses them."""
from __future__ import annotations

import copy
import unittest
from unittest import mock

from tests import test_ai_basis_chat_stress as chat
from tests.gateway_test_support import revise_line_reply
from webapp import server as webapp

DOOR = {"id": "n1", "tag": "Include", "text": "Synthetic door", "quantity": 1, "unit": "nos", "confidence": 60}
CARPET = {**DOOR, "text": "Synthetic carpet", "quantity": 30, "unit": "sqm"}
WALL = {**DOOR, "text": "Synthetic wall", "quantity": 5, "unit": "m"}
LABOUR = {**DOOR, "text": "Synthetic labour", "unit": "hrs"}
PANELS = {**DOOR, "tag": "Confirm", "text": "Access panels to be reviewed", "quantity": 3, "note": True}
WHITE = "White synthetic door"
MISSED, UNSTATED = "note_size_unconfirmed", "number_unstated"


class ReviseMissedSizesTest(unittest.TestCase):
    def ask(self, line, message, text, *, earlier=(), **reply):
        """The line after Re, or the rule that refused the answer."""
        payload = chat.stress_payload()
        payload["quote_basis_sections"] = [{"id": "floor", "title": "Floor", "lines": [copy.deepcopy(line)]}]
        payload["quote_basis"] = webapp.quote_basis_from_sections(payload["quote_basis_sections"])
        payload["basis_chat"] = {"question": message, "scope": "line", "field": "floor", "line_index": 0, "line": f"{line['tag']}: {line['text']}"}
        payload[webapp.REVISE_CONVERSATION_KEY] = {"turns": [{"operator": said, "assistant": "Which colour?"} for said in earlier]}
        with mock.patch.object(webapp, "pricing_catalog_runtime_lookup_for_payload", return_value={}):
            try:
                result = webapp.normalize_basis_chat_result(revise_line_reply(text=text, **reply), payload, "openrouter")
            except webapp.AIModelOutputError as refused:
                return refused.diagnostics["response_contract_reason"]
        return result["proposal"]["quote_basis_sections"][0]["lines"][0]

    def assert_refused(self, rule, line, message, text, **reply):
        with self.subTest(line=line["text"], message=message, text=text, **reply):
            self.assertEqual(self.ask(line, message, text, **reply), rule)

    def assert_taken(self, line, message, text, **reply):
        with self.subTest(line=line["text"], message=message, text=text, **reply):
            after = self.ask(line, message, text, **reply)
            self.assertIsInstance(after, dict, after)
            self.assertEqual((after["text"], after["quantity"]), (text, reply.get("quantity", line["quantity"])))

    def test_an_answer_that_leaves_out_a_size_staff_plainly_asked_for_is_refused(self):
        for message in ("make it 10 and white", "make it ten and white", "make it 10, white", "white, and make it 10pcs", "make them 10 for the hall", "change it to 10 or so, white",
                        "pls change to 10 & white", "can you set to 10 please, in white", "update to 1,200, white", "help me revise to 10; white", "white, should be 10",
                        "qty: 10, white", "white, Qty = 10", "change quantity to 10, white", "white, total 10 pls", "make it 10 pcs white", "make it one hundred\nwhite"):
            self.assert_refused(MISSED, DOOR, message, WHITE)
        self.assert_refused(MISSED, DOOR, "make it 10 pcs", "Synthetic door (10 pcs)")
        self.assert_refused(MISSED, DOOR, "make it 2 for hall 2", "Synthetic door for hall 2")
        self.assert_refused(MISSED, {**DOOR, "quantity": 4}, "make it one and white", WHITE)
        self.assert_refused(MISSED, DOOR, "make it 10 sqm", "Synthetic door", unit="sqm")
        self.assert_refused(MISSED, WALL, "make it 3m long", "Synthetic wall in white")
        self.assert_refused(MISSED, DOOR, "in white", WHITE, earlier=("make it 10",))

    def test_a_note_misses_the_same_sizes(self):
        for message, text in (("make it one", "White access panels to be reviewed"), ("make the qty one, in white", "White access panels to be reviewed"),
                              ("make it 2 for hall 2", "Access panels to be reviewed, hall 2"), ("qty 2 for hall 2", "Access panels to be reviewed, hall 2")):
            self.assert_refused(MISSED, PANELS, message, text)
        self.assert_taken(PANELS, "make this one white", "White access panels to be reviewed")
        self.assert_taken(PANELS, "make it one colour", "Access panels to be reviewed, one colour")

    def test_a_number_that_asks_for_no_size_changes_words_as_before(self):
        for message, text in (
                ("add 2 locks", "Synthetic door with twin locks"), ("give it 2 coats", "Double-coated synthetic door"), ("include 1 set of keys", "Synthetic door with keys"), ("make it 2 sets of locks", "Synthetic door with two lock sets"),
                ("make it 2 colour", "Two-tone synthetic door"), ("make it A1 size", "A1 synthetic door"), ("make it 50% white", "Half white synthetic door"),
                ("make it 3D", "3D synthetic door"), ("make it 900 wide", "900mm wide synthetic door"), ("make it 2m wide", "2m wide synthetic door"),
                ("booth is 36sqm so make it white", WHITE), ("same as the 3 nos counters", "Synthetic door to match the counters"),
                ("change 900 to 1000mm", "Synthetic door 1000mm"), ("change the 2 locks to 3", "Synthetic door with 3 locks"), ("make it 1 and white", WHITE)):
            self.assert_taken(DOOR, message, text)
        self.assert_taken(WALL, "make it 2.4m high", "Synthetic wall, 2.4m high")
        # A time the answer changes may be what staff meant.
        self.assert_taken({**DOOR, "text": "Synthetic door, from 9 pm"}, "make it 10", "Synthetic door, from 10 pm")
        self.assert_refused(MISSED, DOOR, "make it 10, from 10 pm", "Synthetic door, from 10 pm")

    def test_a_size_that_is_set_or_a_line_staff_exclude_is_no_missed_size(self):
        self.assert_taken(DOOR, "make it 10 and white", WHITE, quantity=10)
        self.assertEqual(self.ask(DOOR, "make it 10, leave it out for now", "Synthetic door", tag="Exclude")["tag"], "Exclude")
        # An answer with a number nobody gave says so first.
        self.assert_refused(UNSTATED, DOOR, "make it 10 and white", f"{WHITE}, 77 hinges")

    def test_an_hour_in_another_spelling_is_never_a_size(self):
        for hours, *sizes in (("quarter-past 9", 9), ("10 to 11 pm", 10), ("10 - 11pm", 10), ("10.30 to 11 pm", 10.3), ("9 to 5", 9, 5), ("9-5", 9, 5), ("11 till 8", 11, 8), ("from 22.00", 22),
                              ("until 9.30", 9.3), ("2200 hrs", 2200), ("0900 to 1800 hrs", 900, 1800), ("half past 9", 9)):
            for size in sizes:
                text = f"Synthetic door, open {hours}"
                self.assert_refused(UNSTATED, DOOR, f"open {hours}", text, quantity=size)
                self.assert_refused(UNSTATED, {**DOOR, "text": text}, "in white", f"White {text}", quantity=size)
                # The hours stay in the words, and a size asked for beside them counts.
                self.assert_taken(DOOR, f"make it {size}, open {hours}", text, quantity=size)
                self.assert_taken(DOOR, f"open {hours}", text)

    def test_a_size_that_looks_like_an_hour_is_still_taken(self):
        for line, message, size in (
                (DOOR, "change 9 to 5", 5), (DOOR, "qty 9 to 5", 5), ({**DOOR, "quantity": 9}, "9 to 5", 5), (DOOR, "9 to 5 panels", 5), (DOOR, "10 to 8 pcs", 8), (DOOR, "5 to 9", 9),
                (DOOR, "make it 22.00", 22), (CARPET, "revised area from 22.00", 22), (CARPET, "area from 30.00 to 22.50", 22.5), (DOOR, "from 22.00 sqm", 22),
                (LABOUR, "1200 hrs", 1200), (DOOR, "make it 1200 hrs", 1200), (DOOR, "qty 5 - 9am setup", 5), (DOOR, "make it 2200 x 900", 2200)):
            self.assert_taken(line, message, line["text"], quantity=size)


if __name__ == "__main__":
    unittest.main()
