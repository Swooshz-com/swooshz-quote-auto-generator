"""Standard service rows offered on every new Quote Basis (#363), run through the production page code."""

import copy
import json
import os
import subprocess
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

from tests import test_webapp as existing
from webapp import server as webapp

PM = "standard-project-management-fee"
WASTE = "standard-waste-disposal"


def line(line_id, text, *, tag="Include", quantity=1, unit="nos"):
    return {"id": line_id, "tag": tag, "text": text, "quantity": quantity, "unit": unit, "confidence": 80}


def row(line_id, section, description, keyword, *, quantity=1, unit="nos", price=None):
    item = {
        "section": section, "description": description, "quantity": quantity, "unit": unit,
        "source_basis_line_id": line_id, "pricing_keyword": keyword,
    }
    if price is not None:
        item["catalog_price"] = price  # the harness gives the row a catalogue pricing authority at this price
    return item


# An analysis result whose suggestions include the same two services in no words but the standard rows' own, plus
# lines that only share one word with them and must stay.
FIRST_ANALYSIS = {
    "quote_basis_sections": [
        {"id": "structure", "title": "Booth structure", "lines": [
            line("wall", "Back wall 3m x 2.5m", quantity=7.5, unit="sqm"),
            line("bin-graphic", "Waste bin graphic panel"),
            line("signage-pm", "Project signage panel"),
        ]},
        {"id": "pm", "title": "Project management", "lines": [line("pm-line", "Project management fee, lump sum")]},
        {"id": "site", "title": "Site services", "lines": [line("cleanup", "Waste disposal and recycling at the venue")]},
    ],
    "line_items": [
        row("wall", "Booth structure", "Back wall", "wall"),
        row("pm-line", "Project management", "Project management", "pm"),
        row("cleanup", "Site services", "Waste disposal", "waste"),
    ],
}
SECOND_ANALYSIS = {
    "quote_basis_sections": [
        {"id": "structure", "title": "Booth structure", "lines": [line("wall-2", "Back wall 4m x 2.5m", quantity=10, unit="sqm")]},
        {"id": "services", "title": "Services", "lines": [line("disposal", "Disposal of waste at the venue")]},
    ],
    "line_items": [row("wall-2", "Booth structure", "Back wall", "wall"), row("disposal", "Services", "Disposal", "waste")],
}

# Lines that hold every word of a standard service and say something its row does not (#446 row 35): an item, other
# work, who does it, a word in another script, a larger quantity. Each: id, words, quantity, unit, price.
MENTIONS_A_SERVICE = (
    ("desk", "Desk for the project management team, white", 3, "nos", 120),
    ("bin", "Bin - waste disposal, steel", 2, "nos", 30),
    ("room", "Project management room", 1, "nos", 900),
    ("labour", "Installation, dismantling and waste disposal", 1, "lot", 700),
    ("supervision", "Project management and site supervision", 1, "lot", 400),
    ("both", "Project management and waste disposal", 1, "lot", 650),
    ("organiser", "Waste disposal by organiser", 1, "lot", 10),
    ("venue", "Waste disposal by the venue", 1, "lot", 20),
    ("other-script", "Project management \u684c\u5b50", 1, "nos", 80),
    ("days", "Project management", 3, "day", 250),
)
MENTIONS_A_SERVICE_ANALYSIS = {
    "quote_basis_sections": [{"id": "services", "title": "Services", "lines": [
        line(line_id, text, quantity=quantity, unit=unit) for line_id, text, quantity, unit, _ in MENTIONS_A_SERVICE]}],
    "line_items": [row(line_id, "Services", text, f"item-{line_id}", quantity=quantity, unit=unit, price=price)
                   for line_id, text, quantity, unit, price in MENTIONS_A_SERVICE],
}
# The same two services, said in the standard rows' own words.
SERVICE_WORDINGS = (
    "Project management", "PROJECT-MANAGEMENT FEE", "Project management fees (lump sum)", "Management of the project",
    "[ Project management fee ] - lump sum", "Waste disposal", "Disposal of waste at the venue", "Waste disposal / Recycling",
    "Waste disposal \u2013 recycling at production venue",
)

# Catalogue-priced lines that are not the standard services, in sections whose titles hold both core words.
TITLED_SECTIONS = {
    "quote_basis_sections": [
        {"id": "pm", "title": "Project Management", "lines": [
            line("supervisor", "On-site supervisor during build-up", quantity=2, unit="day"),
        ]},
        {"id": "cleaning", "title": "Waste disposal & cleaning", "lines": [
            line("daily-clean", "Daily booth cleaning during show days", quantity=3, unit="day"),
            line("skip", "Skip bin hire"),
        ]},
        {"id": "design", "title": "Design & project management", "lines": [line("renders", "3D design renders")]},
    ],
    "line_items": [
        row("supervisor", "Project Management", "On-site supervisor", "supervisor", quantity=2, unit="day", price=150),
        row("daily-clean", "Waste disposal & cleaning", "Daily booth cleaning", "cleaning", quantity=3, unit="day", price=80),
        row("skip", "Waste disposal & cleaning", "Skip bin hire", "skip", price=200),
        row("renders", "Design & project management", "3D design renders", "render", price=500),
    ],
}
TITLED_SECTIONS_TOTAL = 2 * 150 + 3 * 80 + 200 + 500


def run_steps(test, steps, decisions=None, *, old_draft=False, reference=None):
    node = existing.require_node(test)
    value = {"steps": steps, "reference": reference or {}}
    if old_draft:
        value["decisions"] = None
    elif decisions is not None:
        value["decisions"] = decisions
    completed = subprocess.run(
        [node, "tests/standard_service_rows_harness.cjs"], input=json.dumps(value), cwd=existing.ROOT,
        capture_output=True, text=True, encoding="utf-8", timeout=60,
    )
    test.assertEqual(completed.returncode, 0, completed.stderr[-3000:])
    return json.loads(completed.stdout)


