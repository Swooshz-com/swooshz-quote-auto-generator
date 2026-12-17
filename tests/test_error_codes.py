"""Every failure a person sees carries a code from one list (#250): the page's copy and the docs equal the Python list,
every failing server answer has a listed code, a new failure text without one fails here, and no message carries a
planted secret, path, provider value, exception name or customer name. Synthetic data, no paid AI."""
import ast
import base64
import io
import json
import re
import subprocess
import unittest
import zipfile
from unittest import mock

from webapp import error_codes, server
from webapp.error_codes import API_ERROR_STATUS, ERROR_CODES, JOB_CODES, REASON_CODES, STATUS_CODES, coded_answer
from tests import test_webapp as fixtures

PAGE = fixtures.ROOT / "webapp" / "static" / "app.js"
DOC = fixtures.ROOT / "docs" / "error-codes.md"
CONTRACT = fixtures.ROOT / "docs" / "quotation-api-v1.md"
GENERIC = "Failed. Please try again. Contact support if this keeps happening."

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
const load = (constants, names, stubs, result) => new Function(...Object.keys(stubs),
  [...constants.map(constant), ...names.map(take), `return ${result};`].join("\n"))(...Object.values(stubs));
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


# A text reads like a failure when it says something did not work. Values in a template are dropped first.
FAILURE_WORDS = re.compile(
    r"could not|couldn't|cannot be|can't|\bfailed\b|try again|unavailable|not available|interrupted|expired|larger than"
    r"|too many|too long|not saved|not deleted|did not|does not|refused|not accepted|already deleted|no longer"
    r"|incompatible|stopped|unreadable|files only|still signed|maximum|something went wrong|not be verified", re.I)
LITERAL = re.compile(r'"(?:[^"\\\n]|\\.)*"|\'(?:[^\'\\\n]|\\.)*\'|`(?:[^`\\]|\\.)*`')
CODED = re.compile(
    r"withErrorCodes?\(|failureMessage\(|failureWith\(|refuseReferenceFiles\(|showFileRefusal\(|refuseOutputReferencePricing\("
    r"|showBlocked(?:Basis)?Action\(|showAi(?:Blocked|Failure)Banner\(|dashboardRestoreError\(|showQuoteNotSavedModal\("
    r"|error_code: \"[A-Z_]+\"")


def failure_texts_without_code(source):
    """Each failure text in the page whose own line neither codes it nor only throws or logs it."""
    found = set()
    for line in source.splitlines():
        if line.lstrip().startswith("//") or CODED.search(line) or re.search(r"new Error\(", line):
            continue
        for literal in LITERAL.findall(line):
            text = re.sub(r"\$\{(?:[^{}]|\{[^{}]*\})*\}", "...", literal[1:-1]).strip()
            if " " in text and re.search(r"[A-Z]", text) and FAILURE_WORDS.search(text):
                found.add(text)
    return found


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
        listed = {text.strip("`") for text, _why in table(section(DOC.read_text(encoding="utf-8"), "Texts without a code"))}
        found = failure_texts_without_code(PAGE.read_text(encoding="utf-8"))
        self.assertEqual(sorted(found - listed), [], "Give these failures a code, or list them in docs/error-codes.md with the reason")
        self.assertEqual(sorted(listed - found), [], "Remove these from docs/error-codes.md: the page no longer has them")

    def test_a_new_failure_without_a_code_is_caught(self):
        source = PAGE.read_text(encoding="utf-8")
        added = source + '\nelements.newStatus.textContent = "The synthetic upload could not be saved.";\n'
        self.assertEqual(failure_texts_without_code(added) - failure_texts_without_code(source), {"The synthetic upload could not be saved."})
        coded = source + '\nelements.newStatus.textContent = withErrorCode("The synthetic upload could not be saved.", "INTERNAL_ERROR");\n'
        self.assertEqual(failure_texts_without_code(coded), failure_texts_without_code(source))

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
            ("genericFailureMessage", [{"fetch_failed": True, **reference}], f"{GENERIC} Reference: ERR-0BAD5170. Code: CONNECTION_LOST."),
            ("genericFailureMessage", [{"error_code": "RATE_LIMITED"}], f"{GENERIC} Code: RATE_LIMITED."),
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
    const stubs = { state: { images }, setImageUploadStatus: (text) => text && shown.push(["step", text]),
      renderMessages: (messages, tone) => messages.length && shown.push([tone, ...messages]) };
    await load(["ERROR_CODES", "MAX_REFERENCE_IMAGES", "MAX_REFERENCE_IMAGE_MIB", "MAX_REFERENCE_PDF_MIB", "ACCEPTED_REFERENCE_FILE_TYPES",
      "ACCEPTED_REFERENCE_FILES_MESSAGE"], ["withErrorCode", "showFileRefusal", "refuseReferenceFiles", "isAcceptedReferenceFile",
      "referenceFileType", "imageCapacity", "readImagesFromFiles"], stubs, "readImagesFromFiles")(files);
    out.push(shown);
  };
  await run([{ name: "notes.txt", type: "text/plain", size: 10 }]);
  await run([{ name: "booth.png", type: "image/png", size: 10 }], Array.from({ length: 50 }, (_, index) => ({ name: `${index}.png` })));
  await run([{ name: "booth.png", type: "image/png", size: 900 * 1024 * 1024 }]);
  console.log(JSON.stringify(out));
})().catch((error) => { console.error(error); process.exit(1); });
""", None)
        wrong_type, too_many, too_large = said
        self.assertEqual(wrong_type, [["step", "Add JPG, PNG, WebP or PDF files only."],
                                      ["error", "Add JPG, PNG, WebP or PDF files only. Code: UNSUPPORTED_MEDIA."]])
        for shown in (too_many, too_large):
            self.assertEqual([entry[0] for entry in shown], ["step", "error"])
            self.assertEqual(shown[1][1], f"{shown[0][1]} Code: UPLOAD_LIMIT_EXCEEDED.")


if __name__ == "__main__":
    unittest.main()
