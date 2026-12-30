"""#446: each step of a quote reads the pricing reference once, not again for each line or for each candidate row.

Work is counted in function calls, so a slow machine cannot fail it. Synthetic data and a mocked provider only.
"""
import cProfile
import copy
import gc
import random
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


def calls_made(work):
    """Every Python and built-in call made by `work`, and not the clean-up of what earlier tests left behind."""
    profile = cProfile.Profile()
    gc.collect()
    gc.disable()
    try:
        profile.runcall(work)
    finally:
        gc.enable()
    return sum(entry.callcount for entry in profile.getstats())


def unmatched(number):
    words = ("curved synthetic module bench with shelf", "tall synthetic module wall near a table",
             "printed synthetic module fascia over black counter")[number]
    return {**drafts.line(f"unmatched-{number}", 1, keyword=False), "text": words}


class LeftOver:
    """An object only a garbage collection frees, and which then makes calls, as other tests leave behind."""

    def __init__(self):
        self.itself = self

    def __del__(self):
        len("")


class CallCountTest(unittest.TestCase):
    def test_the_clean_up_of_what_other_tests_left_is_not_counted_as_work(self):
        for _ in range(200):
            LeftOver()
        self.assertLess(calls_made(gc.collect), 200)


class LineCostTest(unittest.TestCase):
    """What one more line adds to each step of a quote, in calls, as the pricing reference grows."""

    def drafts_on(self, rows):
        scaffold = drafts.DuplicateRowsDraftTest()
        self.addCleanup(scaffold.doCleanups)
        with mock.patch.object(catalog_prompt, "synthetic_rows", return_value=rows):
            scaffold.setUp()
        return scaffold

    @staticmethod
    def extra_line_work(step, lines):
        """The calls that each line after the first adds to `step`, which has run on them before."""
        first, every = calls_made(lambda: step(lines[:1])), calls_made(lambda: step(lines))
        return (every - first) / (len(lines) - 1)

    @staticmethod
    def matched(rows):
        """Lines the AI matched to a row, each with a detail of its own."""
        return [{**drafts.line(f"matched-{number}", number), "text": f"[ {rows[number - 1]['description']} ] - {detail}"}
                for number, detail in ((3, "with lights"), (14, "near entrance"), (25, "for storage"))]

    def steps(self, scaffold, rows):
        """Every step that prices a matched line, as work on the lines that the AI sent."""
        lookup = webapp.pricing_catalog_runtime_lookup({"items": rows})

        def tagged(sections, tag):
            return [{**section, "lines": [{**line, "tag": tag} for line in section["lines"]]} for section in sections]

        def drafted(lines):
            draft = scaffold.draft(lines)
            return draft["pricing_reference_basis"], {
                **scaffold.payload(), "pricing_analysis_seal": draft["pricing_analysis_seal"], "line_items": draft["line_items"],
                "quote_basis_sections": tagged(draft["quote_basis_sections"], "Include"),
            }

        # Made here, so that no step's count holds the draft it starts from.
        prepared = {count: drafted(self.matched(rows)[:count]) for count in (1, 3)}

        def step(work):
            def run(lines):
                basis, payload = copy.deepcopy(prepared[len(lines)])
                work(payload, (basis["source"], basis["id"], basis["digest"], basis["currency"]))
            return run

        def without(values, *keys):
            return [{key: value for key, value in each.items() if key not in keys} for each in values]

        def unpriced(payload):
            return [{**row, "pricing_authority": {"variant": "none"}} for row in payload["line_items"]]

        def priced(items):
            self.assertEqual({item["pricing_authority"]["variant"] for item in items}, {"catalog"}, items)

        def confirmed(payload, reference):
            """The ledger once staff confirm every line's row."""
            choices = [{"source_basis_line_id": line["id"], "catalog_item_id": line["pricing_keyword"], "expected_revision": 0}
                       for section in payload["quote_basis_sections"] for line in section["lines"]]
            ledger = {"revision": 0, "rows": {}}
            draft = {"lineItems": unpriced(payload), "quoteBasisSections": payload["quote_basis_sections"]}
            outcomes, _changed = webapp.plan_pricing_selection_grants(choices, ledger, draft, reference, lookup, {})
            self.assertEqual({outcome["status"] for outcome in outcomes}, {"selected"}, outcomes)
            return choices, ledger

        def reincluded(payload, reference):
            choices, ledger = confirmed(payload, reference)
            sections = payload["quote_basis_sections"]
            saved = {"lineItems": payload["line_items"], "quoteBasisSections": tagged(sections, "Exclude")}
            self.assertEqual(webapp.pricing_reinclude_refusals(
                [{**choice, "reinclude": True} for choice in choices], {"draft_state": saved, "pricing_ledger": ledger},
                {**ledger, "origin": "current"}, {"lineItems": payload["line_items"], "quoteBasisSections": sections},
                payload, reference, lookup, scope="", session_id=""), {})

        def granted(payload, reference):
            _choices, ledger = confirmed(payload, reference)
            payload["line_items"] = unpriced(payload)
            priced(webapp.line_items_with_confirmed_basis_selections(
                payload, payload["line_items"], ledger_view=webapp.PricingLedgerView(ledger)))

        def named_from_rows(payload, _reference):
            # One section for each line, so that its one row names it.
            lines = [line for section in payload["quote_basis_sections"] for line in without(section["lines"], "pricing_keyword")]
            named = webapp.quote_basis_sections_with_catalog_exact_lines(
                [{"id": f"section-{line['id']}", "title": line["id"], "lines": [{**line, "tag": "Confirm"}]} for line in lines],
                [{**row, "section": row["source_basis_line_id"]} for row in payload["line_items"]],
                list(lookup.values()), provider_result=True)
            self.assertTrue(all(line.get("pricing_keyword") for section in named for line in section["lines"]), named)

        def priced_from_lines(payload, _reference, **reviewed):
            items = without(unpriced(payload), "pricing_keyword")
            sections = webapp.quote_basis_sections_with_catalog_exact_lines(
                payload["quote_basis_sections"], items, list(lookup.values()), **reviewed)
            items = webapp.line_items_with_resolved_basis_catalog(items, sections, lookup, **reviewed)
            self.assertTrue(all(item.get("pricing_keyword") for item in items), items)

        return {
            "draft": lambda lines: priced(scaffold.draft(lines)["line_items"]),
            "review": step(lambda payload, _: priced(webapp.price_line_items(payload).line_items)),
            "review of unpriced rows": step(
                lambda payload, _: priced(webapp.price_line_items({**payload, "line_items": unpriced(payload)}).line_items)),
            "lines named from their rows": step(named_from_rows),
            "rows priced from their lines": step(priced_from_lines),
            "reviewed rows priced from their lines": step(
                lambda payload, reference: priced_from_lines(payload, reference, reviewed_selection=True)),
            "Confirm pricing": step(confirmed),
            "re-included rows": step(reincluded),
            "confirmed rows": step(granted),
            "final rows": step(lambda payload, _: priced(webapp.normalize_line_items_for_final_brief(payload))),
            "rows kept as sent": step(lambda payload, _: priced(webapp.normalize_line_items(payload, keep_rows=True))),
        }

    def test_a_matched_line_costs_the_same_on_a_larger_reference(self):
        work = {}
        for size in (30, 120):
            rows = mixed_rows(size)
            lines = self.matched(rows)
            for name, step in self.steps(self.drafts_on(rows), rows).items():
                step(lines)
                work[name, size] = self.extra_line_work(step, lines)
        for name in {name for name, _size in work}:
            with self.subTest(step=name):
                self.assertGreater(work[name, 30], 0)
                # Reading the reference, or one index of it, again for each line is a call or more for every added row.
                self.assertLess(work[name, 120] - work[name, 30], 120 - 30)

    def test_work_for_an_unmatched_line_grows_with_the_reference_not_its_square(self):
        lines = [unmatched(number) for number in range(3)]
        judge = webapp.pricing_selection_compatibility_refusal
        for name, rows in (("rows alike", catalog_prompt.synthetic_rows), ("mixed rows", mixed_rows)):
            with self.subTest(reference=name):
                work = {}
                for size in (30, 60, 120):
                    draft = self.drafts_on(rows(size)).draft
                    with mock.patch.object(webapp, "pricing_selection_compatibility_refusal", side_effect=judge) as judged:
                        draft(lines)
                    self.assertGreaterEqual(judged.call_count, 3 * size, "every row is a candidate, or there is no work to count")
                    work[size] = self.extra_line_work(draft, lines)
                # Each added row costs a line the same at every size. One call for every row, made again for each
                # candidate row, would cost an added row 180 calls at the larger sizes and 90 at the smaller ones.
                added_row = [(work[60] - work[30]) / 30, (work[120] - work[60]) / 60]
                self.assertLess(added_row[1] - added_row[0], 180 - 90)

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
