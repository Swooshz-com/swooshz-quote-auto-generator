"""#446: a line with no catalogue match costs a draft one read of the pricing reference, not one read per candidate row.

Work is counted in function calls, so a slow machine cannot fail it. Synthetic data and a mocked provider only.
"""
import contextlib
import random
import sys
import unittest
from unittest import mock

from tests import test_duplicate_rows as drafts
from tests import test_pricing_catalog_prompt as catalog_prompt

webapp = drafts.webapp
from webapp import quote_engine  # noqa: E402

OBJECTS = ("counter", "wall", "panel", "shelf", "bench", "fascia", "cabinet", "table", "plinth", "door")
QUALITIES = ("curved", "straight", "laminated", "fabric", "white", "black", "tall", "printed", "storage", "glass")


def mixed_rows(count):
    """Rows that share objects and qualities, so that one line has candidates across the whole reference."""
    rows = []
    for number in range(1, count + 1):
        thing, other = OBJECTS[number % 10], OBJECTS[(number // 10 + number) % 10]
        quality = QUALITIES[(number // 3) % 10]
        rows.append({
            "id": catalog_prompt.row_id(number), "section": "Synthetic", "unit_hint": "nos",
            "description": f"nos {quality} {thing} module {number:03d}", "sale_unit_price": 10 + number,
            "match_terms": [f"{quality} {thing}", f"{thing} module {number:03d}"],
            "object_families": [f"{thing} module", f"{quality} {thing}", f"{thing} {other}"],
        })
    return rows


@contextlib.contextmanager
def counted_calls():
    """Every Python and built-in call made inside the block."""
    total = [0]

    def count(_frame, event, _argument):
        if event in ("call", "c_call"):
            total[0] += 1

    previous = sys.getprofile()
    sys.setprofile(count)
    try:
        yield total
    finally:
        sys.setprofile(previous)


def unmatched(number):
    words = ("curved synthetic module bench with shelf", "tall synthetic module wall near a table",
             "printed synthetic module fascia over black counter")[number]
    return {**drafts.line(f"unmatched-{number}", 1, keyword=False), "text": words}


class UnmatchedLineCostTest(unittest.TestCase):
    """Full drafts through `draft_quote_basis`."""

    def drafts_on(self, rows):
        scaffold = drafts.DuplicateRowsDraftTest()
        self.addCleanup(scaffold.doCleanups)
        with mock.patch.object(catalog_prompt, "synthetic_rows", return_value=rows):
            scaffold.setUp()
        return scaffold

    def extra_line_work(self, rows):
        """The calls that a second and a third unmatched line add to a draft, for each line."""
        scaffold = self.drafts_on(rows)
        work = []
        judge = webapp.pricing_selection_compatibility_refusal
        with mock.patch.object(webapp, "pricing_selection_compatibility_refusal", side_effect=judge) as judged:
            scaffold.draft([unmatched(number) for number in range(3)])
        self.assertGreaterEqual(judged.call_count, 3 * len(rows), "every row is a candidate, or there is no work to count")
        for count in (1, 3):
            with counted_calls() as calls:
                scaffold.draft([unmatched(number) for number in range(count)])
            work.append(calls[0])
        return (work[1] - work[0]) / 2

    def test_work_for_an_unmatched_line_grows_with_the_reference_not_its_square(self):
        for name, rows in (("rows alike", catalog_prompt.synthetic_rows), ("mixed rows", mixed_rows)):
            with self.subTest(reference=name):
                growth = self.extra_line_work(rows(90)) / self.extra_line_work(rows(30))
                # Three times the rows is three times the work. Reading every row for each candidate makes it nine.
                self.assertLess(growth, 4)

    def test_the_next_draft_reads_a_changed_reference_afresh(self):
        def suggested(description):
            [bench, other] = mixed_rows(2)
            bench.update(description=description, match_terms=[], object_families=["bench"])
            other.update(description="nos tall plinth", match_terms=[], object_families=["plinth"])
            line = {**unmatched(0), "text": "curved bench with shelf"}
            scaffold = self.drafts_on([bench, other])
            [found] = scaffold.basis(scaffold.draft([line])).values()
            return [(match["pricing_keyword"], match["description"]) for match in found.get("possible_pricing_matches", [])]

        for _ in range(2):  # The same row ID each time: only the reference's wording changes.
            for description in ("nos curved bench", "nos bench with storage"):
                self.assertEqual(suggested(description), [(catalog_prompt.row_id(1), description)])
            self.assertEqual(suggested("nos round bench"), [])


class SharedCatalogEvidenceTest(unittest.TestCase):
    """One `CatalogEvidence` used for many lines and rows answers as the catalogue read afresh for each."""

    RELATIONS = ("", "", "", " beside ", " in front of ")

    def phrase(self, count):
        return " ".join(self.random.choice(OBJECTS[:6] + QUALITIES[:6] + ("module", "055")) for _ in range(count))

    def wording(self, rows):
        name = self.random.choice(rows)["description"]
        detail = self.phrase(self.random.randint(1, 4)) + self.random.choice(self.RELATIONS) + self.phrase(1)
        return self.random.choice((detail, f"[ {name} ] - {detail}", f"{name} {detail}", f"{detail} {name}", f"[ {name} ]"))

    def rows(self):
        return [{
            "id": f"row-{self.random.choice((number, number, number, 0))}",
            "description": f"{self.random.choice(('nos', 'sqm', 'm run'))} {self.phrase(self.random.randint(1, 3))}",
            "object_families": [self.phrase(self.random.randint(1, 2)) for _ in range(self.random.randint(0, 2))],
        } for number in range(self.random.choice((1, 4, 9)))]

    def setUp(self):
        self.random = random.Random(446)

    def test_shared_evidence_answers_as_a_fresh_read_does(self):
        answers = set()
        for _ in range(150):
            rows = self.rows()
            shared = quote_engine.CatalogEvidence(rows)
            for line_text, detail in [(self.wording(rows), self.wording(rows)) for _ in range(4)]:
                for item in (*rows, {"description": self.phrase(2), "object_families": [self.phrase(1)]}):
                    contradicts = quote_engine.catalog_line_contradicts_item(line_text, item, catalog_items=rows)
                    self.assertEqual(
                        quote_engine.catalog_line_contradicts_item(line_text, item, catalog_items=shared), contradicts)
                    unresolved = quote_engine.unresolved_detail_contradicts_selected_reference(
                        detail, line_text, item, catalog_items=rows)
                    self.assertEqual(quote_engine.unresolved_detail_contradicts_selected_reference(
                        detail, line_text, item, catalog_items=shared), unresolved)
                    answers.add((contradicts, unresolved))
        self.assertEqual(len(answers), 4)

    def test_a_row_from_outside_the_catalogue_is_read_each_time(self):
        rows = [{"id": "wall", "description": "nos wall", "object_families": ["wall"]}]
        shared = quote_engine.CatalogEvidence(rows)
        quote_line = {"description": "nos black wall"}
        self.assertFalse(quote_engine.catalog_line_contradicts_item("black panel", quote_line, catalog_items=shared))
        quote_line["description"] = "nos white wall"
        self.assertTrue(quote_engine.catalog_line_contradicts_item("black panel", quote_line, catalog_items=shared))

    def test_detail_evidence_follows_the_rule_family_by_family(self):
        def rule(families, own, detail, full, established):
            """The rule as one comparison of the detail with each family of the other rows."""
            for family in families - own:
                if family <= full:
                    return True
                shared = family & detail
                if any(known <= detail and shared <= known for known in own):
                    continue
                if any((family - known) & detail and family & known and (established or family & known & detail)
                       for known in own):
                    return True
            return False

        def some(limit):
            return frozenset(self.random.sample("abcdefg", self.random.randint(0, limit)))

        answers = []
        for _ in range(6000):
            families = frozenset(some(3) for _ in range(self.random.randint(0, 5))) - {frozenset()}
            own = frozenset(self.random.sample(sorted(families, key=sorted), min(len(families), self.random.randint(0, 2))))
            detail, full, established = some(4), some(2), self.random.random() < 0.5
            evidence = quote_engine.DetailFamilyEvidence(families, detail, full)
            answer = evidence.names_other_family(own, selected_reference_established=established)
            self.assertEqual(answer, rule(families, own, detail, full, established), (families, own, detail, full, established))
            answers.append(answer)
        self.assertGreater(min(answers.count(True), answers.count(False)), 500)


if __name__ == "__main__":
    unittest.main()
