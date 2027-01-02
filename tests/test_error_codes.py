"""Every failure a person sees carries a code from one list (#250): the page's copy and the docs equal the Python list,
every failing server answer has a listed code, a new failure text without one fails here, and no message carries a
planted secret, path, provider value, exception name or customer name. Synthetic data, no paid AI."""
import ast
import base64
import io
import json
import re
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from webapp import error_codes, server
from webapp.error_codes import API_ERROR_STATUS, ERROR_CODES, JOB_CODES, REASON_CODES, STATUS_CODES, coded_answer
from tests import test_webapp as fixtures
from tests.page_failure_texts import failure_texts_without_code

PAGE = fixtures.ROOT / "webapp" / "static" / "app.js"
DOC = fixtures.ROOT / "docs" / "error-codes.md"
CONTRACT = fixtures.ROOT / "docs" / "quotation-api-v1.md"
GENERIC = "Failed. Please try again. Contact support if this keeps happening."
CONNECTION_LOST = "The connection was interrupted. Check your internet connection, then try again."
# A saved file that cannot be given, in the page's popup and in a View PDF tab alike.
SAVED_FILE_GONE = "This file is no longer available: a newer file replaced it, the quote was changed, or the quote was deleted. Open the quote again to get a current file."
SAVED_FILE_FAILED = "The file could not be downloaded. Please try again. Contact support if this keeps happening."

# Planted in every place a careless message could pick them up from. All reserved fakes.
PLANTED = {
    "secret": "FAKE-KEY-0123456789-not-a-real-key",
    "path": "/srv/private/example/quote.json",
    "provider": "synthetic-provider rejected model-example-9",
    "exception": "SyntheticStorageFault",
    "customer": "Example Customer Pte Ltd",
}
PLANTED_TEXT = " | ".join(PLANTED.values())

HARNESS = r"""
const fs = require("fs");
const source = fs.readFileSync("webapp/static/app.js", "utf8");
const take = (name) => {
  const start = source.search(new RegExp(`\\n(async )?function ${name}\\(`));
  if (start < 0) throw new Error("missing function " + name);
  return source.slice(start, source.indexOf("\n}\n", start) + 3);
};
const constant = (name) => {
  const start = source.indexOf(`\nconst ${name} = `);
  if (start < 0) throw new Error("missing constant " + name);
  return source.slice(start, source.indexOf(";\n", start) + 2);
};
// The words of the failures staff can fix, which genericFailureMessage picks from.
const FAILURE_TEXTS = ["FAILURE_REASON_MESSAGES", "FAILURE_CODE_MESSAGES", "JOB_GONE_MESSAGE"];
const load = (constants, names, stubs, result) => new Function(...Object.keys(stubs),
  [...[...new Set([...constants, ...(names.includes("genericFailureMessage") ? FAILURE_TEXTS : [])])].map(constant), ...names.map(take), `return ${result};`].join("\n"))(...Object.values(stubs));
const input = JSON.parse(fs.readFileSync(0, "utf8"));
const HELPERS = ["errorReferenceFrom", "errorCodeFrom", "withErrorCode", "withErrorCodes", "failureMessage",
  "genericFailureMessage", "genericFailureMessages"];
"""


def run_page(test, script, data):
    result = subprocess.run([fixtures.require_node(test), "-e", HARNESS + script], input=json.dumps(data), text=True,
                            capture_output=True, cwd=fixtures.ROOT, timeout=60, encoding="utf-8")
    test.assertEqual(result.returncode, 0, result.stderr[-3000:])
    return json.loads(result.stdout)


def section(text, heading):
    return text.split(f"\n## {heading}\n", 1)[1].split("\n## ", 1)[0]


def table(text):
    rows = [[cell.strip() for cell in line.strip("|").split(" | ")] for line in text.splitlines() if line.startswith("| ")]
    return rows[2:]


