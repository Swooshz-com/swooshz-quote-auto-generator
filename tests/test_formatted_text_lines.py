"""A formatted text of a quote keeps its plain line breaks when the quote is saved, opened again or copied (#209 row 109).

Payment terms typed or pasted with plain breaks came out as separate numbered terms in the first Excel and as one term in
every later one. The page's own journey, from a company profile to the Excel and PDF of a copy, is the part "terms" of
scripts/playwright-duplicate-quote.mjs. Made-up data only.
"""
import base64
import contextlib
import copy
import json
import sqlite3
import unittest
from unittest import mock

from scripts import generate_quote
from tests import quote_steps_support as sup
from tests import test_finished_quote_kept as kept
from tests import test_generation_admission as admission
from tests import test_webapp as existing
from tests.test_libreoffice_workbook_values import workbook_cells

s = admission.s
KEYS = sorted(s.RICH_TEXT_DETAIL_KEYS)
LIMIT = s.SAVED_DRAFT_TEXT_MAX_CHARS
# A finished quote as release b0bbdb2 stored it, and the draft its page sent. That release joined the lines.
EARLIER = json.loads((existing.ROOT / "tests" / "fixtures" / "finished-quote-b0bbdb2.json").read_text(encoding="utf-8"))
TERMS = ["50% on confirmation", "30% before build-up", "20% after the show"]


def saved_texts(texts):
    """These formatted texts as a saved draft holds them."""
    return s.quote_session_draft_state({"draft_state": {"quoteDetails": {"rich_text": texts}}})["quoteDetails"]["rich_text"]


