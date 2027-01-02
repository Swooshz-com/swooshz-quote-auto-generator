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
                        "qty: 10, white", "white, Qty = 10", "change quantity to 10, white", "make that 10 and white", "qty is 10, white", "white, total 10 pls", "make it 10 pcs white", "make it one hundred\nwhite"):
            self.assert_refused(MISSED, DOOR, message, WHITE)
        self.assert_refused(MISSED, DOOR, "make it 10 pcs", "Synthetic door (10 pcs)")
        self.assert_refused(MISSED, DOOR, "make it 2 for hall 2", "Synthetic door for hall 2")
        self.assert_refused(MISSED, {**DOOR, "quantity": 4}, "make it one and white", WHITE)
        self.assert_refused(MISSED, DOOR, "make it 10 sqm", "Synthetic door", unit="sqm")
        self.assert_refused(MISSED, WALL, "make it 3m long", "Synthetic wall in white")
        self.assert_refused(MISSED, DOOR, "in white", WHITE, earlier=("make it 10",))

    def test_a_number_the_answer_gives_as_a_measure_is_not_left_out(self):
        for line, message, text in (
                (DOOR, "height should be 2400", "Synthetic door, 2400mm high"), (DOOR, "height change to 2400 pls", "Synthetic door, 2400 high"),
                (DOOR, "height should be 2400", "Synthetic door, height 2400"), (DOOR, "make it 2400 and white", "White synthetic door, 2400mm high"),
                (DOOR, "thickness should be 18, white", "White synthetic door, 18 thick"), (DOOR, "length should be 2400", "Synthetic door, 2400 long"),
                (DOOR, "height should be 8", "Synthetic door, 8 ft high"), ({**DOOR, "text": "Synthetic screen, 55 inch"}, "change to 65", "Synthetic screen, 65 inch"),
                ({**DOOR, "text": "Synthetic door, 900mm wide"}, "change it to 1000", "Synthetic door, 1000mm wide"), (CARPET, "roll width should be 4", "Synthetic carpet, 4m rolls"),
                (WALL, "height should be 2.4m, white", "White synthetic wall, 2.4m high"), (WALL, "make it 2.4m (H)", "Synthetic wall, 2.4m H"),
                (WALL, "make it 0.5m thick", "Synthetic wall, 0.5m thick"), ({**WALL, "unit": "ft"}, "height should be 8", "Synthetic wall, 8 ft high")):
            self.assert_taken(line, message, text)

    def test_a_size_is_still_left_out_where_the_answer_gives_no_measure_for_it(self):
        thick, rental, trim = {**DOOR, "text": "Synthetic door, 10mm thick"}, {**DOOR, "text": "Synthetic rental", "unit": "days"}, {**WALL, "text": "Synthetic trim", "unit": "ft"}
        for line, message, text in (
                # The number alone, beside the thing's name, or in front of words that only begin with a side.
                (DOOR, "make it 10", "Synthetic door (10)"), (DOOR, "make it 10", "10 synthetic doors"), ({**DOOR, "text": "Synthetic door 2.4m high"}, "make it 10", "Synthetic door 2.4m high x 10"),
                (DOOR, "make it 10, deep red", "10 deep red synthetic doors"), (DOOR, "make it 10", "Synthetic door, 10 pcs"), (DOOR, "make it 10", "Synthetic door, 10 pcs high"),
                # In the line's own unit, or in letters that may be it.
                (WALL, "make it 12m", "Synthetic wall, 12m long"), (WALL, "length should be 12", "Synthetic wall, 12 long"), (WALL, "length should be 12", "Synthetic wall, length 12"),
                (trim, "make it 12", "Synthetic trim, 12 ft"), (trim, "make it 12", "Synthetic trim, 12 ft long"), (LABOUR, "make it 12", "Synthetic labour, 12h"), (rental, "make it 12", "Synthetic rental, 12d"),
                # Staff said it is the size, typed the number for both, or the line had the measure before.
                (DOOR, "make it 10 nos", "Synthetic door, 10mm thick"), (WALL, "make it 10m", "Synthetic wall, 10mm thick"), (DOOR, "qty 10", "Synthetic door, 10mm thick"),
                (DOOR, "make it 10, 10mm thick", "Synthetic door, 10mm thick"), (thick, "make it 10 and white", "White synthetic door, 10mm thick")):
            self.assert_refused(MISSED, line, message, text)

    def test_a_size_in_any_unit_of_the_line_is_missed(self):
        for unit in ("hrs", "days", "pax", "trips", "rolls", "nights", "man-days", "pairs", "kg", "sheets", "points"):
            line = {**LABOUR, "quantity": 8, "unit": unit}
            self.assert_refused(MISSED, line, f"make it 12 {unit}, in white", "White synthetic labour")
            self.assert_refused(MISSED, DOOR, f"make it 12 {unit}, in white", WHITE, unit=unit)
        for message in ("make it 12 hours, in white", "make it 12h in white"):
            self.assert_refused(MISSED, {**LABOUR, "quantity": 8}, message, "White synthetic labour")
        # Only a length has a side: these are ten, deep red, and twelve, with lights.
        self.assert_refused(MISSED, DOOR, "make it 10 nos deep red", "Deep red synthetic door")
        self.assert_refused(MISSED, {**LABOUR, "unit": "days"}, "make it 12 days w lights", "Synthetic labour with lights")
        self.assert_refused(MISSED, {**LABOUR, "unit": "trip"}, "make it 12 trips white", "White synthetic labour")
        for message, text in (("make it 12 hrs a day", "Synthetic labour, 12 hrs a day"), ("make it 12 daylight lamps", "Synthetic labour for 12 daylight lamps")):
            self.assert_taken({**LABOUR, "unit": "days"}, message, text)
        self.assert_taken({**WALL, "unit": "ft"}, "make it 8 ft high", "Synthetic wall, 8 ft high")

    def test_a_length_is_the_size_of_what_is_sold_by_length(self):
        trim = {**WALL, "text": "Synthetic trim", "unit": "ft"}
        for line, message, text in (
                (WALL, "length should be 12000", "Synthetic wall, 12000mm long"), (WALL, "make it 12000", "Synthetic wall, 12000mm long"), (WALL, "make it 12m", "Synthetic wall, 12m high"),
                (WALL, "make it 12m and white", "White synthetic wall, 12m wide"), (trim, "make it 12", "Synthetic trim, 12 ft high"), ({**WALL, "unit": "m run"}, "make it 12m run", "Synthetic wall, 12m wide"),
                # A side of something else, or said of another number, is none of this one.
                (WALL, "deep red, make it 12000", "Deep red synthetic wall, 12000mm long"), (WALL, "for the high wall make it 12m", "Synthetic wall, 12m high"),
                (WALL, "wall is 2.4m high, make it 12m", "Synthetic wall, 12m high"), (WALL, "make it 12m, 2.4m high", "Synthetic wall, 12m high")):
            self.assert_refused(MISSED, line, message, text)
        self.assert_refused(MISSED, WALL, "make it high", "Synthetic wall, 12m high", earlier=("make it 12m",))
        for line, message, text in (
                (WALL, "height should be 2.4m", "Synthetic wall, 2.4m high"), (WALL, "height should be 2400", "Synthetic wall, 2400mm high"), (WALL, "height of the wall should be 2.4m", "Synthetic wall, 2.4m high"),
                (WALL, "Height: make it 2.4m", "Synthetic wall, 2.4m high"), (WALL, "make it 2.4m in height", "Synthetic wall, 2.4m high"), (WALL, "thickness should be 18, white", "White synthetic wall, 18mm thick")):
            self.assert_taken(line, message, text)
        # What staff say when Re asks which side it is.
        for reply in ("height", "it is the height", "height pls", "the height of the wall", "I mean the height"):
            self.assert_taken(WALL, reply, "Synthetic wall, 3m high", earlier=("make it 3m",))
        for reply in ("deep red", "2.4m high", "need it high"):
            self.assert_refused(MISSED, WALL, reply, "Synthetic wall, 12m high", earlier=("make it 12m",))
        # The side they say is the one it is.
        for line, asked, text in ((WALL, "height ok, make it 3m", "Synthetic wall, 3m wide"), (DOOR, "change to 900", "Synthetic door, 900mm wide")):
            self.assert_refused(MISSED, line, "high", text, earlier=(asked,))

    def test_a_side_staff_name_is_missed_like_a_size(self):
        white = "White synthetic wall"
        for unit in ("m", "ft"):
            line = {**WALL, "unit": unit}
            for words in ("make it 0.5 {unit} thick, white", "make it 3 {unit} (high), white", "make it 2.4 {unit} (H), white", "make it 2400 (H) and white", "make it 0.5 {unit} thick panels"):
                self.assert_refused(MISSED, line, words.format(unit=unit), white)
            for message, text in (("make it 0.5 {unit} thick, white", "White synthetic wall, 0.5 {unit} thick"), ("make it 2.4 {unit} (H)", "Synthetic wall, 2.4 {unit} H"), ("make it 2400 (H) and white", "White synthetic wall, 2400mm high"),
                                  ("make it 0.5 {unit} thick and 0.5 {unit} deep", "Synthetic wall, 0.5 {unit} thick, 0.5 {unit} deep")):
                self.assert_taken(line, message.format(unit=unit), text.format(unit=unit))
        for message, text in (("make it 3m (high)", "Synthetic wall, 3 panels"), ("make it 0.5m thick and 0.5m deep", "Synthetic wall, 0.5m deep"), ("make it 12m (deep red)", "12m deep red synthetic wall")):
            self.assert_refused(MISSED, WALL, message, text)
        # Another side than staff named is not theirs.
        for line, message, text in ((DOOR, "height should be 900", "Synthetic door, 900mm wide"), (DOOR, "height should be 900", "Synthetic door, width 900mm"), (DOOR, "thickness should be 10", "Synthetic door, 10mm high"), (DOOR, "thickness should be 10", "10 tall synthetic door"), (DOOR, "length should be 900", "Synthetic door, 900mm wide")):
            self.assert_refused(MISSED, line, message, text)
        for message, text in (("thickness should be 18", "Synthetic wall, 18mm long"), ("height should be 2.4m", "Synthetic wall, 2.4m long"), ("height should be 2.4m", "2.4m synthetic wall")):
            self.assert_refused(MISSED, WALL, message, text)
        for message, text in (("height should be 2400", "Synthetic door, 2400mm tall"), ("height should be 2400", "2400mm deep red synthetic door")):
            self.assert_taken(DOOR, message, text)
        self.assert_taken({**DOOR, "text": "Synthetic door, 900mm wide"}, "height should be 2400", "Synthetic door, 900mm wide x 2400mm")
        # The same number for another side, in the next message, is a second thing.
        self.assert_refused(MISSED, DOOR, "900mm wide too", "Synthetic door, 900mm high", earlier=("height should be 900",))
        self.assert_refused(MISSED, DOOR, "in white, 2 nos", "White synthetic door, 2m high", earlier=("height should be 2",))
        self.assert_refused(MISSED, DOOR, "10 pcs high", "Synthetic door, 10mm high", earlier=("height should be 10",))

    def test_a_size_in_front_of_a_word_that_only_begins_like_a_side_is_missed(self):
        for unit in ("m", "ft"):
            line = {**WALL, "unit": unit}
            for words, text in (("deep red", "Deep red synthetic wall"), ("high gloss", "High gloss synthetic wall"), ("w lights", "Synthetic wall with lights"), ("in deep red", "12 {unit} deep red synthetic wall")):
                self.assert_refused(MISSED, line, f"make it 12 {unit} {words}", text.format(unit=unit))
            for message, text in (("make it 2.4 {unit} high", "White synthetic wall"), ("Make it 2.4 {unit} High Now", "Synthetic wall with lights"), ("make it 2.4 {unit} w x 3 {unit} h", "Synthetic wall, framed"),
                                  ("make it 2.4 {unit} high", "Synthetic wall, 2.4 {unit} wide"), ("make it 2.4 {unit} high x 3 {unit} wide", "Synthetic wall, 2.4 {unit} wide"), ("make it 2.4 {unit} high not wide", "Synthetic wall, 2.4 {unit} wide")):
                self.assert_refused(MISSED, line, message.format(unit=unit), text.format(unit=unit))
            for message, text in (("make it 2.4 {unit} high", "Synthetic wall, 2.4 {unit} high"), ("Make it 2.4 {unit} High Now", "Synthetic wall, 2.4 {unit}H"), ("make it 2.4 {unit} w x 3 {unit} h", "Synthetic wall, 2.4 {unit} W x 3 {unit} H"),
                                  ("make it 2.4 {unit} high white", "White synthetic wall, 2.4 {unit} high"), ("make it 1 {unit} wide panels", "Synthetic wall in 1 {unit} wide panels")):
                self.assert_taken(line, message.format(unit=unit), text.format(unit=unit))

    def test_a_line_whose_unit_is_written_out_misses_the_same_sizes(self):
        for unit in ("metres", "metre", "meters", "m."):
            line = {**WALL, "unit": unit}
            for message in (f"make it 12 {unit}, in white", "make it 12m, in white", "make it 12m deep red"):
                self.assert_refused(MISSED, line, message, "White synthetic wall")
            self.assert_refused(MISSED, DOOR, f"make it 12 {unit}, in white", WHITE, unit=unit)
            self.assert_taken(line, "height should be 2.4m", "Synthetic wall, 2.4m high")

    def test_a_side_staff_name_is_read_however_the_answer_writes_it(self):
        for line, message, text in (
                (WALL, "height should be 2.4m, white", "2.4m high white synthetic wall"), (DOOR, "height should be 2400", "Synthetic door, H2400"), (DOOR, "height should be 2400", "Synthetic door, 2400H"),
                (DOOR, "height should be 2400", "2400 high synthetic door"), (DOOR, "width should be 900", "Synthetic door, W900"), ({**WALL, "unit": "ft"}, "height should be 8 ft", "Synthetic wall, 8 ft high")):
            self.assert_taken(line, message, text)
        self.assert_taken({**DOOR, "text": "Synthetic door, 2100mm high"}, "change to 2400", "Synthetic door, 2400 high")
        self.assert_taken(DOOR, "2400mm high", "Synthetic door, 2400mm high", earlier=("height should be 2400",))
        # Another side, another unit, a count, and a size asked for beside the height.
        for line, message, text in (
                (DOOR, "height should be 10", "10 deep red synthetic doors"), (DOOR, "height should be 10", "Synthetic door, 10W"), (WALL, "height should be 10m", "Synthetic wall, 10mm high"),
                (WALL, "height should be 12m", "Synthetic wall, 12m long"), (DOOR, "height should be 10", "Synthetic door, 10 pcs high"), (DOOR, "height should be 2, 2 nos", "Synthetic door, 2m high"),
                (DOOR, "height should be 10, and make it 10", "Synthetic door, 10mm high"), (DOOR, "make it 10, high gloss", "10 high gloss synthetic doors"), (DOOR, "make it 10 (wide ones)", "10 wide synthetic doors"), (DOOR, "make it 10 pcs wide", "Wide synthetic door"),
                (CARPET, "thickness should be 10", "Synthetic carpet, 10 pcs thick"),
                ({**LABOUR, "unit": "days"}, "make it 5", "Synthetic labour, 5 days long")):
            self.assert_refused(MISSED, line, message, text)
        self.assert_refused(MISSED, DOOR, "high", "10 high synthetic doors", earlier=("make it 10",))

    def test_a_length_is_missed_when_the_next_line_names_another_side(self):
        for unit in ("m", "ft"):
            line = {**WALL, "unit": unit}
            for asked in ("make it 12", "length should be 12000", "length should be 12 {unit}", "make it 12 {unit}"):
                for ends in ("\n", "\n\n", "\r\n", "\n- ", " \n  ", "\t", ", ", ". "):
                    message = f"{asked}{ends}height is 2.4 {{unit}}".format(unit=unit)
                    self.assert_refused(MISSED, line, message, f"Synthetic wall, 2.4 {unit} high")
                    self.assert_taken(line, message, f"Synthetic wall, 2.4 {unit} high", quantity=12000 if "000" in asked else 12)
            self.assert_refused(MISSED, line, "- make it 12\n- height is the same", "White synthetic wall")
            self.assert_refused(MISSED, line, "height is 2.4\nmake it 12", "Synthetic wall, 2.4 high")
            # The side on the next line is not the one of this number.
            self.assert_refused(MISSED, line, f"make it 12 {unit}\nheight is fine", f"Synthetic wall, 12 {unit} high")
            self.assert_refused(MISSED, line, f"make it 12 {unit} long", f"Synthetic wall, 12 {unit} long")
            self.assert_taken(line, f"make it 2.4 {unit} high\nin white", f"White synthetic wall, 2.4 {unit} high")
            self.assert_taken(line, f"height should be 2.4 {unit}\nwidth is fine", f"Synthetic wall, 2.4 {unit} high")

    def test_a_number_has_the_side_it_stands_beside(self):
        def sized(text, line=DOOR):
            return {**line, "text": text}
        both = "height and width should be 900"
        for line, message, text in (
                (sized("Synthetic door, 900mm wide 2100mm high"), "width should be 1200", "Synthetic door, 1200mm wide 2100mm high"),
                (sized("Synthetic door, 900mm wide 2100mm high"), "height should be 2400", "Synthetic door, 900mm wide 2400mm high"),
                (sized("Synthetic counter, 1000mmW 500mmD 1000mmH"), "width should be 1200", "Synthetic counter, 1200mmW 500mmD 1000mmH"),
                (sized("Synthetic counter, 1000W 500D 1000H"), "width should be 1200", "Synthetic counter, 1200W 500D 1000H"),
                (sized("Synthetic counter, width: 900mm height: 2100mm"), "width should be 1200", "Synthetic counter, width: 1200mm height: 2100mm"),
                (sized("Synthetic counter, width 900mm height 2100mm"), "height should be 2400", "Synthetic counter, width 900mm height 2400mm"),
                (sized("Synthetic wall, 2.1m high 100mm thick", WALL), "height should be 2.4m", "Synthetic wall, 2.4m high 100mm thick"),
                (DOOR, "width should be 1200", "1200mm wide synthetic door full height"), (DOOR, "height should be 2400", "Synthetic door, 2400 millimetres high"), (DOOR, both, "Synthetic door, 900mm high and wide"), (DOOR, both, "900mm wide and high, synthetic door")):
            self.assert_taken(line, message, text)
        # Given to another side than staff named.
        for line, message, text in (
                (sized("Synthetic door, 600mm wide 2100mm high"), "height should be 900", "Synthetic door, 900mm wide 2100mm high"),
                (sized("Synthetic door, width 600mm height 2100mm"), "height should be 900", "Synthetic door, width 900mm height 2100mm"),
                (sized("Synthetic door, width 600mm, height 2100mm"), "depth should be 900", "Synthetic door, width 900mm, height 2100mm"),
                (sized("Synthetic door, width: 600mm height: 2100mm"), "height should be 900", "Synthetic door, width: 600mm depth 900mm height: 2100mm"),
                (sized("Synthetic door, width 600mm height 2000mm depth 300mm"), "depth should be 2100", "Synthetic door, width 600mm height 2100mm depth 300mm"),
                (sized("Synthetic door with 2 locks height 2000mm width 900mm"), "width should be 2100", "Synthetic door with 2 locks height 2100mm width 900mm"),
                (sized("Synthetic door, 600mm wide 2100mm"), "height should be 900", "Synthetic door, 900mm wide 2100mm"),
                (sized("Synthetic wall 5m long", WALL), "height should be 2400", "2400mm wide synthetic wall 5m long"),
                (DOOR, "height should be 900", "Synthetic door, 900mm wide and deep"), (DOOR, both, "Synthetic door, 900mm deep"), (DOOR, both, "Synthetic door, 900mm high and wide panels")):
            self.assert_refused(MISSED, line, message, text)

    def test_a_length_is_missed_in_every_spelling_of_its_unit(self):
        metres, feet = ("m", "lm", "mtr", "mtrs", "metres", "running metres", "linear metre"), ("ft", "feet", "foot")
        for spellings in (metres, feet):
            for unit in spellings:
                line = {**WALL, "unit": unit}
                for typed in spellings:
                    for message in (f"make it 12 {typed}, in white", f"length should be 12{typed}, white"):
                        self.assert_refused(MISSED, line, message, "White synthetic wall")
                    self.assert_taken(line, f"make it 12 {typed}, in white", "White synthetic wall", quantity=12)
                    self.assert_taken(line, f"height should be 3 {typed}", f"Synthetic wall, 3 {typed} high")
                    self.assert_taken(line, f"height should be 3 {typed}", f"Synthetic wall, 3 {typed}H")

    def test_a_length_is_missed_however_staff_change_it(self):
        for unit in ("m", "ft"):
            line = {**WALL, "unit": unit}
            for asked in ("change length to 12", "increase the length to 12", "length to 12000", "pls change length to 12 {unit}"):
                self.assert_refused(MISSED, line, asked.format(unit=unit) + ", in white", "White synthetic wall")
                self.assert_taken(line, asked.format(unit=unit) + ", in white", "White synthetic wall", quantity=12000 if "000" in asked else 12)
        self.assert_taken({**DOOR, "text": "Synthetic door, 1000mm long x 500mm deep"}, "change length to 1200", "Synthetic door, 1200mm long x 500mm deep")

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
        # What is asked for in another clause asks for no hour.
        for message in ("make it white, open 9 to 5", "need it white. open 9 to 5"):
            self.assert_refused(UNSTATED, DOOR, message, f"{WHITE}, open 9 to 5", quantity=9)

    def test_a_size_that_looks_like_an_hour_is_still_taken(self):
        for line, message, size in (
                (DOOR, "change 9 to 5", 5), (DOOR, "qty 9 to 5", 5), ({**DOOR, "quantity": 9}, "9 to 5", 5), (DOOR, "9 to 5 panels", 5), (DOOR, "10 to 8 pcs", 8), (DOOR, "5 to 9", 9),
                (DOOR, "make it 22.00", 22), (CARPET, "revised area from 22.00", 22), (CARPET, "area from 30.00 to 22.50", 22.5), (DOOR, "from 22.00 sqm", 22),
                (WALL, "length at 12.50", 12.5), (WALL, "length after 12.50", 12.5), ({**WALL, "unit": "m run"}, "length from 21.00", 21),
                (LABOUR, "1200 hrs", 1200), (DOOR, "make it 1200 hrs", 1200), (DOOR, "qty 5 - 9am setup", 5), (DOOR, "make it 2200 x 900", 2200)):
            self.assert_taken(line, message, line["text"], quantity=size)


if __name__ == "__main__":
    unittest.main()