class StandardServiceRowsTest(unittest.TestCase):
    run_steps = run_steps

    def line_ids(self, step):
        return [entry["id"] for section in step["sections"] for entry in section["lines"]]

    def tags(self, step):
        return {entry["id"]: entry["tag"] for section in step["sections"] for entry in section["lines"]}

    def assert_standard_rows(self, step, pm_tag, waste_tag):
        standard = [section for section in step["sections"] if section["id"] in {PM, WASTE}]
        self.assertEqual([(section["title"], section["lines"]) for section in standard], [
            ("Project management fee", [{"id": PM, "tag": pm_tag, "text": "Lump sum for project management", "quantity": 1, "unit": "nos"}]),
            ("Waste disposal", [{"id": WASTE, "tag": waste_tag, "text": "Waste disposal / Recycling at production venue", "quantity": 1, "unit": "nos"}]),
        ])
        rows = [item for item in step["line_items"] if item["source_basis_line_id"] in {PM, WASTE}]
        self.assertEqual(rows, [
            {"source_basis_line_id": PM, "description": "Lump sum for project management", "quantity": 1, "unit": "nos",
             "price_mode": "Included", "variant": "included", "price": 0},
            {"source_basis_line_id": WASTE, "description": "Waste disposal / Recycling at production venue", "quantity": 1,
             "unit": "nos", "price_mode": "Included", "variant": "included", "price": 0},
        ])
        self.assertTrue(step["basis_agrees"])

    def test_new_quote_offers_both_rows_once_for_review_and_drops_matching_suggestions(self):
        result = self.run_steps([{"adopt": FIRST_ANALYSIS}, {"adopt": FIRST_ANALYSIS}])
        for step in result["steps"]:
            self.assert_standard_rows(step, "Confirm", "Confirm")
            ids = self.line_ids(step)
            # The suggestions offering the same services, and their pricing rows, are gone; lines that only
            # share a word ("waste bin", "project signage") stay.
            self.assertEqual(ids, ["wall", "bin-graphic", "signage-pm", PM, WASTE])
            self.assertEqual(
                [item["source_basis_line_id"] for item in step["line_items"]], ["wall", PM, WASTE],
            )
            self.assertEqual(step["saved"], {"standardServiceRows": {PM: "Confirm", WASTE: "Confirm"}})

    def test_a_line_that_says_more_than_a_standard_row_stays_with_its_size_and_price(self):
        # #446 row 35: the page took any line holding a service's words for the service, and left it out unsaid.
        result = self.run_steps([{"adopt": MENTIONS_A_SERVICE_ANALYSIS}, {"reset": True}, {"adopt": MENTIONS_A_SERVICE_ANALYSIS}])
        for number, step in enumerate(result["steps"]):
            with self.subTest(step=("analysis", "Reset Draft", "Re-Analyse")[number]):
                self.assert_standard_rows(step, "Confirm", "Confirm")
                lines = [(entry["id"], entry["text"], entry["quantity"], entry["unit"])
                         for section in step["sections"] for entry in section["lines"]]
                self.assertEqual(lines[:-2], [entry[:4] for entry in MENTIONS_A_SERVICE])
                self.assertEqual(set(step["shown"]), {entry[0] for entry in MENTIONS_A_SERVICE} | {PM, WASTE})
                prices = [(item["source_basis_line_id"], item["variant"], item["price"]) for item in step["line_items"]]
                self.assertEqual(prices[:-2], [(line_id, "catalog", price) for line_id, _, _, _, price in MENTIONS_A_SERVICE])

    def test_a_line_that_says_only_the_service_is_not_listed_beside_it(self):
        lines = [line(f"service-{number}", text, unit="lot") for number, text in enumerate(SERVICE_WORDINGS)]
        lines += [line("no-size", "Waste disposal", quantity=None, unit=None), line("wall", "Back wall", quantity=3, unit="m")]
        [step] = self.run_steps([{"adopt": {
            "quote_basis_sections": [{"id": "services", "title": "Services", "lines": lines}],
            "line_items": [row(entry["id"], "Services", entry["text"], entry["id"]) for entry in lines],
        }}])["steps"]
        self.assert_standard_rows(step, "Confirm", "Confirm")
        self.assertEqual(self.line_ids(step), ["wall", PM, WASTE])
        self.assertEqual([item["source_basis_line_id"] for item in step["line_items"]], ["wall", PM, WASTE])

    def listed_services(self, *quantities):
        """An analysis with the price list's own fee and waste rows, at these quantities and at 400 and 250 each."""
        listed = [("fee", "Project management fee", 400, "day"), ("waste", "Waste disposal", 250, "trip")]
        [step] = self.run_steps([{"adopt": {
            "quote_basis_sections": [{"id": "services", "title": "Services", "lines": [
                {**line(line_id, text, tag="Confirm", quantity=quantity, unit=unit), "pricing_keyword": line_id, "pricing_reference_description": text}
                for (line_id, text, _, unit), quantity in zip(listed, quantities, strict=True)]}],
            "line_items": [row(line_id, "Services", text, line_id, quantity=quantity, unit=unit, price=price)
                           for (line_id, text, price, unit), quantity in zip(listed, quantities, strict=True)],
        }}])["steps"]
        self.assert_standard_rows(step, "Confirm", "Confirm")
        return step

    def test_a_price_list_s_own_row_for_one_of_exactly_the_service_gives_way_to_the_standard_row(self):
        # The standard row, at no charge, is the only one (INT-SQAG-202612240022).
        for quantity in (1, None):
            with self.subTest(quantity=quantity):
                step = self.listed_services(quantity, quantity)
                self.assertEqual((self.line_ids(step), step["priced_total"]), ([PM, WASTE], 0))

    def test_a_price_list_s_own_row_for_more_than_one_of_the_service_stays_for_staff_to_decide(self):
        # Beside the standard row, with its own size and price (INT-SQAG-202612240022).
        step = self.listed_services(3, 2)
        self.assertEqual(self.tags(step), {"fee": "Confirm", "waste": "Confirm", PM: "Confirm", WASTE: "Confirm"})
        self.assertEqual(set(step["shown"]), {"fee", "waste", PM, WASTE})
        self.assertEqual([(item["source_basis_line_id"], item["quantity"], item["variant"], item["price"]) for item in step["line_items"][:2]],
                         [("fee", 3, "catalog", 400), ("waste", 2, "catalog", 250)])
        self.assertEqual(step["priced_total"], 3 * 400 + 2 * 250)

    def test_apply_of_a_booth_size_keeps_a_line_staff_reworded_to_mention_a_service(self):
        analysis = {
            "quote_basis_sections": [{"id": "rooms", "title": "Rooms", "lines": [line("office", "Site office partition", quantity=4, unit="m")]}],
            "line_items": [row("office", "Rooms", "Site office partition", "partition", quantity=4, unit="m", price=55)],
        }
        words = "Office partition for project management"
        reworded, applied = self.run_steps([
            {"adopt": analysis}, {"reword": {"id": "office", "text": words}},
            {"apply_size": {**analysis, "project": {"booth_width": 6, "booth_depth": 6}}},
        ])["steps"][1:]
        for step in (reworded, applied):
            [office] = [entry for section in step["sections"] for entry in section["lines"] if entry["id"] == "office"]
            self.assertEqual((office["text"], office["quantity"], office["unit"]), (words, 4, "m"))
        self.assertEqual(self.line_ids(applied), ["office", PM, WASTE])
        self.assertIn("office", [item["source_basis_line_id"] for item in applied["line_items"]])

    def test_apply_of_a_booth_size_keeps_a_line_staff_gave_exactly_the_words_of_a_service(self):
        # Only a line the analysis suggests gives way to the standard row, never one staff have on screen (#446 row 35).
        steps = self.run_steps([{"adopt": TITLED_SECTIONS}, {"reword": {"id": "skip", "text": "Waste disposal"}},
                                {"apply_size": {**TITLED_SECTIONS, "project": {"booth_width": 6, "booth_depth": 6}}}])["steps"][1:]
        for step, name in zip(steps, ("reworded", "applied"), strict=True):
            with self.subTest(step=name):
                skip = [(entry["text"], entry["quantity"], entry["unit"]) for section in step["sections"] for entry in section["lines"] if entry["id"] == "skip"]
                self.assertEqual(skip, [("Waste disposal", 1, "nos")])
                self.assertEqual([(item["quantity"], item["unit"]) for item in step["line_items"] if item["source_basis_line_id"] == "skip"], [(1, "nos")])
                self.assertIn("skip", step["shown"])
                self.assertEqual([step["shown"].count(line_id) for line_id in (PM, WASTE)], [1, 1])

    def test_apply_of_a_booth_size_never_lists_a_standard_service_twice(self):
        # A quote saved without its analysis: the applied draft's own lines are then new to the page.
        wall = {"id": "wall", "tag": "Confirm", "text": "Back wall", "quantity": 3, "unit": "m"}
        fee = {"id": "fee", "tag": "Confirm", "text": "Project management fee", "quantity": 1, "unit": "lot"}
        rows = [{"source_basis_line_id": entry["id"], "section": "Scope", "description": entry["text"], "quantity": entry["quantity"], "unit": entry["unit"]}
                for entry in (wall, fee)]
        saved = {"quoteBasisSections": [{"id": "scope", "title": "Scope", "lines": [wall]}], "lineItems": rows[:1],
                 "standardServiceRows": {PM: "Confirm", WASTE: "Confirm"}}
        applied = {"quote_basis_sections": [{"id": "scope", "title": "Scope", "lines": [wall, fee]}], "line_items": rows,
                   "project": {"booth_width": 6, "booth_depth": 6}}
        step = self.run_steps([{"reopen": saved}, {"apply_size": applied}])["steps"][1]
        self.assertEqual(self.line_ids(step), ["wall", PM, WASTE])
        self.assertEqual([item["source_basis_line_id"] for item in step["line_items"]], ["wall", PM, WASTE])

    def test_a_suggested_service_stays_beside_a_standard_row_staff_gave_other_words(self):
        """The row says something else now, so the analysis' line is no double of it: staff decide on it (#445 row 72)."""
        def typed(line_id, field, value):
            return {"edit": {"id": line_id, "field": field, "value": value}}
        fee, office = "Lump sum for project management", "Site office, hired"
        ticked = [{"adopt": FIRST_ANALYSIS}, {"tag": {"id": PM, "tag": "Include"}}, {"tag": {"id": WASTE, "tag": "Include"}}, {"confirmed": True}]
        size = {"apply_size": {**FIRST_ANALYSIS, "project": {"booth_width": 6, "booth_depth": 6}}}
        again, reset = {"adopt": FIRST_ANALYSIS}, {"reset": True}
        priced = typed(PM, "unit_price_override", "900")
        for name, edits, words, lines in (
                ("its own words and a price", [typed(PM, "description", office), priced], office, {"pm-line": 1, "cleanup": 0}),
                ("its own words, Included", [typed(PM, "description", office)], office, {"pm-line": 1, "cleanup": 0}),
                ("its own words, no price yet", [priced, typed(PM, "unit", "days"), typed(PM, "description", office)], office, {"pm-line": 1, "cleanup": 0}),
                ("the standard words, a price", [priced], fee, {"pm-line": 0, "cleanup": 0}),
                ("the standard words, another section", [typed(PM, "section", "Services"), priced], fee, {"pm-line": 0, "cleanup": 0})):
            for then in ([again], [again, reset], [again, size], [again, size, reset], [again, again], [again, {"confirmed": True}, again]):
                with self.subTest(name, then=[next(iter(step)) for step in then]):
                    step = self.run_steps([*ticked, *edits, *then])["steps"][-1]
                    shown = [entry["id"] for section in step["sections"] for entry in section["lines"]]
                    self.assertEqual({line_id: shown.count(line_id) for line_id in lines}, lines)
                    self.assertEqual([[item["description"] for item in step["line_items"] if item["source_basis_line_id"] == line_id] for line_id in (PM, "pm-line")],
                                     [[words], ["Project management"] * lines["pm-line"]])
                    self.assertEqual(self.tags(step).get("pm-line"), self.tags(step)["wall"] if lines["pm-line"] else None)

    def test_unrelated_priced_lines_stay_whatever_their_section_title_says(self):
        # Only a line's own words can make it the same service as a standard row. A section title such as
        # "Project Management" says nothing about its other lines, which keep their price and the total.
        result = self.run_steps([{"adopt": TITLED_SECTIONS}, {"tag": {"id": PM, "tag": "Include"}}, {"reset": True}])
        priced = ["supervisor", "daily-clean", "skip", "renders"]
        for step in result["steps"]:
            self.assertEqual(self.line_ids(step), priced + [PM, WASTE])
            kept = [item for item in step["line_items"] if item["source_basis_line_id"] in priced]
            self.assertEqual(
                [(item["source_basis_line_id"], item["variant"], item["price"]) for item in kept],
                [("supervisor", "catalog", 150), ("daily-clean", "catalog", 80), ("skip", "catalog", 200), ("renders", "catalog", 500)],
            )
            # The standard rows add zero, so the total is the analysis's own.
            self.assertEqual(step["priced_total"], TITLED_SECTIONS_TOTAL)

    def test_reanalyse_and_reset_return_both_rows_to_confirm(self):
        result = self.run_steps([
            {"adopt": FIRST_ANALYSIS},
            {"tag": {"id": PM, "tag": "Include"}},
            {"tag": {"id": WASTE, "tag": "Exclude"}},
            {"adopt": SECOND_ANALYSIS},
            {"reset": True},
        ])
        ticked, crossed, reanalysed, reset = result["steps"][1:]
        self.assertEqual(self.tags(ticked)[PM], "Include")
        self.assert_standard_rows(crossed, "Include", "Exclude")
        self.assertEqual(crossed["saved"], {"standardServiceRows": {PM: "Include", WASTE: "Exclude"}})
        # Re-Analyse returns both rows to Confirm, as it does every other line (owner, INT-SQAG-202612170011), and
        # drops the new result's own disposal suggestion.
        self.assert_standard_rows(reanalysed, "Confirm", "Confirm")
        self.assertEqual(self.line_ids(reanalysed), ["wall-2", PM, WASTE])
        self.assertEqual(reanalysed["saved"], {"standardServiceRows": {PM: "Confirm", WASTE: "Confirm"}})
        # Reset Draft returns both rows to Confirm, as it does every other line (owner, INT-SQAG-202611200003).
        self.assert_standard_rows(reset, "Confirm", "Confirm")
        self.assertEqual(self.line_ids(reset), ["wall-2", PM, WASTE])
        self.assertEqual(reset["saved"], {"standardServiceRows": {PM: "Confirm", WASTE: "Confirm"}})

        # The same when only the saved record holds the decisions.
        saved = crossed["saved"]["standardServiceRows"]
        for step in self.run_steps([{"adopt": SECOND_ANALYSIS}, {"reset": True}], decisions=saved)["steps"]:
            self.assert_standard_rows(step, "Confirm", "Confirm")
            self.assertEqual(step["saved"], {"standardServiceRows": {PM: "Confirm", WASTE: "Confirm"}})

    def test_reset_after_the_quote_is_reopened_returns_the_standard_rows_to_confirm(self):
        # The owner's path (INT-SQAG-202611200003): tick one row, X the other, leave for the Dashboard and come
        # back with Modify (the page's own restore of the saved draft), then Reset Draft without Re-Analyse.
        decided = self.run_steps([
            {"adopt": FIRST_ANALYSIS},
            {"tag": {"id": PM, "tag": "Include"}},
            {"tag": {"id": WASTE, "tag": "Exclude"}},
        ])["steps"][-1]
        saved_draft = {
            "quoteBasisSections": decided["sections"],
            "lineItems": FIRST_ANALYSIS["line_items"],
            "standardServiceRows": {PM: "Include", WASTE: "Exclude"},
            "originalAnalysisSnapshot": {
                "quote_basis_sections": FIRST_ANALYSIS["quote_basis_sections"],
                "line_items": FIRST_ANALYSIS["line_items"],
            },
        }
        reopened, reset = self.run_steps([{"reopen": saved_draft}, {"reset": True}])["steps"]
        self.assertEqual({PM: self.tags(reopened)[PM], WASTE: self.tags(reopened)[WASTE]}, {PM: "Include", WASTE: "Exclude"})
        self.assert_standard_rows(reset, "Confirm", "Confirm")
        # The analysis's own lines come back as the analysis gave them, with no duplicate service rows.
        self.assertEqual(self.line_ids(reset), ["wall", "bin-graphic", "signage-pm", PM, WASTE])
        self.assertEqual(reset["saved"], {"standardServiceRows": {PM: "Confirm", WASTE: "Confirm"}})

    def test_only_a_successful_analysis_returns_the_rows_to_confirm_also_after_a_refresh(self):
        decided = [
            {"adopt": FIRST_ANALYSIS},
            {"tag": {"id": PM, "tag": "Include"}},
            {"tag": {"id": WASTE, "tag": "Exclude"}},
        ]
        kept = {PM: "Include", WASTE: "Exclude"}
        # Whether the page still shows the earlier basis: an analysis that only asks questions clears it; one that fell
        # back to no AI draft is refused and leaves the quote as it was (#209).
        basis_stays = {"failed": True, "blocked": True, "connection_lost": True, "page_left": True,
                       "ai_failed": True, "clarification": False}
        for after_refresh in (False, True):
            for outcome, stays in basis_stays.items():
                with self.subTest(outcome=outcome, after_refresh=after_refresh):
                    before, after, retried = self.run_steps([
                        *decided,
                        {"analyse": {"outcome": outcome, "after_refresh": after_refresh}},
                        {"analyse": {"draft": SECOND_ANALYSIS, "after_refresh": after_refresh}},
                    ])["steps"][2:]
                    self.assertEqual(after["sections"], before["sections"] if stays else [])
                    self.assertEqual(after["decisions"], kept)
                    self.assertEqual(after["saved"], {"standardServiceRows": kept})
                    self.assert_standard_rows(retried, "Confirm", "Confirm")
            with self.subTest(outcome="success", after_refresh=after_refresh):
                reanalysed = self.run_steps([
                    *decided, {"analyse": {"draft": SECOND_ANALYSIS, "after_refresh": after_refresh}},
                ])["steps"][-1]
                self.assert_standard_rows(reanalysed, "Confirm", "Confirm")
                self.assertEqual(self.line_ids(reanalysed), ["wall-2", PM, WASTE])
                self.assertEqual(reanalysed["saved"], {"standardServiceRows": {PM: "Confirm", WASTE: "Confirm"}})

    def test_a_price_staff_typed_on_a_standard_row_stays_like_any_other_lines(self):
        """The AI is never sent these rows, so an analysis gave them back as Included, without a word, and the first Confirm
        took the price out of the total (#445). The row itself still goes back to Confirm. Apply of a booth size straight
        after typing is in TypedServicePriceThroughConfirmTest: what counts is what Confirm makes of it."""
        size = {"apply_size": {**FIRST_ANALYSIS, "project": {"booth_width": 6, "booth_depth": 6}}}
        typed = [{"adopt": FIRST_ANALYSIS}, {"tag": {"id": PM, "tag": "Include"}}, {"tag": {"id": WASTE, "tag": "Include"}}, {"confirmed": True},
                 {"edit": {"id": PM, "field": "unit_price_override", "value": "500"}}]
        for name, steps, tag in (("Re-Analyse", [{"adopt": SECOND_ANALYSIS}], "Confirm"),
                                 ("Re-Analyse picked up after a refresh", [{"analyse": {"draft": SECOND_ANALYSIS, "after_refresh": True}}], "Confirm"),
                                 ("Re-Analyse, then Reset Draft", [{"adopt": SECOND_ANALYSIS}, {"reset": True}], "Confirm"),
                                 ("Re-Analyse, then Apply of a booth size", [{"adopt": SECOND_ANALYSIS}, size], "Confirm"),
                                 ("Re-Analyse, then Apply of a booth size and Reset Draft", [{"adopt": SECOND_ANALYSIS}, size, {"reset": True}], "Confirm")):
            with self.subTest(name):
                step = self.run_steps([*typed, *steps])["steps"][-1]
                rows = {item["source_basis_line_id"]: (item["price_mode"], item["variant"], item["price"]) for item in step["line_items"]}
                self.assertEqual((rows[PM], rows[WASTE]), (("Priced", "manual", 500), ("Included", "included", 0)))
                self.assertEqual(self.tags(step)[PM], tag)

    TICKED = [{"adopt": FIRST_ANALYSIS}, {"tag": {"id": PM, "tag": "Include"}}, {"confirmed": True}]

    @staticmethod
    def edit(field, value):
        return {"edit": {"id": PM, "field": field, "value": value}}

    def fee(self, step):
        """What the fee's row holds, and the size its Quote Basis line has, which is the one Confirm goes by."""
        [row] = [item for item in step["line_items"] if item["source_basis_line_id"] == PM]
        [on_basis] = [line for section in step["sections"] for line in section["lines"] if line["id"] == PM]
        return (float(row["quantity"]), row["unit"], row["price_mode"], row["variant"], row["price"]), (float(on_basis["quantity"]), on_basis["unit"])

    def test_words_typed_on_a_standard_row_stay_with_its_price(self):
        """The analysis put the standard words back beside the price typed for other ones, without a word (#445 row 52)."""
        size = {"apply_size": {**FIRST_ANALYSIS, "project": {"booth_width": 6, "booth_depth": 6}}}
        again, reset = {"adopt": SECOND_ANALYSIS}, {"reset": True}
        orders = ([again], [again, again], [again, reset], [again, reset, again], [reset, again], [again, size], [again, size, reset],
                  [{"analyse": {"draft": SECOND_ANALYSIS, "after_refresh": True}}], [again, {"tag": {"id": PM, "tag": "Exclude"}}, again])
        with ThreadPoolExecutor(max_workers=4) as pool:
            runs = [(line_id, words, price, section, [next(iter(step)) for step in order], pool.submit(
                        self.run_steps, [{"adopt": FIRST_ANALYSIS}, {"tag": {"id": PM, "tag": "Include"}}, {"tag": {"id": WASTE, "tag": "Include"}}, {"confirmed": True},
                                         *({"edit": {"id": line_id, "field": field, "value": value}} for field, value in
                                           (("description", words), *([("section", section)] if section else []), *([("unit_price_override", price)] if price else []))), *order]))
                    for line_id, words, price, section in ((PM, "Site office, hired", "900", ""), (WASTE, "2 x skip hire, 3 trips", "120", ""),
                                                           (WASTE, "Skip hire: two trips", "120", "Site services"), (PM, "2 x site visits, managed", "", ""))  # Included, as the row starts
                    for order in orders]
        for line_id, words, price, section, order, run in runs:
            with self.subTest(words, section=section, order=order):
                step = run.result()["steps"][-1]
                [item] = [item for item in step["line_items"] if item["source_basis_line_id"] == line_id]
                [(title, on_basis)] = [(part["title"], line) for part in step["sections"] for line in part["lines"] if line["id"] == line_id]
                self.assertEqual((item["description"], float(item["quantity"]), item["unit"], item["variant"], item["price"]),
                                 (words, 1, "nos", *(("manual", float(price)) if price else ("included", 0))))
                self.assertEqual((on_basis["text"], title), (words, section or {PM: "Project management fee", WASTE: "Waste disposal"}[line_id]))
                self.assertEqual((step["findings"], step["basis_agrees"]), ([], True))
                other = {PM: WASTE, WASTE: PM}[line_id]
                self.assertEqual([item["description"] for item in step["line_items"] if item["source_basis_line_id"] == other],
                                 [{PM: "Lump sum for project management", WASTE: "Waste disposal / Recycling at production venue"}[other]])

    def test_quantity_and_unit_typed_on_an_included_standard_row_stay(self):
        size = {"apply_size": {**FIRST_ANALYSIS, "project": {"booth_width": 6, "booth_depth": 6}}}
        again = {"adopt": SECOND_ANALYSIS}
        for order in ([again], [again, again], [again, {"reset": True}], [again, size]):
            with self.subTest(order=[next(iter(step)) for step in order]):
                step = self.run_steps([*self.TICKED, self.edit("quantity", "2"), self.edit("unit", "lot"), *order])["steps"][-1]
                self.assertEqual(self.fee(step), ((2, "lot", "Included", "included", 0), (2, "lot")))

    def test_a_typed_price_keeps_the_quantity_and_unit_it_was_typed_for(self):
        """2 x 500 is 1,000 for the customer, and stays that after any number of analyses."""
        size = {"apply_size": {**FIRST_ANALYSIS, "project": {"booth_width": 6, "booth_depth": 6}}}
        again = {"adopt": SECOND_ANALYSIS}
        for name, edits, quantity, unit in (("2 x 500", [self.edit("quantity", "2")], 2, "nos"), ("a lot", [self.edit("unit", "lot")], 1, "lot"),
                                            ("2 lots", [self.edit("quantity", "2"), self.edit("unit", "lot")], 2, "lot")):
            for steps in ([again], [again, again], [again, {"reset": True}], [again, size]):
                with self.subTest(name, steps=[next(iter(step)) for step in steps]):
                    step = self.run_steps([*self.TICKED, *edits, self.edit("unit_price_override", "500"), *steps])["steps"][-1]
                    self.assertEqual(self.fee(step), ((quantity, unit, "Priced", "manual", 500), (quantity, unit)))

    def test_a_standard_row_changed_after_its_price_was_typed_is_never_included_unasked(self):
        """With new words it keeps the typed price (#430 row 8); with a new unit it asks for one, and goes on asking at new words.
        Included would be given to the customer without a word."""
        typed = [*self.TICKED, self.edit("unit_price_override", "500")]
        again = {"adopt": SECOND_ANALYSIS}
        words, unit = self.edit("description", "2 x management on site"), self.edit("unit", "lot")
        for name, edits, row_unit, price, said in (("words", [words], "nos", ("manual", 500), "2 x management on site"),
                                                   ("unit", [unit], "lot", ("historical", None), "Lump sum for project management"),
                                                   ("unit, then words", [unit, words], "lot", ("historical", None), "2 x management on site")):
            steps = self.run_steps([*typed, *edits, again, again, {"reset": True}])["steps"][-3:]
            for count, step in enumerate(steps, 1):
                with self.subTest(name, step=count):
                    self.assertEqual(self.fee(step), ((1, row_unit, "Priced", *price), (1, row_unit)))
                    self.assertEqual([item["description"] for item in step["line_items"] if item["source_basis_line_id"] == PM], [said])

    def test_a_price_typed_in_another_currency_waits_for_it_through_every_analysis(self):
        again = {"adopt": SECOND_ANALYSIS}
        typed = {"edit": {**self.edit("unit_price_override", "500")["edit"], "denomination": "quote"}}
        steps = self.run_steps([{"currency": "USD"}, *self.TICKED, typed, {"currency": "EUR"}, again, again, {"currency": "USD"}, again])["steps"]
        for step in (*steps[-4:-2], steps[-1]):
            self.assertEqual(self.fee(step), ((1, "nos", "Priced", "manual", 500), (1, "nos")))
        self.assertEqual([step["counts"][PM] for step in (steps[-3], steps[-1])], [False, True])

    def test_a_typed_price_on_a_row_left_out_is_back_when_it_is_ticked_after_an_analysis(self):
        out = [*self.TICKED, self.edit("unit_price_override", "500"), {"tag": {"id": PM, "tag": "Exclude"}}, {"confirmed": True}]
        step = self.run_steps([*out, {"adopt": SECOND_ANALYSIS}, {"tag": {"id": PM, "tag": "Include"}}])["steps"][-1]
        self.assertEqual(self.fee(step), ((1, "nos", "Priced", "manual", 500), (1, "nos")))

    def test_included_chosen_again_leaves_no_typed_price(self):
        again = self.run_steps([*self.TICKED, self.edit("unit_price_override", "500"), self.edit("unit_price_override", "Included"), {"adopt": SECOND_ANALYSIS}])["steps"][-1]
        self.assert_standard_rows(again, "Confirm", "Confirm")

    def test_draft_started_before_the_change_is_left_as_saved(self):
        result = self.run_steps([{"adopt": FIRST_ANALYSIS}, {"reset": True}], old_draft=True)
        for step in result["steps"]:
            self.assertEqual(self.line_ids(step), ["wall", "bin-graphic", "signage-pm", "pm-line", "cleanup"])
            self.assertEqual(
                [item["source_basis_line_id"] for item in step["line_items"]], ["wall", "pm-line", "cleanup"],
            )
            self.assertIsNone(step["decisions"])
            # Saving it adds no decisions record, so it stays an older draft.
            self.assertEqual(step["saved"], {})

    def test_older_draft_reopened_through_the_page_restore_gets_no_rows_after_reset_or_reanalyse(self):
        # A draft saved before this change has no standardServiceRows key. Reopened through the page's own
        # restore (applyQuoteSessionSnapshot), it gets no rows and no record, through Reset and Re-Analyse too.
        older_draft = {
            "quoteBasisSections": FIRST_ANALYSIS["quote_basis_sections"],
            "lineItems": FIRST_ANALYSIS["line_items"],
        }
        result = self.run_steps([{"reopen": older_draft}, {"reset": True}, {"adopt": SECOND_ANALYSIS}, {"reset": True}])
        reopened, reset, reanalysed, reset_again = result["steps"]
        for step in (reopened, reset):
            self.assertEqual(self.line_ids(step), ["wall", "bin-graphic", "signage-pm", "pm-line", "cleanup"])
        for step in (reanalysed, reset_again):
            self.assertEqual(self.line_ids(step), ["wall-2", "disposal"])
        for step in result["steps"]:
            self.assertFalse({PM, WASTE} & set(self.line_ids(step)))
            self.assertIsNone(step["decisions"])
            self.assertEqual(step["saved"], {})

        # The same restore reads a saved record, so a quote started after this change has both rows to decide.
        newer_draft = {**older_draft, "standardServiceRows": {PM: "Include", WASTE: "Exclude"}}
        reopened, reanalysed = self.run_steps([{"reopen": newer_draft}, {"adopt": SECOND_ANALYSIS}])["steps"]
        self.assertEqual(reopened["decisions"], {PM: "Include", WASTE: "Exclude"})
        self.assert_standard_rows(reanalysed, "Confirm", "Confirm")

    def test_new_wording_in_output_keeps_an_included_row_included_and_a_priced_row_needs_its_price_again(self):
        # #569: new wording on a ticked standard row dropped its Included authority, so Download Excel was refused
        # with "Pricing review required ... Code: NEEDS_INPUT". A priced row still needs its price again after new wording.
        reworded = "Lump sum for project management and site coordination"
        steps = self.run_steps([
            {"adopt": TITLED_SECTIONS},
            {"tag": {"id": PM, "tag": "Include"}},
            {"edit": {"id": PM, "field": "description", "value": reworded}},
            {"edit": {"id": PM, "field": "unit", "value": "lot"}},
            {"edit": {"id": "supervisor", "field": "description", "value": "On-site supervisor for build-up and dismantling"}},
        ])["steps"]
        rows = {row["source_basis_line_id"]: row for row in steps[-1]["output_rows"]}
        pm, supervisor = rows[PM], rows["supervisor"]
        self.assertEqual((pm["description"], pm["unit"], pm["price_mode"]), (reworded, "lot", "Included"))
        self.assertEqual((pm["pricing_authority"]["variant"], pm["pricing_authority"].get("price")), ("included", 0))
        self.assertEqual(supervisor["pricing_authority"]["variant"], "historical")
        self.assertNotIn("price", supervisor["pricing_authority"])
        # The server, which refuses an export whose rows it cannot trust, takes the reworded row's authority as is.
        reference = {"detail": {"currency": "SGD"}}
        for row, variant in ((pm, "included"), (supervisor, "historical")):
            with self.subTest(row=row["source_basis_line_id"]):
                checked = webapp.normalize_pricing_authority(row["pricing_authority"], row, reference_authority=reference)
                self.assertEqual(checked["variant"], variant)

    def test_saved_record_is_read_strictly(self):
        result = self.run_steps([
            {"restore": {PM: "Include", WASTE: "=cmd"}},
            {"restore": ["Include"]},
            {"restore": {}},
        ])
        first, listed, empty = result["steps"]
        self.assertEqual(first["decisions"], {PM: "Include", WASTE: "Confirm"})
        self.assertIsNone(listed["decisions"])
        self.assertEqual(empty["decisions"], {PM: "Confirm", WASTE: "Confirm"})
        self.assertEqual(
            [(entry["id"], entry["title"], entry["text"], entry["quantity"], entry["unit"]) for entry in result["rows"]],
            [
                (PM, "Project management fee", "Lump sum for project management", 1, "nos"),
                (WASTE, "Waste disposal", "Waste disposal / Recycling at production venue", 1, "nos"),
            ],
        )