class OneListTest(unittest.TestCase):
    def test_the_page_has_the_same_codes(self):
        block = re.search(r"const ERROR_CODES = new Set\(\[(.*?)\]\);", PAGE.read_text(encoding="utf-8"), re.S).group(1)
        self.assertEqual(re.findall(r'"([A-Z_]+)"', block), list(ERROR_CODES))

    def test_the_docs_show_the_same_codes(self):
        rows = [(name, status, used, meaning) for name, status, used, meaning in table(section(DOC.read_text(encoding="utf-8"), "The codes"))]
        self.assertEqual(rows, [(code.name, str(code.status or "none"), "API and staff page" if code.in_api else "Staff page",
                                 code.meaning) for code in ERROR_CODES.values()])

    def test_the_api_contract_publishes_exactly_the_api_codes(self):
        stable = section(CONTRACT.read_text(encoding="utf-8"), "Stable errors")
        published = {name: int(status) for status, names in table(stable) for name in names.split(", ")}
        self.assertEqual(published, dict(API_ERROR_STATUS))

    def test_every_cause_leads_to_a_listed_code(self):
        for causes in (REASON_CODES, JOB_CODES, STATUS_CODES):
            self.assertLessEqual(set(causes.values()), set(ERROR_CODES))

    def test_the_inventory_names_only_listed_codes(self):
        rows = table(section(DOC.read_text(encoding="utf-8"), "Inventory of visible failures"))
        self.assertGreater(len(rows), 25)
        for where, failure, before, now in rows:
            with self.subTest(where=where, failure=failure):
                self.assertLessEqual(set(re.findall(r"\b[A-Z]+_[A-Z_]+\b", now)), set(ERROR_CODES))
                self.assertRegex(before, r"^(Message only|Unmapped)")


class NewFailureNeedsACodeTest(unittest.TestCase):
    def test_every_failure_text_on_the_page_has_a_code_or_a_stated_reason(self):
        rows = table(section(DOC.read_text(encoding="utf-8"), "Texts without a code"))
        listed = {text.strip("`"): int(times) for text, times, _why in rows}
        found = failure_texts_without_code(PAGE.read_text(encoding="utf-8"))
        more = {text: times for text, times in found.items() if times > listed.get(text, 0)}
        self.assertEqual(more, {}, "Give these failures a code, or list them in docs/error-codes.md with the reason and how often they are used")
        fewer = {text: times for text, times in listed.items() if times > found[text]}
        self.assertEqual(fewer, {}, "Correct these in docs/error-codes.md: the page has them less often")

    def test_a_new_failure_without_a_code_is_caught_in_every_shape(self):
        source = PAGE.read_text(encoding="utf-8")
        before = failure_texts_without_code(source)
        shapes = {
            "a template without a capital": 'elements.x.innerHTML = `<p>${name} could not be copied.</p>`;',
            "a status call": 'renderPresetStatus("Profile copy failed.");',
            "a constant shown elsewhere": 'const SYNTHETIC = "The synthetic copy did not finish.";',
            "strings joined over two lines": 'elements.x.textContent =\n  "The synthetic copy could not "\n  + "be kept.";',
            "a template over two lines": 'elements.x.innerHTML = `\n <p>The synthetic copy could not\n be kept.</p>\n`;',
            "a text inside a template value": 'elements.x.innerHTML = `<p>${bad ? "The synthetic copy could not be kept." : ""}</p>`;',
            "unable to": 'elements.x.textContent = "Unable to copy the synthetic quote.";',
            "rejected": 'elements.x.textContent = "The synthetic quote was rejected.";',
            "invalid": 'elements.x.textContent = "The synthetic file is invalid.";',
            "cannot": 'elements.x.textContent = "You cannot copy this synthetic quote now.";',
            "error": 'elements.x.textContent = "Error while copying the synthetic quote.";',
            "problem": 'elements.x.textContent = "There was a problem with the synthetic quote.";',
            "not found": 'elements.x.textContent = "The synthetic quote was not found.";',
            "not fit": 'elements.x.textContent = `${words} ${one ? "does" : "do"} not fit "${name}"`;',
            "not put back": 'elements.x.textContent = "The synthetic price was not put back.";',
            "beside a coded text": 'withErrorCode("A"); elements.x.textContent = "The synthetic copy could not be kept.";',
            "an error's own words": "elements.x.textContent = error.message;",
            "the server's own words": 'elements.x.textContent = data.errors.join(" ");',
            "one more of a listed text": 'elements.x.textContent = "Updates could not be loaded.";',
        }
        for name, line in shapes.items():
            with self.subTest(name):
                self.assertEqual((failure_texts_without_code(f"{source}\n{line}\n") - before).total(), 1)

    def test_a_coded_thrown_or_compared_text_is_not_a_finding(self):
        source = PAGE.read_text(encoding="utf-8")
        before = failure_texts_without_code(source)
        for line in (
            'elements.x.textContent = withErrorCode("The synthetic upload could not be saved.", "INTERNAL_ERROR");',
            'withErrorCode(\n  `${name} could not be saved.`,\n  "INTERNAL_ERROR",\n);',
            'const answer = { errors: ["The synthetic copy failed."], error_code: "EXPORT_FAILED" };',
            'throw new Error("The synthetic copy failed.");',
            'if (data.error === "Not found") leave();',
            '// The synthetic copy failed.\n/* It could not be kept. */ const pattern = /could not "be/;',
        ):
            with self.subTest(line):
                self.assertEqual(failure_texts_without_code(f"{source}\n{line}\n"), before)

    def test_every_failing_page_the_server_writes_names_its_code(self):
        tree = ast.parse((fixtures.ROOT / "webapp" / "server.py").read_text(encoding="utf-8"))
        pages = [ast.unparse(node) for node in ast.walk(tree) if isinstance(node, ast.Call)
                 and getattr(node.func, "attr", "") == "send_auth_page" and any(word.arg == "status" for word in node.keywords)]
        self.assertGreaterEqual(len(pages), 3)
        for page in pages:
            # A first visit without a session is an invitation to sign in, not a failure.
            if "'Sign in required'" not in page:
                self.assertIn(" Code: ", page)


