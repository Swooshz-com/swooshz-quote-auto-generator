"""A staff quote's line whose name the AI wrote in square brackets, `[ name ] - detail` (#446).

A canned AI reply goes through the real staff analysis and draft (`tests/quote_steps_support.py`); only the network
call is replaced. The name is shown where it leaves the line as it was: the same place on the page, the same choices,
quantity and unit. All data is made up.
"""
import copy
import json
import subprocess
import unittest

from tests import quote_steps_support as sup
from tests import test_webapp as existing
from tests.gateway_test_support import FixtureHttpResponse, responses_envelope
from webapp import quote_steps

s = sup.s


class StaffBracketedLinesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.world = cls.enterClassContext(sup.composed_world())
        storage, reference_id = cls.world.fixture.storage, cls.world.authority.pricing_reference_id
        reference = storage.pricing_reference_detail(reference_id, source="company")
        storage.save_pricing_reference({**reference, "items": [*reference["items"], existing.with_required_pricing_metadata({
            "id": "straight-wall", "section": "Graphics", "description": "Straight timber wall", "unit_hint": "m",
            "internal_cost": 60, "markup_multiplier": 2})]})

    def draft(self, lines, *, tag="Confirm", keyword=None, row_words=None):
        """These lines (id: words, quantity, unit) in one staff draft: what the page then holds for each."""
        lines = {**lines, "platform": ("Synthetic raised platform", 36, "sqm")}
        body = {
            "project": {"booth_width": 6, "booth_depth": 6}, "analysis_findings": [],
            "quote_basis_sections": [{"id": "graphics", "title": "Graphics", "lines": [
                {"id": line_id, "tag": tag, "text": text, "confidence_pct": 90, "quantity": quantity, "unit": unit,
                 "pricing_keyword": keyword} for line_id, (text, quantity, unit) in lines.items()]}],
            "line_items": [
                {"source_basis_line_id": line_id, "section": "Graphics", "description": (row_words or {}).get(line_id, text),
                 "quantity": quantity, "unit": unit, "pricing_keyword": keyword or "", "price_mode": "Priced",
                 "display_price": None} for line_id, (text, quantity, unit) in lines.items()],
        }

        def answer(request):
            return FixtureHttpResponse(responses_envelope(json.loads(request.data)["model"], json.dumps(body)))
        with sup.real_provider_path(self.world, answer):
            quote = self.world.create(self.world.staff()).request_id
            self.world.runner.run_once()
        record = self.world.request(quote)
        self.assertEqual(record.state, "awaiting_confirmation")
        self.payload = {**self.world.steps._payload(record), **quote_steps.confirmed_basis(record.json("basis_json")),
                        "session_id": "quote-" + "a1" * 12}
        rows = {row["source_basis_line_id"]: row for row in s.project_deferred_pricing(
            copy.deepcopy(self.payload), copy.deepcopy(self.payload["line_items"]), self.world.fixture.auth, offer=True)}
        return {line["id"]: (line, rows[line["id"]]) for section in self.payload["quote_basis_sections"]
                for line in section["lines"] if line["id"] != "platform"}

    def offered(self, line, row):
        """The page's own check for "Price to be discussed" (app.js `basisUnmatchedOffer`)."""
        return bool(row.get("unmatched_pricing_offer") and not line.get("pricing_keyword")
                    and not line.get("possible_pricing_matches") and line["text"] == row["description"])

    def test_the_name_is_shown_where_the_line_stays_the_line_it_was(self):
        lines = {"sofa": ("[ Two seater sofa ] - grey", 4, "nos"), "ring": ("[ Hanging ring sign ] - Two sided", 5, "nos"),
                 "shelf": ("[ Glass shelf ] - 3 nos per cabinet", 12, "nos")}
        words = {"sofa": "Two seater sofa - grey", "ring": "Hanging ring sign - Two sided",
                 "shelf": "Glass shelf - 3 nos per cabinet"}
        for tag in ("Confirm", "Custom"):
            with self.subTest(tag=tag):
                drafted = self.draft(lines, tag=tag)
                self.assertEqual({line_id: row["description"] for line_id, (_, row) in drafted.items()}, words)
                # As before: a Custom line keeps its brackets here, so its words are not its row's and it has no offer.
                self.assertEqual({self.offered(line, row) for line, row in drafted.values()}, {tag == "Confirm"})

    def test_a_line_staff_can_price_is_never_hidden_as_a_booth_size(self):
        # With the name in front these read as the booth's own size, and the page left them out of the quote.
        lines = {"carpet": ("[ Floor area carpet ] - 6m x 6m needle punch, grey", 1, "lot"),
                 "size-in-name": ("[ Booth floor area 6m x 6m ] - needle punch carpet", 1, "lot"),
                 "area": ("[ Floor area ] - 36 sqm needle punch carpet", 31, "sqm"),
                 "platform-size": ("[ Stand size platform ] - 100mm high, 6m x 6m", 2, "lot"),
                 "takeoff": ("[ Booth carpet ] - grey, area takeoff 36 sqm", 3, "lot")}
        for tag, keyword in (("Confirm", None), ("Custom", None), ("Confirm", "no-such-row")):
            with self.subTest(tag=tag, keyword=keyword):
                for line_id, (line, row) in self.draft(lines, tag=tag, keyword=keyword).items():
                    self.assertFalse(s.is_informational_dimension_basis_line(line), (line_id, line["text"]))
                    self.assertFalse(s.is_informational_dimension_text(row["description"]), (line_id, row["description"]))

    def test_a_booth_size_stays_out_of_the_quote(self):
        # The other way round: a name in front must not turn the booth's own size into a line to price.
        lines = {"screen": ("[ Timber screen ] - booth size 6m x 6m", 1, "lot")}
        [(line, _)] = self.draft(lines).values()
        self.assertTrue(s.is_informational_dimension_basis_line(line), line["text"])

    def test_the_page_takes_no_line_for_one_of_its_standard_services(self):
        # The page leaves out a suggested line whose words name one of its two standard services.
        lines = {"desk": ("[ Project management desk ] - white", 1, "nos"), "bin": ("[ Waste disposal bin ] - steel", 2, "nos")}
        self.assertEqual({line_id: line["text"] for line_id, (line, _) in self.draft(lines).items()},
                         {"desk": "white", "bin": "steel"})

    def test_a_name_never_changes_whether_a_line_is_left_out_or_what_it_may_be_matched_to(self):
        lines = {"others": ("[ Counter by others ] - white", 1, "nos"), "listed": ("[ Straight timber wall ] - grey", 2, "m")}
        drafted = self.draft(lines)
        self.assertEqual({line_id: line["text"] for line_id, (line, _) in drafted.items()}, {"others": "white", "listed": "grey"})
        for line_id, (line, row) in drafted.items():
            with self.subTest(line=line_id):
                self.assertFalse(s.line_has_exclusion_scope(line["text"]))
                self.assertFalse(line.get("possible_pricing_matches"))
                self.assertTrue(self.offered(line, row))

    def test_a_custom_line_whose_row_holds_only_the_name_keeps_its_price_later_offer(self):
        lines = {"sofa": ("[ Two seater sofa ] - grey", 4, "nos"), "ring": ("[ Hanging ring sign ] - Two sided", 5, "nos")}
        drafted = self.draft(lines, tag="Custom", row_words={"sofa": "Two seater sofa", "ring": "Hanging ring sign"})
        for line_id, words in (("sofa", "Two seater sofa - grey"), ("ring", "Hanging ring sign - Two sided")):
            with self.subTest(line=line_id):
                line, row = drafted[line_id]
                self.assertEqual((line["text"], row["description"]), (words, words))
                self.assertTrue(self.offered(line, row))

    def test_a_row_in_other_words_keeps_its_price_later_offer(self):
        # The row names an item the reference does not hold, so it keeps the AI's own words: here the detail.
        lines = {"sofa": ("[ Two seater sofa ] - grey", 4, "nos")}
        [(line, row)] = self.draft(lines, tag="Confirm", keyword="no-such-row", row_words={"sofa": "grey"}).values()
        self.assertEqual((line["text"], self.offered(line, row)), ("grey", True))

    def test_the_unit_beside_the_count_in_the_detail_is_kept(self):
        for unit in ("nos", "sqm", "pcs", "lot"):
            with self.subTest(unit=unit):
                [(line, row)] = self.draft({"arch": (f"[ Lit arch ] - 28 {unit} two sided", 28, None)}).values()
                kept = s.normalize_pricing_unit(unit)
                self.assertEqual((float(line["quantity"]), line["unit"], line["text"]), (28, kept, "Lit arch - two sided"))
                self.assertEqual((row["unit"], row["description"]), (kept, "Lit arch - two sided"))

    def test_no_unit_is_read_from_a_name(self):
        lines = {"beam": ("[ m length x 2 x 3 beam ] - grey", 4, None)}
        for tag in ("Confirm", "Custom"):
            with self.subTest(tag=tag):
                [(line, row)] = self.draft(lines, tag=tag).values()
                self.assertEqual((line.get("unit") or "", row.get("unit") or "", row["description"]), ("", "", "grey"))


class StandardServiceWordsTest(unittest.TestCase):
    def test_the_standard_services_are_the_page_s_own(self):
        source = (existing.ROOT / "webapp/static/app.js").read_text(encoding="utf-8")
        names = ("function basisDisplayTitle(", "function sectionTitleKey(", "function standardServiceCoreTerms(")
        parts = [source[source.index("const STANDARD_SERVICE_ROWS"):].split("\n]);\n")[0] + "\n]);"]
        parts += [source[source.index(name):].split("\n}\n")[0] + "\n}" for name in names]
        script = "\n".join(parts) + "\nconsole.log(JSON.stringify(STANDARD_SERVICE_ROWS.map(standardServiceCoreTerms)));"
        node = existing.shutil.which("node")
        self.assertTrue(node, "Node.js is needed for the page's own rule.")
        done = subprocess.run([node, "-e", script], capture_output=True, text=True, encoding="utf-8", check=True)
        self.assertEqual({frozenset(terms) for terms in json.loads(done.stdout)}, set(s.STANDARD_SERVICE_CORE_TERMS))


if __name__ == "__main__":
    unittest.main()