class StandardServiceRowsServerTest(unittest.TestCase):
    """Confirming the basis keeps a ticked standard row as one Included row at zero; X and unresolved drop it."""

    def payload(self, pm_tag, waste_tag):
        payload = existing.WebappServerTest().sqag_212_payload()
        existing.PricingDraftG3Regression.bind_test_snapshot(payload, webapp.exact_pricing_reference_authority(payload))
        included = lambda line_id, section, text: {
            "section": section, "source_basis_line_id": line_id, "quantity": 1, "unit": "nos", "description": text,
            "pricing_keyword": "", "price_mode": "Included", "display_price": "Included",
        }
        payload["quote_basis_sections"] = [
            {"id": "lighting", "title": "Lighting", "lines": [
                {"id": "light", "tag": "Include", "text": "Wall light", "quantity": 2, "unit": "nos"},
            ]},
            {"id": PM, "title": "Project management fee", "lines": [
                {"id": PM, "tag": pm_tag, "text": "Lump sum for project management", "quantity": 1, "unit": "nos"},
            ]},
            {"id": WASTE, "title": "Waste disposal", "lines": [
                {"id": WASTE, "tag": waste_tag, "text": "Waste disposal / Recycling at production venue", "quantity": 1, "unit": "nos"},
            ]},
        ]
        payload["line_items"] = [
            # A typed price with no catalogue match or accepted proposal still cannot reach the quote.
            {"section": "Lighting", "source_basis_line_id": "light", "quantity": 2, "unit": "nos", "description": "Wall light",
             "pricing_keyword": "", "unit_price_override": 10},
            included(PM, "Project management fee", "Lump sum for project management"),
            included(WASTE, "Waste disposal", "Waste disposal / Recycling at production venue"),
        ]
        return payload

    def reviewed(self, pm_tag, waste_tag):
        with mock.patch.dict(os.environ, {"SQAG_DISABLE_DOTENV": "1"}):
            rows = webapp.normalize_line_items_for_quote_basis_review(copy.deepcopy(self.payload(pm_tag, waste_tag)))
        return [
            {key: row.get(key) for key in ("source_basis_line_id", "description", "quantity", "unit", "price_mode", "approved_quote_amount")}
            | {"variant": (row.get("pricing_authority") or {}).get("variant")}
            for row in rows
        ]

    def expected(self, line_id, text):
        return {"source_basis_line_id": line_id, "description": text, "quantity": 1.0, "unit": "nos",
                "price_mode": "Included", "approved_quote_amount": 0, "variant": "included"}

    def test_ticked_row_is_included_at_zero_and_crossed_or_unresolved_rows_are_left_out(self):
        self.assertEqual(self.reviewed("Include", "Exclude"), [self.expected(PM, "Lump sum for project management")])
        self.assertEqual(
            self.reviewed("Confirm", "Include"),
            [self.expected(WASTE, "Waste disposal / Recycling at production venue")],
        )
        self.assertEqual(self.reviewed("Exclude", "Exclude"), [])

    def test_a_typed_price_on_a_ticked_row_is_kept_by_confirm_after_a_re_analyse(self):
        """Only on these rows: any other line in no pricing reference still needs an accepted proposal (the test above)."""
        payload = self.payload("Include", "Include")
        reference = webapp.exact_pricing_reference_authority(payload)["detail"]
        given = {key: reference[key] for key in ("id", "source", "currency", "digest_sha256")}
        edit = lambda field, value: {"edit": {"id": PM, "field": field, "value": value}}
        for name, edits, size in (("1 x 500", [], (1, "nos")), ("2 lots", [edit("quantity", "2"), edit("unit", "lot")], (2, "lot"))):
            steps = [{"adopt": FIRST_ANALYSIS}, {"tag": {"id": PM, "tag": "Include"}}, {"confirmed": True}, *edits, edit("unit_price_override", "500"),
                     {"adopt": SECOND_ANALYSIS}, {"tag": {"id": PM, "tag": "Include"}}, {"tag": {"id": WASTE, "tag": "Include"}}]
            done = subprocess.run([existing.require_node(self), "tests/standard_service_rows_harness.cjs"], input=json.dumps({"steps": steps, "raw": True, "reference": given}),
                                  cwd=existing.ROOT, capture_output=True, text=True, encoding="utf-8", timeout=60)
            self.assertEqual(done.returncode, 0, done.stderr[-3000:])
            answer = json.loads(done.stdout)
            raw, own = answer["steps"][-1]["raw"], {PM, WASTE}
            payload["line_items"] = [item for item in raw["line_items"] if item["source_basis_line_id"] in own]
            payload["quote_basis_sections"] = [section for section in raw["quote_basis_sections"] if section["id"] in own]
            with self.subTest(name), mock.patch.dict(os.environ, {"SQAG_DISABLE_DOTENV": "1"}):
                rows = {row["source_basis_line_id"]: row for row in webapp.normalize_line_items_for_quote_basis_review(copy.deepcopy(payload))}
                self.assertEqual({key: (row["pricing_authority"]["variant"], row["approved_quote_amount"]) for key, row in rows.items()},
                                 {PM: ("manual", 500 * size[0]), WASTE: ("included", 0)})
                self.assertEqual((rows[PM]["quantity"], rows[PM]["unit"]), size)
        self.assertEqual({row["id"] for row in answer["rows"]}, set(webapp.STANDARD_SERVICE_ROW_IDS), "the page and the server name other rows")

    def test_a_typed_price_is_kept_only_on_a_line_whose_own_id_is_a_service_row(self):
        """The page never sends another line with such a second id, nor a service row with another line's; a forged Confirm must
        not get a price through either way. The price is the row's own only under the row's own id (#445)."""
        for ids, kept in (({"id": WASTE}, True), ({"id": "light", "source_line_item_id": WASTE}, False), ({"id": "light"}, False),
                          ({"id": WASTE, "source_line_item_id": "light"}, True)):
            for named in dict.fromkeys(ids.values()):
                payload = self.payload("Exclude", "Exclude")
                item = {"section": "Lighting", "source_basis_line_id": named, "quantity": 4, "unit": "nos", "description": "Wall light",
                        "pricing_keyword": "", "price_mode": "Priced", "unit_price_override": 900}
                item["pricing_authority"] = webapp.build_pricing_authority("manual", item, price=900, reference_authority=webapp.exact_pricing_reference_authority(payload))
                payload["line_items"] = [item]
                payload["quote_basis_sections"] = [{"id": "lighting", "title": "Lighting", "lines": [{**ids, "tag": "Include", "text": "Wall light", "quantity": 4, "unit": "nos"}]}]
                with self.subTest(ids=ids, named=named), mock.patch.dict(os.environ, {"SQAG_DISABLE_DOTENV": "1"}):
                    rows = webapp.normalize_line_items_for_quote_basis_review(payload)
                    self.assertEqual([row["approved_quote_amount"] for row in rows], [3600] if kept and named == ids["id"] else [])


