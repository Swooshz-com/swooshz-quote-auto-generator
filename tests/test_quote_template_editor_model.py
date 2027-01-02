"""The Quote Templates editor model (webapp/static/app.js) against the Python reader it mirrors.

Each scenario makes edits through the page's own model in node, then the edited definition goes to
scripts/quote_template.read_quote_template: the editor must report a problem exactly when the reader
refuses, so staff never save a layout the server turns away, nor see a warning the server would not give.
"""
import json
import shutil
import subprocess
import unittest
from pathlib import Path

from scripts import generate_quote, quote_template
from tests.quote_template_support import standard_in_calibri_13

ROOT = Path(__file__).resolve().parents[1]
TABLE = {"type": "item_table"}
TOTALS = {"type": "totals"}


def opened(definition):
    """The definition as the editor opens it: quote details showing several fields become one block per
    field, each on the row it printed on (blank rows dropped)."""
    result = json.loads(json.dumps(definition))
    blocks = []
    for block in result["blocks"]:
        shown = [field for field in block.get("fields", []) if field != "blank"]
        if block["type"] != "quote_details" or len(shown) < 2:
            blocks.append(block)
            continue
        blocks.extend({**block, "row": block["row"] + offset, "rows": 1, "fields": [field]}
                      for offset, field in enumerate(block["fields"]) if field != "blank")
    result["blocks"] = blocks
    return result


def reader_accepts(definition):
    try:
        quote_template.read_quote_template(definition)
    except quote_template.QuoteTemplateError:
        return False
    return True