class ServerAnswersTest(unittest.TestCase):
    def test_one_failure_of_each_family_carries_its_code(self):
        families = [
            ("analysis", {"type": "draft", "status": "failed", "result": {"status": "failed", "errors": ["x"]}, "errors": ["x"]}, 200, "ANALYSIS_FAILED"),
            ("analysis answer not usable", {"type": "draft", "status": "blocked", "errors": ["x"], "result": server.protected_ai_draft_blocked_result("ERR-0BAD5170")}, 200, "ANALYSIS_FAILED"),
            ("no booth", {"type": "draft", "status": "failed", "errors": ["x"], "result": {"status": "failed", "errors": ["x"], "reason_code": "no_quote_basis"}}, 200, "DESIGN_REQUIRED"),
            ("revise", {"type": "basis_chat", "status": "failed", "result": {"status": "failed", "errors": ["x"]}, "errors": ["x"]}, 200, "ANALYSIS_FAILED"),
            ("excel", {"type": "generate", "status": "failed", "result": {"status": "failed", "errors": ["x"]}, "errors": ["x"]}, 200, "EXPORT_FAILED"),
            ("profile", {"status": "blocked", "errors": ["x"], "reason_code": "profile_unavailable"}, 403, "PROFILE_UNAVAILABLE"),
            ("pricing", {"status": "blocked", "errors": ["x"], "quoteCommercialReview": {"reason": "x"}}, 400, "PRICING_REFERENCE_UNAVAILABLE"),
            ("stale save", {"status": "conflict", "errors": ["x"], "reason_code": "quote_draft_stale"}, 409, "BASIS_STALE"),
            ("reading limit", {"status": "failed", "errors": ["x"], "limit_message": "x"}, 400, "UPLOAD_LIMIT_EXCEEDED"),
            ("sign-in", {"status": "auth_required", "errors": ["x"]}, 401, "AUTH_REQUIRED"),
            ("rate", {"status": "blocked", "errors": ["x"]}, 429, "RATE_LIMITED"),
            ("not found", {"error": "Not found"}, 404, "NOT_FOUND"),
            ("unexpected", {"status": "failed", "errors": ["x"]}, 500, "INTERNAL_ERROR"),
            ("new reason", {"status": "blocked", "errors": ["x"], "reason_code": "a_reason_nobody_listed"}, 400, "INVALID_REQUEST"),
        ]
        for name, payload, status, code in families:
            with self.subTest(name):
                answer = coded_answer(payload, status)
                self.assertEqual(answer["error_code"], code)
                if "result" in answer:
                    self.assertEqual(answer["result"]["error_code"], code)

    def test_an_unlisted_code_is_replaced_and_nothing_else_changes(self):
        payload = {"status": "failed", "errors": ["x"], "error_code": PLANTED["secret"]}
        self.assertEqual(coded_answer(payload, 500), {**payload, "error_code": "INTERNAL_ERROR"})
        for untouched in ({"error": {"code": "NOT_FOUND", "message": "x"}}, {"status": "completed", "errors": []}, {"status": "ok"}, [1]):
            self.assertEqual(coded_answer(untouched, 200), untouched)