class TypedServicePriceThroughConfirmTest(unittest.TestCase):
    """Prices typed on the two rows, through the page's own Confirm and the server's answer, to the amounts the Excel is made
    from (#445). The page itself writes these rows' Quote Basis lines, which must never count as a change staff made there."""

    SIZE = {"apply_size": {**FIRST_ANALYSIS, "project": {"booth_width": 6, "booth_depth": 6}}}
    AGAIN = {"adopt": SECOND_ANALYSIS}
    RESET = {"reset": True}
    CONFIRM = {"confirm": True}

    @staticmethod
    def typed(line_id, **fields):
        return [{"edit": {"id": line_id, "field": field, "value": value}} for field, value in fields.items()]

    def through(self, *steps):
        """The last step's page, and each service row that has an amount in the brief the Excel is made from."""
        step, brief = self.brief(*steps)
        return step, {item["source_basis_line_id"]: (float(item["quantity"]), item["unit"], item["approved_quote_amount"])
                      for item in brief if "approved_quote_amount" in item}

    def brief(self, *steps):
        server = StandardServiceRowsServerTest()
        reference = webapp.exact_pricing_reference_authority(server.payload("Include", "Include"))["detail"]
        given = {key: reference[key] for key in ("id", "source", "currency", "digest_sha256")}
        value = {"steps": [{"adopt": FIRST_ANALYSIS}, self.CONFIRM, *steps], "raw": True, "reference": given}

        def sent(request):
            payload = {**server.payload("Include", "Include"), "quote_basis": {}}
            payload["quote_basis_sections"] = [section for section in request["quote_basis_sections"] if section["id"] in {PM, WASTE}]
            payload["line_items"] = [item for item in request["line_items"] if item["source_basis_line_id"] in {PM, WASTE}]
            return payload

        with mock.patch.dict(os.environ, {"SQAG_DISABLE_DOTENV": "1"}), subprocess.Popen(
                [existing.require_node(self), "tests/standard_service_rows_harness.cjs"], cwd=existing.ROOT,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8") as page:
            self.addCleanup(page.kill)
            page.stdin.write(json.dumps(value) + "\n")
            page.stdin.flush()
            answer = {}
            while "steps" not in answer:
                said = page.stdout.readline()
                self.assertTrue(said, "the page stopped: " + (page.stderr.read()[-3000:] if not said else ""))
                answer = json.loads(said)
                if "request" in answer:
                    rows = webapp.normalize_line_items_for_quote_basis_review(sent(answer["request"]))
                    page.stdin.write(json.dumps(webapp.normalized_line_items_answer(answer["request"], rows)) + "\n")
                    page.stdin.flush()
            step = answer["steps"][-1]
            brief = webapp.payload_to_brief(sent(step["raw"]))["line_items"]
        return step, brief

    def test_the_excel_has_the_words_typed_for_a_price_after_a_re_analyse(self):
        size, again, reset, confirm = self.SIZE, self.AGAIN, self.RESET, self.CONFIRM
        typed = [*self.typed(PM, description="Site office, hired", quantity="2", unit_price_override="500"),
                 *self.typed(WASTE, section="Site services", description="2 x skip hire, 3 trips", unit="lot", unit_price_override="120")]
        orders = ([again, confirm], [again, again, confirm], [again, confirm, again, confirm], [again, reset, confirm], [again, confirm, reset, confirm],
                  [again, size, confirm], [confirm, again, confirm], [reset, again, confirm], [size, confirm], [size, confirm, size, confirm])
        for order in orders:
            with self.subTest(order=[next(iter(step)) for step in order]):
                step, brief = self.brief(*typed, *order)
                self.assertEqual({row["source_basis_line_id"]: (row["section"], row["description"], float(row["quantity"]), row["unit"], row["approved_quote_amount"]) for row in brief},
                                 {PM: ("Project management fee", "Site office, hired", 2, "nos", 1000), WASTE: ("Site services", "2 x skip hire, 3 trips", 1, "lot", 120)})
                self.assertFalse([message for message in step["said"] if "replaced" in message])

    def test_the_excel_has_the_typed_price_in_every_order_of_steps(self):
        size, again, reset, confirm = self.SIZE, self.AGAIN, self.RESET, self.CONFIRM
        two = [*self.typed(PM, quantity="2", unit_price_override="500"), *self.typed(WASTE, unit_price_override="120")]
        lots = [*self.typed(PM, quantity="2", unit="lot", unit_price_override="500"), *self.typed(WASTE, unit="lot", unit_price_override="120")]
        orders = ([confirm], [reset, confirm], [size, confirm], [size, confirm, reset, confirm], [size, reset, confirm], [size, confirm, size, confirm],
                  [again, confirm], [again, size, confirm], [again, confirm, size, confirm], [again, size, confirm, reset, confirm], [again, confirm, reset, confirm],
                  [size, again, confirm], [reset, again, confirm], [size, confirm, again, confirm, reset, confirm])
        for name, typed, expected in (("2 x 500 and 120", two, {PM: (2, "nos", 1000), WASTE: (1, "nos", 120)}),
                                      ("2 lots x 500 and 1 lot x 120", lots, {PM: (2, "lot", 1000), WASTE: (1, "lot", 120)})):
            for order in orders:
                with self.subTest(name, order=" > ".join({"adopt": "re-analyse"}.get(key, key) for step in order for key in step)):
                    step, excel = self.through(*typed, *order)
                    self.assertEqual(excel, expected)
                    self.assertFalse([message for message in step["said"] if "replaced" in message])

    def test_a_quantity_staff_change_on_quote_basis_still_wins(self):
        size, again, confirm = self.SIZE, self.AGAIN, self.CONFIRM
        change = {"basis_quantity": {"id": PM, "value": "3"}}
        for order in ([change, confirm], [change, size, confirm], [size, change, confirm], [again, change, size, confirm], [change, again, confirm]):
            with self.subTest(order=[next(iter(step)) for step in order]):
                _, excel = self.through(*self.typed(PM, quantity="2", unit_price_override="500"), *order)
                self.assertEqual(excel, {PM: (3, "nos", 1500), WASTE: (1, "nos", 0)})

    def test_apply_leaves_the_rows_and_their_lines_as_staff_have_them(self):
        """A size does not change them, so nothing on them can count as a change after it."""
        typed = self.typed(PM, quantity="2", unit="lot", unit_price_override="500")
        for change in ([], [{"reword": {"id": WASTE, "text": "Waste disposal, twice a day"}}], [{"basis_quantity": {"id": PM, "value": "3"}}]):
            with self.subTest(change=change):
                before, after = run_steps(self, [{"adopt": FIRST_ANALYSIS}, {"tag": {"id": PM, "tag": "Include"}}, {"confirmed": True}, *typed, *change, self.SIZE])["steps"][-2:]
                own = lambda step: ([line for section in step["sections"] for line in section["lines"] if line["id"] in {PM, WASTE}],
                                    [item for item in step["line_items"] if item["source_basis_line_id"] in {PM, WASTE}])
                self.assertEqual(own(after), own(before))

    def test_apply_takes_an_item_of_the_old_booth_size_off_a_service_line_as_off_any_other(self):
        """Staff gave the line an item whose name holds the booth's size with Re, then applied another size."""
        item = {"pricing_keyword": "frame-6x6", "description": "Booth frame 6m x 6m"}
        passed = {"items": [item], "finding_id": "size-items", "notes": ["This line lost its item:", "These lines lost their item:"]}
        steps = [{"adopt": FIRST_ANALYSIS}, {"tag": {"id": PM, "tag": "Include"}}, {"reword": {"id": PM, "text": "Site office", "pricing_keyword": "frame-6x6"}}]
        value = json.dumps({"steps": [*steps, {**self.SIZE, "passed_items": passed}], "raw": True})
        done = subprocess.run([existing.require_node(self), "tests/standard_service_rows_harness.cjs"], input=value, cwd=existing.ROOT,
                              capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr[-3000:])
        items = [line.get("pricing_keyword", "") for step in json.loads(done.stdout)["steps"][-2:]
                 for section in step["raw"]["quote_basis_sections"] for line in section["lines"] if line["id"] == PM]
        self.assertEqual(items, ["frame-6x6", ""])

    def test_the_price_typed_last_is_the_one_a_re_analyse_keeps(self):
        """In the older Output of a quote reopened after Reset Draft, and beside a row that is X'd with a price of its own."""
        again, reset, confirm = self.AGAIN, self.RESET, self.CONFIRM
        fee = self.typed(PM, quantity="2", unit_price_override="500")
        waste = self.typed(WASTE, unit_price_override="120")
        for name, steps, expected in (
                ("reopened", [*fee, *waste, reset, {"reopened": True}, *self.typed(PM, unit_price_override="600"), again, confirm], {PM: (2, "nos", 1200), WASTE: (1, "nos", 120)}),
                ("beside an X'd row", [*waste, {"tag": {"id": WASTE, "tag": "Exclude"}}, confirm, *self.typed(PM, quantity="2", unit="lot", unit_price_override="500"), again, confirm],
                 {PM: (2, "lot", 1000), WASTE: (1, "nos", 120)})):
            with self.subTest(name):
                self.assertEqual(self.through(*steps)[1], expected)

    def test_a_row_that_asks_for_a_price_asks_after_confirm(self):
        size, again, reset, confirm = self.SIZE, self.AGAIN, self.RESET, self.CONFIRM
        asks = [*self.typed(PM, unit_price_override="500"), *self.typed(PM, unit="lot")]
        for order in ([confirm], [size, confirm], [reset, confirm], [size, confirm, reset, confirm], [again, size, confirm], [size, again, confirm], [reset, again, confirm]):
            with self.subTest(order=[next(iter(step)) for step in order]):
                step, excel = self.through(*asks, *order)
                self.assertEqual(list(excel), [WASTE], "the fee has no amount until staff price it")
                [fee] = [row for row in step["output_rows"] if row["source_basis_line_id"] == PM]
                self.assertEqual((fee["unit"], fee["price_mode"], fee["pricing_authority"].get("price")), ("lot", "Priced", None))


class IncludedRowInAnOlderDraftTest(unittest.TestCase):
    """An older saved quote reopened in the page, with what the page says about its rows set against the server (#569)."""

    run_steps = run_steps

    def setUp(self):
        fixture = existing.WebappServerTest()  # the synthetic pricing reference and company profile
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)

    # An Included row exactly as release 9dfb600 saves it once staff retype its words there: still Included, but its
    # price record is "historical", so the page shows "???" for it.
    REWORDED_ON_AN_EARLIER_RELEASE = {
        "section": "Project management fee", "description": "Lump sum for project management and site coordination",
        "quantity": 1, "unit": "nos", "price_mode": "Included", "unit_price_override": "", "catalog_description": "",
        "pricing_reference_description": "", "pricing_keyword": "", "source_basis_line_id": PM, "category_order": "",
        "item_order": "", "basis_order": "", "status": "included", "amount": 0, "approved_quote_amount": 0,
        "display_price": "Included",
    }

    def included_row(self, variant, **changes):
        item = {**self.REWORDED_ON_AN_EARLIER_RELEASE, **changes}
        if variant is not None:
            item["pricing_authority"] = webapp.build_pricing_authority(
                variant, item, price=0, reference_authority={"detail": {"currency": "SGD"}})
        return item

    def saved_quote(self, rows, *, lifecycle="RECOVERED", **draft):
        """A saved quote holding these Output rows, and the pricing reference it was priced from."""
        payload = existing.recovered_convergence_payload(include_included_row=False)
        saved = payload["quote_session"]["draft_state"]
        snapshot = saved["quoteDetails"]["commercial_snapshot"]
        snapshot.update(lifecycle=lifecycle, origin="session_recovery" if lifecycle == "RECOVERED" else "new_quote")
        saved.update(quoteCommercialLifecycle=lifecycle, outputRows=rows, basisConfirmed=True, activeSidePanel="output",
                     pricingReferenceId=snapshot["pricing_basis"]["id"], pricingReferenceSource=snapshot["pricing_basis"]["source"], **draft)
        return payload

    def open_saved_quote(self, payload, *, included=None, view_only=False, reference_changed=False):
        """Reopen it through the page's own restore (then press Included on a row): what Output says, step by step."""
        basis = payload["quote_session"]["draft_state"]["quoteDetails"]["commercial_snapshot"]["pricing_basis"]
        steps = [{"reopen": payload["quote_session"]["draft_state"], "view_only": view_only, "output": True}]
        if included is not None:
            steps.append({"included": included, "output": True})
        reference = {"id": basis["id"], "source": basis["source"], "digest_sha256": basis["digest"], "currency": basis["currency"]}
        if reference_changed:
            reference["digest_sha256"] = "sha256:" + "0" * 64
        outputs = [step["output"] for step in self.run_steps(steps, reference=reference)["steps"]]
        for output in outputs:
            self.assertEqual(output["review"], reference_changed, "held for its commercial details only when the reference changed")
        return outputs

    def server_errors(self, payload, output):
        """What the server answers when this page asks for the Excel: the page sends its own rows."""
        request = copy.deepcopy(payload)
        request["quote_session"]["draft_state"]["outputRows"] = output["rows"]
        request["line_items"] = output["line_items"]
        return webapp.validate_generation_payload(request)

    def test_an_included_row_the_server_refuses_is_named_and_one_it_takes_is_not(self):
        # #569: an older draft can hold an Included row whose price record the server does not trust. The page said
        # nothing and the Excel was refused without naming a row. It may name only a row the server refuses.
        trusted = self.included_row("included", source_basis_line_id=WASTE, section="Waste disposal", description="Waste disposal")
        stale = self.included_row("included")
        stale["pricing_authority"]["context"]["description"] = "Lump sum for project management"
        cases = (
            ("reworded on an earlier release", self.included_row("historical"), "RECOVERED", True),
            ("saved before rows had a price record", self.included_row(None), "RECOVERED", True),
            ("price record for other words", stale, "RECOVERED", True),
            ("no price given yet", self.included_row("none"), "RECOVERED", True),
            ("Included and trusted", self.included_row("included"), "RECOVERED", False),
            # The server checks price records up front only once the quote owns its commercial details; before that the
            # Excel stops at the row, and Output names it then (tests.test_copied_lines_prices_browser).
            ("reworded, in a quote that does not own its details yet", self.included_row("historical"), "NEW_UNINITIALISED", False),
        )
        named = "Row 2: Unit price is required. Choose Included again or enter a price."
        for name, row_under_test, lifecycle, refused in cases:
            with self.subTest(name):
                payload = self.saved_quote([trusted, row_under_test], lifecycle=lifecycle)
                [output] = self.open_saved_quote(payload)
                self.assertEqual(output["lifecycle"], lifecycle)
                self.assertEqual(self.server_errors(payload, output), [webapp.QUOTE_COMMERCIAL_REVIEW_MESSAGE] if refused else [])
                expected = {"off": True, "why": "Price every row first.", "named": [named]} if refused else {"off": False, "why": "", "named": []}
                self.assertEqual((output["excel"], output["pdf"]), (expected, expected))
                self.assertEqual(output["status"], "Needs pricing" if refused else "Ready")

    def test_included_again_puts_the_named_row_right(self):
        payload = self.saved_quote([self.included_row("historical")])
        before, after = self.open_saved_quote(payload, included=0)
        self.assertEqual((before["amounts"], before["excel"]["off"]), (["???"], True))
        # The message it answered is gone at once, and the server takes the row as it now is.
        self.assertEqual(after["errors_after_step"], [])
        self.assertEqual((after["amounts"], after["status"]), (["Included"], "Ready"))
        self.assertEqual((after["excel"]["off"], after["pdf"]["off"]), (False, False))
        self.assertEqual(self.server_errors(payload, after), [])
        self.assertEqual([item["approved_quote_amount"] for item in after["line_items"]], [0])

    def test_files_already_made_for_an_older_quote_still_open(self):
        # A PDF made earlier opens as it is, and so does the Excel of a quote opened to read: the server does not price
        # them again. An editable quote's Download Excel makes a new file, which the server refuses.
        files = {"downloadFile": {"name": "quotation.xlsx", "url": "/synthetic.xlsx"}, "pdfFile": {"name": "quotation.pdf", "url": "/synthetic.pdf"},
                 "outputRevision": 3, "downloadFileRevision": 3, "pdfFileRevision": 3}
        payload = self.saved_quote([self.included_row("historical")], **files)
        for view_only, excel_off in ((True, False), (False, True)):
            with self.subTest(view_only=view_only):
                [output] = self.open_saved_quote(payload, view_only=view_only)
                self.assertEqual((output["excel"]["off"], output["pdf"]["off"]), (excel_off, False))
                self.assertEqual(output["status"], "Ready" if view_only else "Needs pricing")
        # Off for another reason (its pricing reference has changed since): View PDF gives that reason, not a row to price.
        [held] = self.open_saved_quote(payload, reference_changed=True)
        self.assertEqual((held["pdf"]["off"], held["pdf"]["named"]), (True, []))
        self.assertNotEqual(held["pdf"]["why"], "Price every row first.")
        # An edit since then: neither file is the quote's any more.
        [edited] = self.open_saved_quote(self.saved_quote([self.included_row("historical")], **{**files, "outputRevision": 4}))
        self.assertEqual((edited["excel"]["off"], edited["pdf"]["off"]), (True, True))


if __name__ == "__main__":
    unittest.main()