class SavedTextTest(unittest.TestCase):
    def test_every_formatted_text_keeps_its_lines(self):
        for name, typed, kept_text in (
            ("plain", "First  line \n\tsecond line", "First line\nsecond line"),
            ("Windows", "First line\r\nsecond line", "First line\nsecond line"),
            ("Mac", "First line\rsecond line", "First line\nsecond line"),
            ("an empty line", "\n\nFirst line\n \nsecond line\n\n", "First line\n\nsecond line"),
            ("inside markup", "<div>First <b>line\nsecond</b> line</div>", "<div>First <b>line\nsecond</b> line</div>"),
            ("its own markup", "<div>First line</div><p>second<br>line</p>", "<div>First line</div><p>second<br>line</p>"),
            ("other white space", "First\u00a0line\u2028second\x0bline", "First line second line"),
        ):
            with self.subTest(name):
                saved = saved_texts(dict.fromkeys(KEYS, typed))
                self.assertEqual(saved, dict.fromkeys(KEYS, kept_text))
                self.assertEqual(saved_texts(saved), saved, "saving it again changes it")

    def test_a_text_at_the_length_limit(self):
        for name, typed in (("lines", "abcd\n" * LIMIT), ("empty lines", "abcd\n\n\n" * LIMIT), ("one line", "a" * (LIMIT + 9))):
            with self.subTest(name):
                saved = saved_texts({"paymentTerms": typed})
                text = saved["paymentTerms"]
                self.assertLessEqual(len(text), LIMIT)
                # As many words as before the lines were kept, so a quote saved then reads the same.
                self.assertEqual(text.split(), s.clean_text(typed)[:LIMIT].split())
                self.assertEqual(text.count("\n"), 0 if name == "one line" else len(text.split()) - 1)
        whole = ("a" * 99 + "\n") * (LIMIT // 100)
        self.assertEqual(saved_texts({"paymentTerms": whole})["paymentTerms"], whole.strip())

    def test_the_words_and_the_tags_are_what_they_were(self):
        """A break takes the place of a space and nothing else: no tag, script or formula comes of it."""
        for typed in ("<\nb>not bold</b>", "<scr\nipt>alert(1)</scr\nipt>", "=1+\n1", "First\n=HYPERLINK(1)", "&l\nt;b&gt;", "<div\nclass='x'>a</div>"):
            with self.subTest(typed):
                text = saved_texts({"paymentTerms": typed})["paymentTerms"]
                self.assertEqual(text.replace("\n", " "), s.clean_text(typed))

                def tags(value):
                    seen, parser = [], generate_quote.HTMLParser()
                    parser.handle_starttag = lambda tag, attributes: seen.append((tag, attributes))
                    parser.feed(value)
                    return seen
                self.assertEqual(tags(text), tags(s.clean_text(typed)))

    def test_every_other_text_is_saved_as_before(self):
        draft = {"quoteDetails": {"client": {"address": "10 Street\nSingapore"}, "rich_text": {"another": "a\nb", "paymentTerms": ["a\nb"]}},
                 "paymentTerms": "a\nb"}
        saved = s.quote_session_draft_state({"draft_state": draft})
        self.assertEqual(saved, {"quoteDetails": {"client": {"address": "10 Street Singapore"}, "rich_text": {"another": "a b", "paymentTerms": ["a b"]}},
                                 "paymentTerms": "a b"})


class QuoteFlow:
    """A quote in database storage, saved and read as its page does."""

    @contextlib.contextmanager
    def quote(self):
        flow = admission.GenerationAdmissionTest()
        with flow.case("database"):
            yield flow

    @contextlib.contextmanager
    def earlier_quote(self):
        with self.quote() as flow:
            with contextlib.closing(sqlite3.connect(flow.root / "db.sqlite3")) as database, database:
                for table, rows in EARLIER["tables"].items():
                    for row in rows:
                        values = [base64.b64decode(value["base64"]) if isinstance(value, dict) else value for value in row.values()]
                        database.execute(f"insert into {table} ({', '.join(row)}) values ({', '.join('?' * len(row))})", values)
            flow.auth = existing.WebappServerTest().platform_auth_session(EARLIER["workspace_id"])
            flow.storage, flow.session_id = s.app_storage_for_auth_session(flow.auth), EARLIER["session_id"]
            yield flow

    def opened_page(self, flow, logo):
        """The draft as a page holds it once the quote is open: the server never keeps the logo in it, the page puts it back."""
        draft = flow.detail()["draft_state"]
        draft["quoteDetails"]["company"]["logo_data_url"] = logo
        return draft

    def save(self, flow, draft, *, page="cd" * 16, **patch):
        saved = flow.metadata()
        session = {"session_id": flow.session_id, "commercials": dict(kept.TOTALS), "status": {"quote_generated": True},
                   "quote_company_profile": saved["quote_company_profile"], "pricing_reference": saved["pricing_reference"],
                   "draft_state": copy.deepcopy(draft), **patch}
        # With the profile and pricing reference the page has: without them no Excel counts as current, whatever else is saved.
        return s.save_quote_session_from_browser({
            **s.quote_session_authority_payload(saved), "quote_session": session, "expected_draft_version": flow.draft_version(),
            "_page_saves": f"{page}:3-3"}, flow.storage)

    def stands(self, flow):
        """Whether the quote still has its total and its Excel, as the page is told and as the link gives it."""
        saved = flow.detail()
        excel = saved["exports"]["xlsx"]
        return (saved["commercials"]["grand_total"], saved["status"]["quote_generated"], excel["verified"], excel["stale"], bool(flow.published_xlsx()))


KEPT = (109.0, True, True, False, True)


class EarlierQuoteTest(QuoteFlow, unittest.TestCase):
    """A quote that release b0bbdb2 finished and stored with its lines joined."""

    def test_it_was_stored_with_its_lines_joined(self):
        stored = json.loads(EARLIER["tables"]["sqag_quote_sessions"][0]["metadata_json"])["draft_state"]["quoteDetails"]
        self.assertEqual(stored["rich_text"], {key: s.clean_text(text) for key, text in EARLIER["draft"]["quoteDetails"]["rich_text"].items()})
        self.assertEqual(stored["quote_text"]["payment_terms"], TERMS)

    def test_it_keeps_its_total_and_its_excel(self):
        with self.earlier_quote() as flow:
            self.assertEqual(self.stands(flow), KEPT)

    def test_saves_that_change_nothing_leave_it_as_it_is(self):
        """Opened again after the update, or on a page left open over it, which still holds the lines."""
        for opened in ("after the update", "before the update"):
            with self.earlier_quote() as flow:
                before = flow.metadata()
                draft = flow.detail()["draft_state"] if opened == "after the update" else EARLIER["draft"]
                page = EARLIER["page"] if opened == "before the update" else "cd" * 16
                review = {**draft, "quoteCommercialReview": kept.review()}
                gone_profile = {"quote_company_profile": {"id": "", "display_name": "Another company"}}
                for how, sent, patch in (("the same", draft, {}), ("a pricing review", review, {}), ("a company profile that is gone", draft, gone_profile)):
                    with self.subTest(opened=opened, how=how):
                        self.save(flow, sent, page=page, **patch)
                        self.assertEqual(self.stands(flow), KEPT)
                        self.assertEqual(flow.metadata(), before)

    def test_a_change_beside_the_quote_leaves_its_excel(self):
        """What staff type for the AI is saved, and the lines that come back or that an open page still holds with it."""
        for opened in ("after the update", "before the update"):
            with self.subTest(opened), self.earlier_quote() as flow:
                late = opened == "before the update"
                draft = copy.deepcopy(EARLIER["draft"]) if late else self.opened_page(flow, EARLIER["draft"]["quoteDetails"]["company"]["logo_data_url"])
                draft["knownDetails"] = "The stand is on a corner."
                self.save(flow, draft, page=EARLIER["page"] if late else "cd" * 16)
                self.assertEqual(flow.metadata()["draft_state"]["knownDetails"], "The stand is on a corner.")
                self.assertEqual(self.stands(flow), KEPT)

    def test_what_staff_change_is_saved(self):
        def lines_put_back(details):
            details["rich_text"]["clientAddress"] = "10 Synthetic Street\nUnit 02-03\nSingapore 000010"

        def reworded(details):
            details["rich_text"]["acceptanceText"] = "We accept."

        for change in (lines_put_back, reworded):
            with self.subTest(change.__name__), self.earlier_quote() as flow:
                draft = self.opened_page(flow, EARLIER["draft"]["quoteDetails"]["company"]["logo_data_url"])
                change(draft["quoteDetails"])
                self.save(flow, draft)
                self.assertEqual(flow.metadata()["draft_state"]["quoteDetails"]["rich_text"], draft["quoteDetails"]["rich_text"])

    def test_each_break_change_of_one_page_is_saved(self):
        """One after another from one page: also on a page left open over the update, once it has saved something."""
        one, two, three = "10 Synthetic Street Unit 02-03 Singapore 000010", "10 Synthetic Street\nUnit 02-03 Singapore 000010", "10 Synthetic Street\nUnit 02-03\nSingapore 000010"
        for name, late, beside, addresses in (
            ("a second break", False, False, (two, three)),
            ("a break taken out again", False, False, (three, two)),
            ("the only break taken out and put back", False, False, (two, one, two)),
            ("after a change beside the quote", False, True, (two, three, one)),
            ("on a page left open over the update", True, True, (two, one, three)),
        ):
            with self.subTest(name), self.earlier_quote() as flow:
                page = EARLIER["page"] if late else "cd" * 16
                draft = copy.deepcopy(EARLIER["draft"]) if late else self.opened_page(flow, EARLIER["draft"]["quoteDetails"]["company"]["logo_data_url"])
                if beside:
                    draft["knownDetails"] = "The stand is on a corner."
                    self.save(flow, draft, page=page)
                for address in addresses:
                    draft["quoteDetails"]["rich_text"]["clientAddress"] = address
                    self.save(flow, draft, page=page)
                    self.assertEqual(flow.metadata()["draft_state"]["quoteDetails"]["rich_text"]["clientAddress"], address)
                    self.assertEqual(self.stands(flow), KEPT)

    def test_an_earlier_release_that_saves_it_joins_the_lines_again(self):
        """Back to b0bbdb2, which writes the save record without what it does not know, and forward: the open page's quote stays."""
        with self.earlier_quote() as flow:
            stored = flow.metadata()
            draft = copy.deepcopy(EARLIER["draft"])
            draft["knownDetails"] = "The stand is on a corner."
            self.save(flow, draft, page=EARLIER["page"])
            joined = flow.metadata()
            joined["draft_state"]["quoteDetails"]["rich_text"] = stored["draft_state"]["quoteDetails"]["rich_text"]
            joined["page_saves"] = {key: joined["page_saves"][key] for key in stored["page_saves"]}
            with contextlib.closing(sqlite3.connect(flow.root / "db.sqlite3")) as database, database:
                database.execute("update sqag_quote_sessions set metadata_json = ? where session_id = ?", (json.dumps(joined), flow.session_id))
            self.save(flow, draft, page=EARLIER["page"])
            self.assertEqual(flow.metadata(), joined)
            self.assertEqual(self.stands(flow), KEPT)

    def test_its_separate_terms_and_notes_come_back_when_it_is_opened(self):
        with self.earlier_quote() as flow:
            stored = flow.metadata()["draft_state"]["quoteDetails"]["rich_text"]
            opened = flow.detail()["draft_state"]["quoteDetails"]["rich_text"]
            typed = EARLIER["draft"]["quoteDetails"]["rich_text"]
            self.assertEqual({key: opened[key] for key in ("paymentTerms", "standardNotes")}, {key: typed[key] for key in ("paymentTerms", "standardNotes")})
            # Nothing says where the lines of the others were: they stay as they are.
            self.assertEqual({**opened, "paymentTerms": "", "standardNotes": ""}, {**stored, "paymentTerms": "", "standardNotes": ""})
            self.assertEqual(flow.metadata()["draft_state"]["quoteDetails"]["rich_text"], stored, "opening it wrote to it")

    def test_only_a_text_that_is_the_listed_terms_put_together_is_parted(self):
        cases = (
            ("plain", "First term Second term", ["First term", "Second term"], "First term\nSecond term"),
            ("in one block", "<div>First term Second &amp; last</div>", ["First term", "Second & last"], "<div>First term\nSecond &amp; last</div>"),
            ("across bold", "First <b>term Second</b> term", ["First term", "Second term"], "First <b>term\nSecond</b> term"),
            ("a space beside a tag", "<b>First</b> <i>Second</i>", ["First", "Second"], "<b>First</b>\n<i>Second</i>"),
            ("some lines of its own", "<div>One</div><div>Two Three</div>", ["One", "Two", "Three"], "<div>One</div><div>Two\nThree</div>"),
            ("a break tag", "One<br>Two Three", ["One", "Two", "Three"], "One<br>Two\nThree"),
            ("the list joined too", "First term Second term", ["First term Second term"], None),
            ("other words", "First term Second term", ["First term", "Another term"], None),
            ("a word less", "First term", ["First term", "Second term"], None),
            ("no space between them", "First<b>Second</b>", ["First", "Second"], None),
            ("no list", "First term Second term", [], None),
            ("a list of something else", "First term Second term", ["First term", 2], None),
            ("a text for a list", "First term Second term", "First term Second term", None),
            ("lines of its own already", "<div>First term</div><div>Second term</div>", ["First term", "Second term"], None),
        )
        with self.quote() as flow:
            draft = flow.payload["quote_session"]["draft_state"]
            for name, text, terms, opened in cases:
                with self.subTest(name):
                    draft["quoteDetails"].update(rich_text={"paymentTerms": text}, quote_text={"payment_terms": terms})
                    stored = {**flow.metadata(), "draft_state": s.quote_session_draft_state({"draft_state": draft})}
                    shown = s.QuotePublicationReadView(flow.storage, metadata=stored).project_saved(include_draft_state=True)
                    self.assertEqual(shown["draft_state"]["quoteDetails"]["rich_text"]["paymentTerms"], text if opened is None else opened)


class ExcelTest(QuoteFlow, unittest.TestCase):
    def excel(self, flow, name, draft):
        """The Excel made of this draft over the app's own route, by its own generator: every cell and text box, by place."""
        flow.payload["quote_session"]["draft_state"] = copy.deepcopy(draft)
        # The page sends what it shows a second time beside the draft, and the generator reads that.
        flow.payload.update({part: copy.deepcopy(draft["quoteDetails"][part])
                             for part in ("client", "project", "company", "tax", "quote_text", "signature", "rich_text") if part in draft["quoteDetails"]})
        self.save(flow, draft)
        run = admission.AdmissionRun(flow, name)
        with mock.patch.object(s.subprocess, "run", side_effect=sup.real_generator):
            result = run.start().finish()
        self.assertEqual(result["status"], "completed", result)
        content = flow.published_xlsx()
        with generate_quote.zipfile.ZipFile(generate_quote.io.BytesIO(content)) as book:
            box = generate_quote.ET.fromstring(book.read("xl/drawings/drawing1.xml"))
        namespace = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
        lines = ["".join(text.text or "" for text in line.iter(namespace + "t")) for line in box.iter(namespace + "p")]
        return {place: text for place, (text, _kind) in workbook_cells(content).items() if text}, lines

    def draft_with(self, flow, texts):
        draft, row = flow.payload["quote_session"]["draft_state"], flow.payload["line_items"][0]
        row.update(source_basis_line_id="operator-row", pricing_keyword="", price_mode="Priced", unit_price_override=25)
        row["pricing_authority"] = s.build_pricing_authority(
            "manual", row, price=25, reference_authority=s.exact_pricing_reference_authority(flow.payload, auth_session=flow.auth))
        draft["outputRows"] = [copy.deepcopy(row)]
        details = draft["quoteDetails"]
        details["rich_text"] = texts
        details["quote_text"].update(terms_heading="Terms", notes_heading="Notes", payment_terms=TERMS, standard_notes=TERMS)
        details["commercial_snapshot"]["presence"] = {
            key: "captured" if s.quote_commercial_value_is_present(value) else "intentional_empty"
            for key, value in s.quote_commercial_snapshot_raw_values(details).items()}
        return draft

    def test_the_excel_of_a_saved_quote_is_the_first_one_again(self):
        """Every formatted text with a plain break in it, one at a time and in the first Excel, then in one of the saved quote."""
        texts = {key: f"First {key}\nsecond {key}" for key in KEYS if key != "quoteDate"}
        texts.update(paymentTerms="\n".join(TERMS), standardNotes="\r\n".join(TERMS),
                     projectNumber="<b>First projectNumber\nsecond projectNumber</b>")  # without a format the plain field is printed
        with self.quote() as flow:
            first = self.excel(flow, "first", self.draft_with(flow, texts))
            again = self.excel(flow, "again", self.opened_page(flow, flow.payload["quote_session"]["draft_state"]["quoteDetails"]["company"]["logo_data_url"]))
        self.assertEqual(again, first)
        cells, box = first
        printed = "\n".join([*cells.values(), *box])
        for key in set(texts) - {"paymentTerms", "standardNotes", "quoteCompanyName"}:
            with self.subTest(key):
                self.assertIn(f"First {key}", printed)
                self.assertIn(f"second {key}", printed, "a line of the text is not in the Excel")
        for number, term in enumerate(TERMS, 1):
            places = [place for place, text in cells.items() if text == term]
            self.assertEqual([cells["A" + place[1:]] for place in places], [f"{number}.00"] * 2, "a term or note has no number of its own")

    def test_an_excel_goes_out_of_date_when_only_a_break_changes(self):
        with self.quote() as flow:
            draft = self.draft_with(flow, {"clientAddress": "10 Synthetic Street Singapore 000010"})
            self.excel(flow, "joined", draft)
            self.assertTrue(flow.detail()["exports"]["xlsx"]["verified"])
            draft = self.opened_page(flow, draft["quoteDetails"]["company"]["logo_data_url"])
            draft["quoteDetails"]["rich_text"]["clientAddress"] = "10 Synthetic Street\nSingapore 000010"
            self.save(flow, draft)
            self.assertFalse(flow.detail()["exports"]["xlsx"]["verified"], "the Excel has the address on one line")


if __name__ == "__main__":
    unittest.main()