class RefusedExcelTest(unittest.TestCase):
    def test_an_excel_refused_for_undecided_lines_says_its_code(self):
        job = server.generation_draft_conflict("job-synthetic", server.BasisLinesUndecided([], {}))
        said = run_page(self, r"""
const shown = load(["ERROR_CODES", "UNRESOLVED_BASIS_LINES_MESSAGE"], ["withErrorCode", "generationFailureMessages"],
  { state: {} }, "generationFailureMessages")(input, "v1");
console.log(JSON.stringify(shown));
""", job)
        self.assertEqual(said, [f"{server.BASIS_LINES_UNDECIDED_MESSAGE} Code: NEEDS_INPUT."])


class ReferenceIsInTheLogTest(unittest.TestCase):
    """A reference staff are shown finds its log entry."""

    def test_every_event_logged_with_a_reference_is_kept(self):
        names = {}
        for path in (fixtures.ROOT / "webapp").glob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            values = {}
            for node in ast.walk(tree):
                if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
                    for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                        values.setdefault(ast.unparse(target), []).append(ast.unparse(node.value))
            for node in ast.walk(tree):
                if not (isinstance(node, ast.Call) and getattr(node.func, "id", "") == "write_local_log" and len(node.args) > 1):
                    continue
                # The details, or what the variable that holds them was given; the details helpers put the reference in.
                details = ast.unparse(node.args[1])
                if re.search(r"error_reference|error_log_details\(", " ".join([details, *values.get(details, [])])):
                    event = node.args[0]
                    for name in (event.body, event.orelse) if isinstance(event, ast.IfExp) else (event,):
                        if isinstance(name, ast.Constant):
                            names[name.value] = f"{path.name}:{node.lineno}"
        self.assertGreater(len(names), 25)
        dropped = {name: where for name, where in names.items() if not server.is_loggable_event(name)}
        self.assertEqual(dropped, {}, "Add these to ALLOWED_LOG_EVENTS: their reference would find nothing")

    def test_a_failed_excel_or_pdf_job_is_in_the_log_under_the_reference_shown(self):
        for worker in (server.finish_generate_job, server.finish_generate_pdf_job):
            with self.subTest(worker.__name__), tempfile.TemporaryDirectory() as root:
                shown = {}
                with mock.patch.object(server, "configured_log_root", return_value=Path(root)), \
                     mock.patch.object(server, "run_quote_job", side_effect=RuntimeError(PLANTED_TEXT)), \
                     mock.patch.object(server, "set_job_state", side_effect=lambda _job_id, **state: shown.update(state)):
                    worker("job-synthetic", {}, None)
                logged = "".join(path.read_text(encoding="utf-8") for path in Path(root).rglob("*.jsonl"))
                self.assertRegex(shown["error_reference"], r"^ERR-[0-9A-F]{8}$")
                self.assertIn(shown["error_reference"], logged)
                self.assertIn(shown["error_reference"], " ".join(shown["errors"]))


