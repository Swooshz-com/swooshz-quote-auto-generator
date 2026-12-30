"""The answer to pricing submitted rows names the ones it leaves out, so the page can tell it from a cut one (#209).
The page's side is tests/test_bad_answers_browser.py. Synthetic data only."""
import unittest

from webapp import server


def row(line_id):
    return {"source_basis_line_id": line_id, "description": "Synthetic row"}


class LineItemAnswerTest(unittest.TestCase):
    def answer(self, submitted, priced):
        return server.normalized_line_items_answer({"line_items": submitted}, priced)

    def test_a_whole_answer_names_nothing(self):
        rows = [row("carpet"), row("counter")]
        self.assertEqual(self.answer(rows, rows[::-1]), {"status": "normalized", "line_items": rows[::-1]})

    def test_rows_left_out_are_named_as_often_as_they_were_sent(self):
        sent = [row("carpet"), row("note"), row("note"), row(None), {"description": "No id"}, "not a row"]
        self.assertEqual(self.answer(sent, [row("carpet"), row("note")])["unquoted_line_ids"], ["", "", "", "note"])

    def test_rows_the_server_adds_are_not_named(self):
        self.assertNotIn("unquoted_line_ids", self.answer([row("carpet")], [row("carpet"), row("added")]))

    def test_a_request_without_rows_is_answered(self):
        self.assertEqual(server.normalized_line_items_answer({}, []), {"status": "normalized", "line_items": []})


if __name__ == "__main__":
    unittest.main()