@unittest.skipUnless(shutil.which("node"), "node is required for the editor model harness")
class QuoteTemplateEditorModelTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.standard = quote_template.load_standard_quote_template()
        cls.opened = opened(cls.standard)

    def run_scenarios(self, scenarios, definition=None):
        completed = subprocess.run(
            [shutil.which("node"), "tests/quote_template_editor_harness.cjs"],
            input=json.dumps({"definition": definition or self.standard, "scenarios": scenarios}),
            cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=60,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr[-3000:])
        results = json.loads(completed.stdout)
        for result in results:
            with self.subTest(scenario=result["name"]):
                self.assertTrue(result["keysFollowBlocks"])
                self.assertEqual(not result["problems"], reader_accepts(result["definition"]),
                                 f"model problems {result['problems']} disagree with the reader")
        return {result["name"]: result for result in results}

    def test_standard_has_no_problems_and_the_same_page_fit_as_the_reader(self):
        result = self.run_scenarios([{"name": "untouched", "ops": []}])["untouched"]
        self.assertEqual(result["problems"], [])
        self.assertEqual(result["definition"], self.opened)
        theme, page, grid = self.standard["theme"], self.standard["page"], self.standard["grid"]
        self.assertEqual(result["printScale"], quote_template.print_scale(page, grid, theme))
        self.assertEqual(result["printableRows"], quote_template.printable_rows_per_page(page, grid, theme))

    def test_the_quote_date_and_project_title_open_as_two_blocks_that_move_apart(self):
        """Owner decision (#167, 13 Dec): the date and the title are two blocks, each moved on its own."""
        title = {"type": "quote_details", "field": "project_title"}
        results = self.run_scenarios([
            {"name": "opened", "ops": []},
            {"name": "title moves", "ops": [["setCol", title, 4], ["setRow", title, 1]]},
            {"name": "title onto the date", "ops": [["setRow", title, 16]]},
        ])

        def details(name):
            return [(b["row"], b["rows"], b["col"], b["fields"])
                    for b in results[name]["definition"]["blocks"] if b["type"] == "quote_details"]

        self.assertEqual(details("opened"), [(16, 1, 1, ["quote_date"]), (18, 1, 1, ["project_title"])])
        self.assertEqual(details("title moves"), [(16, 1, 1, ["quote_date"]), (1, 1, 4, ["project_title"])])
        self.assertEqual(results["title moves"]["problems"], [])
        self.assertEqual([p["text"] for p in results["title onto the date"]["problems"]],
                         ["Quote date and Project title overlap at the top of the page."])
        # A block that already shows one field, or a definition saved split, opens unchanged.
        split = json.loads(json.dumps(results["title moves"]["definition"]))
        self.assertEqual(self.run_scenarios([{"name": "again", "ops": []}], split)["again"]["definition"], split)

    def test_moving_a_block_changes_only_the_order_below_the_top_section(self):
        results = self.run_scenarios([
            {"name": "terms up twice", "ops": [["moveInOrder", {"type": "terms"}, -1], ["moveInOrder", {"type": "terms"}, -1]]},
            {"name": "first block up", "ops": [["moveInOrder", TABLE, -1]]},
            {"name": "last block down", "ops": [["moveInOrder", {"type": "acceptance"}, 1]]},
            {"name": "header block", "ops": [["moveInOrder", {"type": "logo"}, 1]]},
            {"name": "totals above table", "ops": [["moveInOrder", TOTALS, -1]]},
        ])
        self.assertEqual(results["terms up twice"]["returned"], [True, True])
        self.assertEqual(results["terms up twice"]["bodyOrder"][:4], ["item_table", "terms", "totals", "free_text"])
        self.assertEqual(results["terms up twice"]["problems"], [])
        for name in ("first block up", "last block down", "header block"):
            self.assertEqual(results[name]["returned"], [False], name)
            self.assertEqual(results[name]["definition"], self.opened, name)
        self.assertIn("Totals must come after the item table. Move it down.",
                      [problem["text"] for problem in results["totals above table"]["problems"]])

    def test_adding_and_renaming_a_table_column(self):
        """Owner decision (#167, 13 Dec): a new table column goes beside its neighbour in the usual order. When
        that page column is taken, a new page column goes in there and the rest of the page moves one right."""
        results = self.run_scenarios([
            {"name": "unit", "ops": [["addTableColumn", TABLE]]},
            {"name": "unit then unit price", "ops": [["addTableColumn", TABLE], ["addTableColumn", TABLE]]},
            {"name": "into a free page column", "ops": [["setSpan", TABLE, 6],
                                                        ["setTableColumnCol", TABLE, {"type": "item_table", "column": "amount"}, 6],
                                                        ["addTableColumn", TABLE], ["addTableColumn", TABLE]]},
            {"name": "item number into the free first column", "ops": [["removeTableColumn", TABLE, "position"],
                                                                       ["addTableColumn", TABLE]]},
            {"name": "full page", "ops": [["addGridColumn"], ["addGridColumn"], ["addGridColumn"], ["addTableColumn", TABLE]]},
            {"name": "full page with a free column", "ops": [["addGridColumn"], ["addGridColumn"], ["addGridColumn"],
                                                             ["setSpan", TABLE, 6], ["addTableColumn", TABLE]]},
            {"name": "add every kind", "ops": [["addTableColumn", TABLE], ["addTableColumn", TABLE], ["addTableColumn", TABLE]]},
            {"name": "quantity into column B", "ops": [["removeTableColumn", TABLE, "quantity"],
                                                       ["setTableColumnCol", TABLE, {"type": "item_table", "column": "description"}, 2],
                                                       ["addTableColumn", TABLE]]},
        ])

        def table_of(name):
            return next(block for block in results[name]["definition"]["blocks"] if block["type"] == "item_table")

        def place(name, block_type):
            block = next(item for item in results[name]["definition"]["blocks"] if item["type"] == block_type)
            return block["col"], block["span"]

        unit = results["unit"]
        self.assertEqual(unit["returned"], [""])
        self.assertEqual(unit["problems"], [])
        columns = unit["definition"]["grid"]["columns"]
        self.assertEqual(len(columns), 10)
        self.assertEqual(columns[2], {"width": 10, "hidden": False})
        self.assertEqual(columns[3:], self.standard["grid"]["columns"][2:])
        self.assertEqual(place("unit", "item_table"), (1, 6))
        self.assertEqual([(c["key"], c["col"], c["span"]) for c in table_of("unit")["columns"]],
                         [("position", 1, 1), ("quantity", 2, 1), ("unit", 3, 1), ("description", 4, 2), ("amount", 6, 1)])
        totals = next(block for block in unit["definition"]["blocks"] if block["type"] == "totals")
        self.assertEqual((totals["col"], totals["span"], totals["label_col"], totals["currency_col"]), (5, 3, 5, 7))
        # Blocks across column C widen; blocks right of it move over, so each keeps the same page columns.
        self.assertEqual(place("unit", "client_details"), (1, 4))
        self.assertEqual(place("unit", "logo"), (10, 1))
        self.assertEqual(place("unit", "signature"), (2, 4))
        self.assertEqual(place("unit", "acceptance"), (6, 5))
        self.assertEqual(place("unit", "free_text"), (1, 10))
        # The page is a column wider, so it prints a little smaller (about 7 %).
        untouched = self.run_scenarios([{"name": "untouched", "ops": []}])["untouched"]
        self.assertAlmostEqual(unit["printScale"] / untouched["printScale"], 130 / 140, places=6)

        self.assertEqual([(c["key"], c["col"]) for c in table_of("unit then unit price")["columns"]],
                         [("position", 1), ("quantity", 2), ("unit", 3), ("description", 4), ("unit_price", 6), ("amount", 7)])
        self.assertEqual(len(results["unit then unit price"]["definition"]["grid"]["columns"]), 11)
        self.assertEqual(results["unit then unit price"]["problems"], [])
        # The unit price's place (after the description) is a free page column: no new page column.
        free = results["into a free page column"]
        self.assertEqual(len(free["definition"]["grid"]["columns"]), 10)
        self.assertEqual([(c["key"], c["col"]) for c in table_of("into a free page column")["columns"]],
                         [("position", 1), ("quantity", 2), ("unit", 3), ("description", 4), ("unit_price", 6), ("amount", 7)])
        # Item number comes first: into the free page column before the quantity, else a new one the table takes in.
        self.assertEqual([(c["key"], c["col"]) for c in table_of("item number into the free first column")["columns"]],
                         [("position", 1), ("quantity", 2), ("description", 3), ("amount", 5)])
        self.assertEqual(len(results["item number into the free first column"]["definition"]["grid"]["columns"]), 9)
        starts_at_quantity = json.loads(json.dumps(self.standard))
        table = next(block for block in starts_at_quantity["blocks"] if block["type"] == "item_table")
        table.update({"col": 2, "span": 4})
        table["columns"] = [column for column in table["columns"] if column["key"] != "position"]
        first = self.run_scenarios([{"name": "first", "ops": [["addTableColumn", TABLE]]}], starts_at_quantity)["first"]
        self.assertEqual(first["problems"], [])
        first = next(block for block in first["definition"]["blocks"] if block["type"] == "item_table")
        self.assertEqual((first["col"], first["span"]), (2, 5))
        self.assertEqual([(c["key"], c["col"]) for c in first["columns"]],
                         [("position", 2), ("quantity", 3), ("description", 4), ("amount", 6)])
        self.assertEqual(results["full page"]["returned"][-1],
                         "No free page column inside the table, and the page already has 12 columns. "
                         "Widen the table or remove a column first.")
        self.assertEqual(len(results["full page"]["definition"]["grid"]["columns"]), 12)
        self.assertEqual([(c["key"], c["col"]) for c in table_of("full page with a free column")["columns"]],
                         [("position", 1), ("quantity", 2), ("description", 3), ("amount", 5), ("unit", 6)])
        self.assertEqual(results["add every kind"]["returned"][-1], "Every kind of column is already in the table.")
        # A new column B: the client details' indented lines stay on their column (now C).
        client = next(b for b in results["quantity into column B"]["definition"]["blocks"] if b["type"] == "client_details")
        self.assertEqual((client["col"], client["span"], client["indent_cols"]), (1, 4, 2))
        self.assertEqual([(c["key"], c["col"]) for c in table_of("quantity into column B")["columns"]],
                         [("position", 1), ("quantity", 2), ("description", 3), ("amount", 6)])
        added = results["unit"]
        # A renamed heading is plain text; formula-like or hidden characters are refused by both sides.
        renamed = json.loads(json.dumps(added["definition"]))
        next(c for c in next(b for b in renamed["blocks"] if b["type"] == "item_table")["columns"] if c["key"] == "unit")["label"] = "Units"
        hidden = json.loads(json.dumps(renamed))
        next(c for c in next(b for b in hidden["blocks"] if b["type"] == "item_table")["columns"] if c["key"] == "unit")["label"] = "Units​"
        self.assertEqual(self.run_scenarios([{"name": "renamed", "ops": []}], renamed)["renamed"]["problems"], [])
        hidden_result = self.run_scenarios([{"name": "hidden", "ops": []}], hidden)["hidden"]
        self.assertEqual([p["text"] for p in hidden_result["problems"]],
                         ["The unit column heading has a hidden character. Retype it."])

    def test_a_new_page_column_says_when_the_contact_lines_could_not_keep_their_place(self):
        """The indent goes to 3 columns. A page column put inside one of 3 moved the contact's name and title one column to
        the left, and nothing said so."""
        add_quantity = [["removeTableColumn", TABLE, "quantity"],
                        ["setTableColumnCol", TABLE, {"type": "item_table", "column": "description"}, 2], ["addTableColumn", TABLE]]

        def added(indent, fields=None):
            """Adds a page column B with the contact's lines `indent` columns in; what the editor says and where they start."""
            definition = json.loads(json.dumps(self.standard))
            client = next(block for block in definition["blocks"] if block["type"] == "client_details")
            client.update({"span": 4, "indent_cols": indent, **({"fields": fields} if fields else {})})
            result = self.run_scenarios([{"name": "one", "ops": add_quantity}], definition)["one"]
            self.assertEqual((result["problems"], len(result["definition"]["grid"]["columns"])), ([], 10))
            client = next(block for block in result["definition"]["blocks"] if block["type"] == "client_details")
            return result["returned"][-1], client["col"] + client["indent_cols"]

        moved = ("The attention name and title in Client details now start in column D, one column further left. "
                 "They can be set in by at most 3 columns.")
        self.assertEqual(added(3), (moved, 4))
        self.assertEqual(added(3, ["client_name", "client_address"]), ("", 4))  # nothing stands there
        # Room for one more: the lines stay on their own page column, now one further along.
        self.assertEqual([added(indent) for indent in (0, 1, 2)], [("", 1), ("", 3), ("", 4)])

    def test_required_columns_cannot_be_removed(self):
        results = self.run_scenarios([
            {"name": "description", "ops": [["removeTableColumn", TABLE, "description"]]},
            {"name": "amount", "ops": [["removeTableColumn", TABLE, "amount"]]},
            {"name": "quantity", "ops": [["removeTableColumn", TABLE, "quantity"]]},
            {"name": "missing", "ops": [["removeTableColumn", TABLE, "unit"]]},
        ])
        for name in ("description", "amount", "missing"):
            self.assertEqual(results[name]["returned"], [False], name)
            self.assertEqual(results[name]["definition"], self.opened, name)
        self.assertEqual(results["quantity"]["returned"], [True])
        table = next(block for block in results["quantity"]["definition"]["blocks"] if block["type"] == "item_table")
        self.assertEqual([column["key"] for column in table["columns"]], ["position", "description", "amount"])

    def test_moving_sideways_carries_table_columns_and_totals_labels(self):
        results = self.run_scenarios([
            {"name": "totals right", "ops": [["setCol", TOTALS, 5]]},
            {"name": "table right", "ops": [["setCol", TABLE, 2]]},
            {"name": "narrow table", "ops": [["setSpan", TABLE, 3]]},
        ])
        # The label would land on the amount column (E), so it takes the free column F; the currency would
        # land on hidden column G and there is no other free column, so Totals cannot sit there and says why.
        totals = next(b for b in results["totals right"]["definition"]["blocks"] if b["type"] == "totals")
        self.assertEqual((totals["col"], totals["label_col"], totals["currency_col"]), (5, 6, 7))
        self.assertIn("The totals label or currency is on a hidden column. Show that column or move Totals.",
                      [p["text"] for p in results["totals right"]["problems"]])
        table = next(b for b in results["table right"]["definition"]["blocks"] if b["type"] == "item_table")
        self.assertEqual([(c["key"], c["col"]) for c in table["columns"]],
                         [("position", 2), ("quantity", 3), ("description", 4), ("amount", 6)])
        narrow = next(b for b in results["narrow table"]["definition"]["blocks"] if b["type"] == "item_table")
        self.assertTrue(all(c["col"] + c["span"] - 1 <= 3 for c in narrow["columns"]))
        # Each of these is either fine or reported; the harness already checked the reader agrees.
        self.assertTrue(results["narrow table"]["problems"])

    def test_totals_move_wherever_its_label_currency_and_amount_fit(self):
        """Owner UAT (#167, 26 Nov): Totals could not be moved even where it looked right. Moving it used to
        carry the label and currency by the same distance, so one landed on the amount column. Now each keeps
        or takes a free printing column inside Totals."""
        results = self.run_scenarios([
            {"name": "left", "ops": [["setCol", TOTALS, 3]]},
            {"name": "left and back", "ops": [["setCol", TOTALS, 3], ["setCol", TOTALS, 4]]},
            {"name": "wider then right", "ops": [["setColumnHidden", 6, False], ["setSpan", TOTALS, 4], ["setCol", TOTALS, 5]]},
            {"name": "narrow", "ops": [["setSpan", TOTALS, 2]]},
            {"name": "amount moved under the currency", "ops": [["setSpan", TABLE, 6],
                                                                ["setTableColumnCol", TABLE, {"type": "item_table", "column": "amount"}, 6]]},
        ])

        def place(name):
            totals = next(b for b in results[name]["definition"]["blocks"] if b["type"] == "totals")
            return totals["col"], totals["span"], totals["label_col"], totals["currency_col"]

        # C to E: label C, currency D (it would have been on the amount column E), amount E.
        self.assertEqual(place("left"), (3, 3, 3, 4))
        self.assertEqual(results["left"]["problems"], [])
        self.assertEqual(results["left and back"]["definition"], self.opened)
        # With G shown, Totals E to H moves its label off the amount column E; the currency stays on G.
        self.assertEqual(place("wider then right"), (5, 4, 6, 7))
        self.assertEqual(results["wider then right"]["problems"], [])
        # Two columns hold the amount and the label only: nothing moves, and the list says why.
        self.assertEqual(place("narrow"), (4, 2, 4, 6))
        self.assertIn("Totals is too narrow for its label and currency. Make it span more columns.",
                      [p["text"] for p in results["narrow"]["problems"]])
        # The amount moved onto the currency's column (F): the currency takes the free column E.
        self.assertEqual(place("amount moved under the currency"), (4, 3, 4, 5))

    def test_page_column_edits_and_their_problems(self):
        results = self.run_scenarios([
            {"name": "narrow description", "ops": [["setColumnWidth", 2, 20]]},
            {"name": "hide every column", "ops": [["setColumnHidden", index, True] for index in range(9)]},
            {"name": "remove used column", "ops": [["removeGridColumn"]]},
            {"name": "add page column", "ops": [["addGridColumn"]]},
            {"name": "hide column I", "ops": [["setColumnHidden", 8, True]]},
        ])
        # A narrower page prints larger, so fewer rows fit than the layout needs.
        self.assertEqual([p["text"] for p in results["narrow description"]["problems"]],
                         ["At this text size and column width the page holds 38 rows, fewer than this layout needs (49). "
                          "Use smaller text or narrower columns."])
        hide = results["hide every column"]["returned"]
        self.assertEqual(hide[-1], False)  # the last printing column cannot be hidden
        self.assertEqual(results["remove used column"]["returned"],
                         ["Column I is used by Logo, Company details, Free text, Terms, Notes, Acceptance. Move them first."])
        self.assertEqual(results["add page column"]["returned"], [""])
        self.assertEqual(len(results["add page column"]["definition"]["grid"]["columns"]), 10)
        self.assertIn("Logo is only on hidden columns, so it would not print. Move it to a column that prints.",
                      [p["text"] for p in results["hide column I"]["problems"]])

    def cut_headings(self, standard=None, **labels):
        """The headings the editor names as cut when the item table of Standard, or of `standard`, has these labels."""
        definition = json.loads(json.dumps(standard or self.standard))
        for column in next(block for block in definition["blocks"] if block["type"] == "item_table")["columns"]:
            column["label"] = labels.get(column["key"], column["label"])
        return self.run_scenarios([{"name": "one", "ops": []}], definition)["one"]["cutHeadings"]

    def test_a_heading_the_print_cuts_is_named(self):
        """The editor said "Ready to save" and nothing else."""
        self.assertEqual(self.cut_headings(), [], "the built-in Standard's own")
        before = quote_template.read_quote_template(standard_in_calibri_13())
        # Bold Calibri 13, in columns measured in Calibri 13. Excel's print holds about 67 points centred in Quantity's column, and about 37 on the left of
        # Pos.'s. Widths read from the font files, not from the code.
        for labels, cut in (
            ({"position": "Position number in this quote", "quantity": "Quantity of the items ordered!"}, ["position", "quantity"]),
            ({"quantity": "Quantity (sqm)"}, ["quantity"]),  # 81.4 points
            ({"quantity": "UNITS & QTY"}, ["quantity"]),  # 70.2 points: capitals are wider than small letters
            ({"quantity": "Units & Qty"}, []),
            ({"position": "Pos. no."}, ["position"]),  # 42.9 points
            ({"position": "Position"}, ["position"]),  # 44.0 points
            # Printed whole by Excel.
            ({"quantity": "COMMENTS"}, []),  # 65.9 points
            ({"quantity": "No. of items"}, []),  # 66.0 points
            ({"quantity": "UNIT & QTY"}, []),  # 64.1 points
            ({"position": "ITEMS"}, []),  # 33.8 points
            ({"quantity": "AMOUNT"}, []),  # 51.5 points
            ({}, []),
            ({"quantity": ""}, []),
            ({"amount": "Estimated amount for this quote"}, []),  # runs on into the empty cell on its left
        ):
            with self.subTest(labels=labels):
                self.assertEqual(self.cut_headings(before, **labels), cut)

    def notes(self, change, standard=None):
        """What the editor says about the print of Standard, or of `standard`, changed this way. Nothing of it stops a save."""
        definition = json.loads(json.dumps(standard or self.standard))
        change({block["type"]: block for block in definition["blocks"]}, definition)
        definition = quote_template.read_quote_template(definition)
        result = self.run_scenarios([{"name": "one", "ops": []}], definition)["one"]
        self.assertEqual(result["problems"], [])
        self.assertEqual(result["smallestPrintPt"], generate_quote.SMALLEST_UNIT_WORD_PT)
        return result["printNotes"]

    def test_an_amount_column_too_narrow_for_a_large_total_is_named(self):
        """A total over a million printed at 3 to 4 points in a column 4 wide, and the editor said nothing."""
        earlier = quote_template.read_quote_template(standard_in_calibri_13())
        note = "A total over a million would print smaller than 6 points in the {} column. Widen column E."

        def amount(width, label="Estimate", span=1, **style):
            def change(blocks, definition):
                columns = definition["grid"]["columns"]
                columns[3]["width"] += columns[4]["width"] - width
                columns[4]["width"] = width
                column = next(column for column in blocks["item_table"]["columns"] if column["key"] == "amount")
                column.update(label=label, span=span)
                blocks["item_table"]["span"] += span - 1
                blocks["totals"].setdefault("style", {}).update(style)
            return change

        self.assertEqual(self.notes(amount(15.5)), [])
        for width, standard, named in ((4, None, True), (5.5, earlier, True), (6, earlier, False), (6.75, None, True), (7.5, None, False)):
            with self.subTest(width=width, earlier=standard is earlier):
                self.assertEqual(self.notes(amount(width), standard), [note.format("Estimate")] if named else [])
        # As the Excel prints it there: at 6 points and more where the editor says nothing, smaller where it speaks.
        for width, standard, named in ((5.5, earlier, True), (6, earlier, False), (6.75, self.standard, True), (7.5, self.standard, False)):
            room = width * quote_template.width_unit_points(standard["theme"]) - quote_template.CELL_TEXT_PADDING_POINTS
            size = room / sum(quote_template.text_em(letter, "Calibri", True) for letter in "1,000,000.00")
            self.assertEqual(size < 6, named, size)
        self.assertEqual(self.notes(amount(5.5, label=""), earlier), [note.format("Amount")])
        self.assertEqual(self.notes(amount(6, font="Arial"), earlier), [note.format("Estimate")], "Arial's digits are wider")

        def first_of_two(blocks, definition):
            amount(5, span=2)(blocks, definition)
            blocks["totals"].update(col=3, span=4, label_col=3, currency_col=4)
        self.assertEqual(self.notes(first_of_two, earlier), [note.format("Estimate")], "the amount prints in its first page column only")

    def test_a_date_block_too_narrow_for_the_longest_date_is_named(self):
        earlier = quote_template.read_quote_template(standard_in_calibri_13())

        def date(width, **block):
            def change(blocks, definition):
                columns = definition["grid"]["columns"]
                columns[2]["width"] += columns[1]["width"] - width
                columns[1]["width"] = width
                at = definition["blocks"].index(blocks["quote_details"])
                definition["blocks"][at:at + 1] = [
                    {**blocks["quote_details"], "fields": ["quote_date"], "rows": 1, "col": 2, "span": 1, **block},
                    {**blocks["quote_details"], "fields": ["project_title"], "rows": 1, "row": 18},
                ]
                quantity = next(column for column in blocks["item_table"]["columns"] if column["key"] == "quantity")
                blocks["item_table"]["columns"].remove(quantity)
            return change

        note = "The quote date would print smaller than 6 points in its block. Let it span more columns or widen column B."
        for width, standard, named in ((8, earlier, True), (8.5, earlier, False), (10, None, True), (10.5, None, False)):
            with self.subTest(width=width, earlier=standard is earlier):
                self.assertEqual(self.notes(date(width), standard), [note] if named else [])
        self.assertEqual(self.notes(date(8, span=2), earlier), [], "two columns have room for it")
        self.assertEqual(self.notes(date(8.5, style={"bold": True, "size_pt": 13, "font": "Arial"}), earlier), [note])

    def test_free_text_the_print_cuts_at_the_top_is_named(self):
        """A line wider than its block was cut at the block's last column, and the editor said "Ready to save"."""
        line = "Prices are valid for thirty days only and exclude the organiser fees"
        note = ('The free text "Prices are valid for thirty days only an..." is wider than its block and will be cut in print. '
                "Let the block span more columns or widen one of them.")

        def text(*lines, heading="", hidden=(), **block):
            def change(blocks, definition):
                for number in hidden:
                    definition["grid"]["columns"][number - 1]["hidden"] = True
                at = definition["blocks"].index(blocks["item_table"])
                definition["blocks"].insert(at, {
                    "type": "free_text", "area": "header", "row": 14, "rows": max(1, len(lines) + bool(heading)), "col": 1, "span": 2,
                    "heading": heading, "lines": list(lines), "style": {"size_pt": 13}, **block})
            return change

        self.assertEqual(self.notes(text(line)), [note])
        self.assertEqual(self.notes(text("Valid 30 days", line)), [note], "the line that is cut is named")
        self.assertEqual(self.notes(text("Valid 30 days", heading="Prices and terms", span=2)), ['The free text "Prices and terms" is wider than its block '
                         "and will be cut in print. Let the block span more columns or widen one of them."], "a heading prints bold")
        self.assertEqual(self.notes(text("Valid 30 days", "Prices and terms")), [], "the same words as a line have room")
        self.assertEqual(self.notes(text(line, span=3)), [], "three columns have room")
        self.assertEqual(self.notes(text(line, span=1)), [], "in one column it runs on into the empty cells beside it")
        # Up to the company details in column I it runs on; the date beside it stops it.
        self.assertEqual(self.notes(text(line * 2, span=1)), [note])

        def beside_the_date(blocks, definition):
            text(line, span=1, row=15)(blocks, definition)
            at = definition["blocks"].index(blocks["quote_details"])
            definition["blocks"][at:at + 1] = [
                {**blocks["quote_details"], "fields": ["quote_date"], "rows": 1, "row": 15, "col": 3, "span": 1},
                {**blocks["quote_details"], "fields": ["project_title"], "rows": 1, "row": 18},
            ]
        self.assertEqual(self.notes(beside_the_date), [note])
        # F with the hidden G and H holds no more than F does.
        self.assertEqual(self.notes(text("Valid for thirty days", col=6, span=3)), ['The free text "Valid for thirty days" is wider than its block '
                         "and will be cut in print. Let the block span more columns or widen one of them."])

    def test_what_the_print_cuts_is_said_one_after_the_other(self):
        def change(blocks, definition):
            columns = definition["grid"]["columns"]
            columns[3]["width"] += columns[4]["width"] - 6
            columns[4]["width"] = 6
            next(column for column in blocks["item_table"]["columns"] if column["key"] == "quantity")["label"] = "Quantity of the items ordered!"
            at = definition["blocks"].index(blocks["quote_details"])
            definition["blocks"][at:at + 1] = [
                {**blocks["quote_details"], "fields": ["quote_date"], "rows": 1, "col": 5, "span": 1},
                {**blocks["quote_details"], "fields": ["project_title"], "rows": 1, "row": 18},
                {"type": "free_text", "area": "header", "row": 14, "rows": 1, "col": 1, "span": 2, "heading": "", "lines": ["A line that is wider than two columns"]},
            ]
        self.assertEqual([note.split(" ")[1] for note in self.notes(change)], ["heading", "total", "quote", "free"])

    def test_the_editor_measures_a_text_as_the_excel_does(self):
        more_letters = "".join(chr(code) for start, end in ((0xA1, 0x17F), (0x370, 0x4FF), (0x5D0, 0x66C), (0x900, 0x97F), (0xB80, 0xBFF), (0xE00, 0xE5F), (0x2010, 0x2270)) for code in range(start, end))
        printable = "".join(chr(code) for code in range(32, 127))
        samples = [[text, font, bold] for font in ("Calibri", "Arial") for bold in (False, True) for text in (*printable, "Pos.\u00a0No", "Gr\u00f6\u00dfe", "e\u0301", "\u6570\u91cf", "\U0001f600", "", *more_letters)]
        completed = subprocess.run(
            [shutil.which("node"), "tests/quote_template_editor_harness.cjs"],
            input=json.dumps({"definition": self.standard, "scenarios": [], "textEm": samples}),
            cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=60,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr[-3000:])
        for (text, font, bold), width in zip(samples, json.loads(completed.stdout), strict=True):
            with self.subTest(text=text, font=font, bold=bold):
                self.assertAlmostEqual(width, sum(quote_template.text_em(character, font, bold) for character in text))


if __name__ == "__main__":
    unittest.main()