def synthetic_workbook(*, note_in="", texts=0):
    """A small pricing workbook that opens fine: one priced row, maybe a note far right, maybe many different texts."""
    main = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    office = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    cell = lambda ref, text: f'<c r="{ref}" t="inlineStr"><is><t>{text}</t></is></c>'
    heads, row = ("id", "section", "description", "unit"), ("synthetic-carpet", "Floor", "Synthetic carpet", "sqm")
    rows = "".join(f'<row r="{number}">{"".join(cell(f"{letter}{number}", text) for letter, text in zip("ABCD", values))}'
                   f'{cell(f"{note_in}{number}", "synthetic note") if note_in and number == 2 else ""}</row>'
                   for number, values in enumerate((heads, row), start=1))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("xl/workbook.xml", f'<workbook xmlns="{main}" xmlns:r="{office}"><sheets><sheet name="Prices" sheetId="1" r:id="rId1"/></sheets></workbook>')
        archive.writestr("xl/_rels/workbook.xml.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                         f'<Relationship Id="rId1" Type="{office}/worksheet" Target="worksheets/sheet1.xml"/></Relationships>')
        archive.writestr("xl/worksheets/sheet1.xml", f'<worksheet xmlns="{main}"><sheetData>{rows}</sheetData></worksheet>')
        if texts:
            archive.writestr("xl/sharedStrings.xml", f'<sst xmlns="{main}">' + "".join(f"<si><t>synthetic {number}</t></si>" for number in range(texts)) + "</sst>")
    return out.getvalue()


class GoodPricingFileTest(unittest.TestCase):
    """A file that opens on the person's computer is never called unreadable: the limit it meets is named (#250)."""

    def test_each_limit_is_named_with_what_to_do(self):
        cases = {
            "a note past the last column read": ("prices.xlsx", synthetic_workbook(note_in="CA"), "UPLOAD_LIMIT_EXCEEDED",
                "This workbook uses more than 64 columns. Delete every column after BL, then upload it again."),
            "too many different texts": ("prices.xlsx", synthetic_workbook(texts=2100), "UPLOAD_LIMIT_EXCEEDED",
                "This workbook has more than 2,000 different texts. Remove sheets or rows that are not prices, then upload it again."),
            "a CSV in another encoding": ("prices.csv", "section,description\nFloor,Synthetic caf\xe9 counter\n".encode("cp1252"), "FILE_UNREADABLE",
                "This CSV is not saved as UTF-8. Save it as CSV UTF-8 or .xlsx, then upload it again."),
        }
        for name, (filename, body, code, message) in cases.items():
            payload = {"filename": filename, "data_url": "data:application/octet-stream;base64," + base64.b64encode(body).decode()}
            for read in (server.pricing_reference_import_preview, server.validate_pricing_reference_upload):
                with self.subTest(name, read=read.__name__), mock.patch.object(server, "write_local_log"), \
                     mock.patch.object(server, "ai_pricing_reference_import_preview", side_effect=AssertionError("no AI call for a refused file")):
                    answer = read(payload)
                self.assertEqual((answer["errors"], answer["error_code"], answer["canSave"]), ([message], code, False))

    def test_a_workbook_at_the_limits_is_read(self):
        answer = server.xlsx_rows_with_numbers_from_bytes(synthetic_workbook(note_in="BL", texts=2000))
        self.assertEqual(len(answer), 2)


class NoLeakTest(unittest.TestCase):
    def assert_clean(self, text):
        for kind, value in PLANTED.items():
            self.assertNotIn(value, text, kind)

    def test_a_pricing_file_that_cannot_be_read_never_quotes_the_reader(self):
        logged = []
        with mock.patch.object(server, "write_local_log", side_effect=lambda event, details=None, *a, **k: logged.append(details)):
            answer = server.pricing_reference_file_refusal(zipfile.BadZipFile(PLANTED_TEXT), "prices.xlsx")
        self.assertEqual(answer["error_code"], "FILE_UNREADABLE")
        self.assertRegex(answer["errors"][0], r"^This file could not be read\..* Reference: ERR-[0-9A-F]{8}\.$")
        self.assert_clean(json.dumps(answer))
        self.assert_clean(json.dumps(logged, default=str))

    def test_a_broken_workbook_is_refused_in_plain_words(self):
        broken = io.BytesIO()
        with zipfile.ZipFile(broken, "w") as archive:
            archive.writestr(f"xl/{PLANTED['customer']}.xml", PLANTED_TEXT)
        data_url = "data:application/vnd.openxmlformats-officedocument.spreadsheetml.sheet;base64," + base64.b64encode(broken.getvalue()).decode()
        answer = server.validate_pricing_reference_upload({"filename": "prices.xlsx", "data_url": data_url})
        self.assertIn(answer["error_code"], {"FILE_UNREADABLE", "NEEDS_INPUT"})
        self.assertTrue(answer["errors"])
        self.assert_clean(json.dumps(answer))

    def test_the_page_never_shows_an_answer_it_does_not_know(self):
        said = run_page(self, r"""
const page = load(["ERROR_CODES", "GENERIC_FAILURE_MESSAGE"], HELPERS, {}, "{ genericFailureMessage, errorCodeFrom }");
const error = Object.assign(new Error(input), { code: input, reason: input });
console.log(JSON.stringify([page.genericFailureMessage({ error_code: input, error: input, errors: [input], message: input, result: { error_code: input } }),
  page.genericFailureMessage(error, "EXPORT_FAILED"), page.genericFailureMessage(input), page.genericFailureMessage({ error_reference: input })]));
""", PLANTED_TEXT)
        self.assertEqual(said, [f"{GENERIC} Code: {code}." for code in ("INTERNAL_ERROR", "EXPORT_FAILED", "INTERNAL_ERROR", "INTERNAL_ERROR")])

    def test_a_bad_profile_file_is_refused_without_quoting_it(self):
        said = run_page(self, r"""
(async () => {
  const shown = [];
  const run = async (text) => {
    const stubs = {
      elements: { importPresetFile: { files: [{ name: "profile.json" }], value: "x" } }, state: {},
      clearPendingProfilePack() {}, updatePresetButtons() {}, syncControlStates() {}, fileToText: async () => text,
      renderMessages: (messages, tone, options) => messages.length && shown.push([tone, options.source, ...messages]),
      renderPresetStatus: (message) => shown.push(["status", message]),
      normalizeImportedCompanyProfile: (data) => { throw new Error(JSON.stringify(data)); },
    };
    await load(["ERROR_CODES", "PROFILE_FILE_UNREADABLE_MESSAGE"], ["withErrorCode", "showFileRefusal", "handlePresetImportFileChange"],
      stubs, "handlePresetImportFileChange")();
  };
  await run("{ broken " + input);
  await run(JSON.stringify({ name: input }));
  console.log(JSON.stringify(shown));
})().catch((error) => { console.error(error); process.exit(1); });
""", PLANTED_TEXT)
        self.assertEqual([entry[:2] for entry in said if entry[0] == "error"], [["error", "file"]] * 2)
        for entry in said:
            self.assertRegex(entry[-1], r"^This is not a company profile file\..* Code: FILE_UNREADABLE\.$")
        self.assert_clean(json.dumps(said))


class PageMessagesTest(unittest.TestCase):
    def test_one_failure_of_each_family_shows_its_code_once(self):
        reference = {"error_reference": "ERR-0BAD5170"}
        cases = [
            ("genericFailureMessage", [{"fetch_failed": True, **reference}], f"{CONNECTION_LOST} Reference: ERR-0BAD5170. Code: CONNECTION_LOST."),
            ("genericFailureMessage", [{"error_code": "RATE_LIMITED"}], "Too many requests in a short time. Wait a minute, then try again. Code: RATE_LIMITED."),
            ("genericFailureMessage", [{"result": {"error_code": "EXPORT_FAILED"}}], f"{GENERIC} Code: EXPORT_FAILED."),
            ("analysisJobFailureMessage", [{"reason_code": "no_quote_basis", "error_code": "DESIGN_REQUIRED", **reference}], "NO_BOOTH Reference: ERR-0BAD5170. Code: DESIGN_REQUIRED."),
            ("analysisJobFailureMessage", [{"limit_message": "Synthetic limit.", **reference}], "Synthetic limit. Reference: ERR-0BAD5170. Code: UPLOAD_LIMIT_EXCEEDED."),
            ("analysisJobFailureMessage", [{}], f"{GENERIC} Code: ANALYSIS_FAILED."),
            ("withErrorCode", ["Synthetic refusal. Code: NEEDS_INPUT.", "INTERNAL_ERROR"], "Synthetic refusal. Code: NEEDS_INPUT."),
            ("withErrorCode", ["Synthetic refusal", "NOT_A_CODE"], "Synthetic refusal. Code: INTERNAL_ERROR."),
            ("withErrorCodes", [["First.", "", "Second."], "NEEDS_INPUT"], ["First.", "Second. Code: NEEDS_INPUT."]),
        ]
        said = run_page(self, r"""
const names = [...HELPERS, "analysisJobFailureMessage"];
const page = load(["ERROR_CODES", "GENERIC_FAILURE_MESSAGE"], names, { NO_QUOTE_BASIS_MESSAGE: "NO_BOOTH" }, `{ ${names.join(", ")} }`);
console.log(JSON.stringify(input.map(([name, args]) => page[name](...args))));
""", [case[:2] for case in cases])
        for (name, args, expected), actual in zip(cases, said, strict=True):
            with self.subTest(name=name, args=args):
                self.assertEqual(actual, expected)

    def test_a_refused_file_is_said_in_the_popup_with_its_code(self):
        said = run_page(self, r"""
(async () => {
  const out = [];
  const run = async (files, images = []) => {
    const shown = [];
    const stubs = { state: { images }, draftFileContents: { lost: () => [], placesOf: () => new Map() }, sayUploadResult: (text) => text && shown.push(["step", text]),
      renderMessages: (messages, tone) => messages.length && shown.push([tone, ...messages]) };
    await load(["ERROR_CODES", "MAX_REFERENCE_IMAGES", "MAX_REFERENCE_IMAGE_MIB", "MAX_REFERENCE_PDF_MIB", "MAX_DESIGN_FILE_MIB", "DESIGN_FILE_TYPES", "ACCEPTED_REFERENCE_FILE_TYPES",
      "ACCEPTED_REFERENCE_FILES_MESSAGE"], ["withErrorCode", "showFileRefusal", "refuseReferenceFiles", "designFileType", "isAcceptedReferenceFile",
      "referenceFileType", "isPdfReference", "isDesignReference", "imageDuplicateKey", "uniqueImageEntries", "imageCapacity", "takesReferenceFiles", "isSecondDesign", "referenceFileIsTooLarge", "addReferenceFiles", "readImagesFromFiles"],
      stubs, "readImagesFromFiles")(files);
    out.push(shown);
  };
  await run([{ name: "notes.txt", type: "text/plain", size: 10 }]);
  await run([{ name: "booth.png", type: "image/png", size: 10 }], Array.from({ length: 50 }, (_, index) => ({ name: `${index}.png` })));
  await run([{ name: "booth.png", type: "image/png", size: 900 * 1024 * 1024 }]);
  console.log(JSON.stringify(out));
})().catch((error) => { console.error(error); process.exit(1); });
""", None)
        wrong_type, too_many, too_large = said
        self.assertEqual(wrong_type, [["step", "Add JPG, PNG, WebP, PDF or 3D files (.blend, .fbx, .3ds, .obj, .glb, .zip) only."],
                                      ["error", "Add JPG, PNG, WebP, PDF or 3D files (.blend, .fbx, .3ds, .obj, .glb, .zip) only. Code: UNSUPPORTED_MEDIA."]])
        for shown in (too_many, too_large):
            self.assertEqual([entry[0] for entry in shown], ["step", "error"])
            self.assertEqual(shown[1][1], f"{shown[0][1]} Code: UPLOAD_LIMIT_EXCEEDED.")


class CutReplyTest(unittest.TestCase):
    """A reply that stops part way is a lost connection on every call the page makes, as no reply is (#250, PR 587 G2 L6);
    only a whole reply that is not JSON is the app's own failure."""

    def test_a_cut_reply_says_connection_lost_on_every_reader(self):
        said = run_page(self, r"""
(async () => {
  const optional = (name) => (source.search(new RegExp(`\\nfunction ${name}\\(`)) >= 0 ? [name] : []);
  const failingBody = (name) => async () => { const error = new Error("synthetic body"); error.name = name; throw error; };
  const answer = (status, name) => ({ ok: status < 400, status, json: failingBody(name), text: failingBody(name) });
  let reply;
  const page = load(["ERROR_CODES", "GENERIC_FAILURE_MESSAGE", "PRICING_REFERENCE_ORDER_FIELDS", "SERVER_ANSWER_LIMIT_MS"],
    [...HELPERS, ...optional("replyWasCut"), "jsonFromResponse", "parsePricingReferenceJson", "fetchAnswer", "getJson", "postJson",
      "newClientErrorReference", "postJsonFetchFailure"],
    { state: { isPageUnloading: false }, window: {}, fetch: async () => reply, fetchPostJsonResponse: async () => reply,
      logClientEvent: () => {}, fetchFailureLogDetails: (url) => ({ url }), recoverRequiredAuthentication: async () => false,
      refreshSessionToken: async () => false, adoptServerQuoteCommercialReview: async () => {},
      quoteSessionSaveFailureFrom: ({ data }) => data, quoteSessionDraftSynchronizationFailureMessage: () => "" },
    "{ jsonFromResponse, getJson, postJson, genericFailureMessage }");
  const out = [];
  for (const name of ["TypeError", "AbortError", "TimeoutError", "SyntaxError"]) {
    for (const [reader, read] of [
      ["shared reader", () => page.jsonFromResponse(answer(200, name))],
      ["quote save reader", () => page.jsonFromResponse(answer(200, name), { persistSession: false })],
      ["pricing reference reader", () => page.jsonFromResponse(answer(200, name), { pricingReferenceOrders: true })],
      ["GET", async () => { reply = answer(503, name); return (await page.getJson("/api/synthetic")).data; }],
      ["POST", async () => { reply = answer(500, name); return (await page.postJson("/api/synthetic", {})).data; }],
    ]) {
      const data = await read();
      out.push([name, reader, data.errors[0], page.genericFailureMessage(data)]);
    }
  }
  console.log(JSON.stringify(out));
})().catch((error) => { console.error(error); process.exit(1); });
""", None)
        self.assertEqual(len(said), 20)
        for name, reader, own, shown in said:
            code = "INTERNAL_ERROR" if name == "SyntaxError" else "CONNECTION_LOST"
            with self.subTest(error=name, reader=reader):
                self.assertTrue(own.endswith(f" Code: {code}."), own)
                self.assertTrue(shown.endswith(f" Code: {code}."), shown)

    def test_every_reply_reader_uses_the_one_rule(self):
        """A reader of its own would show a cut reply as the app's failure again. Readers of a file's bytes and the
        health light (which shows no message) are the only others."""
        source = PAGE.read_text(encoding="utf-8")
        readers = {}
        for match in re.finditer(r"\.(json|text)\(\)", source):
            name = re.findall(r"\n\s*(?:async )?(?:function )?([A-Za-z_]\w*)\([^)\n]*\) \{\n", source[:match.start()])[-1]
            readers.setdefault(name, []).append(match.group(1))
        self.assertEqual(sorted(readers), ["checkHealth", "fetchNotes", "jsonFromResponse"], readers)
        self.assertIn("replyWasCut(error)", source[source.index("  async fetchNotes(url, valid) {"):][:1200])


class SavedFileRefusalTest(unittest.TestCase):
    """A saved Excel or PDF that cannot be given says so (#250): the page in its popup, and a View PDF tab, which shows the
    answer itself, in plain words instead of JSON."""

    def test_a_tab_reads_a_refused_file_in_plain_words_and_the_page_still_gets_json(self):
        with tempfile.TemporaryDirectory(dir=str(fixtures.test_temp_root())) as root, \
                mock.patch.object(server, "configured_data_root", return_value=Path(root) / "data"), \
                fixtures.LocalRunnerServer() as runner:
            tab = {"Sec-Fetch-Dest": "document", "Accept": "text/html,application/xhtml+xml"}
            gone = f"{SAVED_FILE_GONE} Code: NOT_FOUND.\n"
            for path in ("/api/quote-sessions/quote-synthetic-gone/view/pdf", "/api/quote-sessions/quote-synthetic-gone/view/pdf?publication=x",
                         "/api/quote-sessions/quote-synthetic-gone/download/xlsx"):
                with self.subTest(path=path):
                    self.assertEqual(fixtures.local_http_get_bytes(runner, path, tab), (404, gone.encode("utf-8")))
                    status, body = fixtures.local_http_get_bytes(runner, path, {"Sec-Fetch-Dest": "empty", "Accept": "*/*"})
                    self.assertEqual((status, json.loads(body)), (404, {"error": "Not found", "error_code": "NOT_FOUND"}))
            # An older browser that names no destination is a tab when it asks for a page.
            self.assertEqual(fixtures.local_http_get_bytes(runner, "/api/quote-sessions/quote-synthetic-gone/view/pdf", {"Accept": "text/html"}),
                             (404, gone.encode("utf-8")))
            with mock.patch.object(server.LocalSqagStorage, "quote_session_export_artifact", side_effect=RuntimeError(PLANTED_TEXT)):
                status, body = fixtures.local_http_get_bytes(runner, "/api/quote-sessions/quote-synthetic-gone/view/pdf", tab)
            text = body.decode("utf-8")
            self.assertEqual(status, 500)
            self.assertRegex(text, rf"^{re.escape(SAVED_FILE_FAILED)} Reference: ERR-[0-9A-F]{{8}}\. Code: INTERNAL_ERROR\.\n$")
            self.assert_clean(text)

    def test_the_page_says_what_the_tab_says(self):
        source = PAGE.read_text(encoding="utf-8")
        for name, text in (("SAVED_FILE_GONE_MESSAGE", SAVED_FILE_GONE), ("SAVED_FILE_FAILED_MESSAGE", SAVED_FILE_FAILED)):
            with self.subTest(name):
                self.assertEqual(getattr(server, name, None), text)
                self.assertIn(f"failureMessage({json.dumps(text)}, data)", source)

    def assert_clean(self, text):
        for kind, value in PLANTED.items():
            self.assertNotIn(value, text, kind)


if __name__ == "__main__":
    unittest.main()
