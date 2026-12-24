"""Every failure staff can fix says what is wrong and what to do, in the page's own functions (#250). Synthetic data."""
import re
import unittest
from unittest import mock

from tests import test_webapp as fixtures
from tests.test_error_codes import DOC, GENERIC, HARNESS, PAGE, run_page, section, table  # noqa: F401
from webapp import server
from webapp.error_codes import ERROR_CODES, JOB_CODES, REASON_CODES, coded_answer

REFERENCE = {"error_reference": "ERR-0BAD5170"}
LEAD = "Pricing review required: "
CHANGED = LEAD + ("the pricing reference changed after this quote took its prices. On the Customer step, choose another pricing "
                  "reference, choose this one again, then press Next on each step as far as Output.")
CHANGED_ONLY_ONE = LEAD + ("the pricing reference changed after this quote took its prices. On the Customer step, click the "
                           "pricing reference list, press Enter twice, then press Next on each step as far as Output.")
GONE = LEAD + ("this quote's pricing reference is no longer available. On the Customer step, choose another pricing reference, "
               "then press Next. This clears the Quote Basis and Output, so analyse again after it.")
GONE_NO_OTHER = LEAD + ("this quote's pricing reference is no longer available. Ask an admin to add a pricing reference, then open this "
                        "quote in a new tab and choose it on the Customer step. This clears the Quote Basis and Output, so analyse again "
                        "after it.")
OTHER = LEAD + "saved quote commercial state requires review before generation."
REVIEW_CODE = " Code: PRICING_REFERENCE_UNAVAILABLE."

REVIEW_PAGE = r"""
const REVIEW_CONSTANTS = ["ERROR_CODES", "GENERIC_FAILURE_MESSAGE",
  "QUOTE_COMMERCIAL_REVIEW_SCHEMA", "QUOTE_COMMERCIAL_REVIEW_VERSION", "QUOTE_COMMERCIAL_REVIEW_STATUS", "QUOTE_COMMERCIAL_REVIEW_MESSAGE",
  "QUOTE_COMMERCIAL_REVIEW_LEAD", "QUOTE_COMMERCIAL_REVIEW_REASONS", "QUOTE_SAVE_CONFLICT_MESSAGE", "UNRESOLVED_BASIS_LINES_MESSAGE",
  "PRICING_REFERENCE_SOURCES", "PRICING_REFERENCE_ID_RE", "AI_ANALYSIS_BLOCKED_TITLE", "ADD_FILES_FOR_STEP_REASON", "ADD_FILES_FOR_ANALYSIS_REASON",
  "COMMERCIAL_DETAILS_REASON", "VIEW_ONLY_FILE_REASON", "VIEW_ONLY_NO_BASIS_REASON", "VIEW_ONLY_NO_OUTPUT_REASON", "BLOCKED_STEP_CODES"];
const REVIEW_FUNCTIONS = [...HELPERS, "quoteCommercialReviewText", "anotherPricingReferenceListed", "quoteCommercialReviewRequired", "quoteCommercialReviewIdentity",
  "objectHasExactKeys", "normalizeQuoteCommercialReview", "serverQuoteCommercialReviewFromResponse", "blockedStepCode"];
const review = (reason) => ({ schema: "swooshz.quote-commercial-review.v1", version: 1, status: "REVIEW_REQUIRED", reason_code: reason,
  blocked_identity: { id: "synthetic-reference", source: "company" } });
// What an open page lists: the quote's own pricing reference first, also once it is deleted, then the others.
const references = (count) => Array.from({ length: count }, (_, index) => ({ id: index ? `synthetic-${index}` : "synthetic-reference", source: "company" }));
"""


class ClearWordsTest(unittest.TestCase):
    def said(self, cases):
        return run_page(self, r"""
const page = load(["ERROR_CODES", "GENERIC_FAILURE_MESSAGE",
  "NO_QUOTE_BASIS_MESSAGE"], [...HELPERS, "aiAnalysisInvalidReferenceMessage", "aiAnalysisFailureMessage", "analysisJobFailureMessage", "aiFailureText"], {},
  "{ genericFailureMessage, aiAnalysisFailureMessage, analysisJobFailureMessage, aiFailureText }");
console.log(JSON.stringify(input.map(([name, args]) => page[name](...args))));
""", cases)

    def test_a_cause_staff_can_fix_says_what_to_do(self):
        cases = [
            ({"fetch_failed": True, **REFERENCE}, "The connection was interrupted. Check your internet connection, then try again. Reference: ERR-0BAD5170.", "CONNECTION_LOST"),
            ({"error_code": "RATE_LIMITED"}, "Too many requests in a short time. Wait a minute, then try again.", "RATE_LIMITED"),
            ({"error_code": "AUTH_REQUIRED"}, "You are signed out. Sign in, then try again.", "AUTH_REQUIRED"),
            ({"error_code": "CSRF_INVALID"}, "This page is out of date. Refresh it, then try again.", "CSRF_INVALID"),
            ({"error_code": "SCOPE_DENIED"}, "You do not have permission to do this. Ask an admin if you need it.", "SCOPE_DENIED"),
            ({"error_code": "NOT_FOUND"}, "This is no longer there, or you do not have access to it. Refresh the page to see the current list.", "NOT_FOUND"),
            ({"error_code": "UPLOAD_LIMIT_EXCEEDED"}, "This upload is too large. Use a smaller file, or fewer files, then try again.", "UPLOAD_LIMIT_EXCEEDED"),
            # The server's own words on a size limit always win: they name the limit.
            ({"error_code": "UPLOAD_LIMIT_EXCEEDED", "limit_message": "Synthetic limit words."}, "Synthetic limit words.", "UPLOAD_LIMIT_EXCEEDED"),
            ({"error_code": "BASIS_STALE"}, "This quote changed in another tab or session. Reopen it to see the latest version, then try again.", "BASIS_STALE"),
            ({"error_code": "PROFILE_UNAVAILABLE"}, "The company profile was deleted or is not available. Choose another company profile, or save a new one, then try again.", "PROFILE_UNAVAILABLE"),
        ]
        for (data, words, code), actual in zip(cases, self.said([["genericFailureMessage", [data]] for data, _, _ in cases]), strict=True):
            with self.subTest(data):
                self.assertEqual(actual, f"{words} Code: {code}.")

    def test_the_server_reason_names_the_cause_before_its_code(self):
        cases = {
            ("pricing_reference_revision_conflict", "STATE_CONFLICT"): "A newer version of this pricing reference was saved after you opened it, and it could not be loaded. Your changes are still here. Press Save to try again.",
            ("pricing_reference_missing", "PRICING_REFERENCE_UNAVAILABLE"): "This pricing reference was deleted or is not available. Refresh the page to see the current list.",
            ("pricing_reference_name_taken", "NEEDS_INPUT"): "A pricing reference with this name already exists. Choose a different pricing reference name, or refresh the page and switch to Manage to edit it.",
            ("pricing_reference_is_default", "INVALID_REQUEST"): "This is the default pricing reference, so it cannot be deleted.",
            ("profile_revision_conflict", "STATE_CONFLICT"): "This company profile changed in another tab or session. Refresh the page, load it again, then make your change again.",
            ("profile_revision_required", "STATE_CONFLICT"): "This company profile changed in another tab or session. Refresh the page, load it again, then make your change again.",
            ("profile_collision", "STATE_CONFLICT"): "A company profile with this name already exists. Choose a different name, or press Save again to replace it if it is yours.",
            ("profile_unavailable", "PROFILE_UNAVAILABLE"): "This company profile was deleted or is no longer shared with you. Refresh the page to see the current list.",
            ("profile_logo_refused", "NEEDS_INPUT"): "The logo of this company profile cannot be kept. Use a PNG or JPEG logo of 2 MB or less, then save again.",
        }
        answers = [{"reason": reason, "error_code": code, **REFERENCE} for reason, code in cases]
        for ((reason, code), words), actual in zip(cases.items(), self.said([["genericFailureMessage", [data]] for data in answers]), strict=True):
            with self.subTest(reason):
                self.assertEqual(actual, f"{words} Reference: ERR-0BAD5170. Code: {code}.")

    def test_a_failure_staff_cannot_fix_keeps_the_general_words(self):
        general = ["INTERNAL_ERROR", "ANALYSIS_FAILED", "EXPORT_FAILED", "CAPACITY_UNAVAILABLE", "RECOVERY_REQUIRED", "RESULT_NOT_READY",
                   "STATE_CONFLICT", "INVALID_REQUEST", "PRICING_REFERENCE_UNAVAILABLE"]
        answers = [{"error_code": code, "reason": "a_reason_nobody_listed", **REFERENCE} for code in general]
        for code, actual in zip(general, self.said([["genericFailureMessage", [data]] for data in answers]), strict=True):
            with self.subTest(code):
                self.assertEqual(actual, f"{GENERIC} Reference: ERR-0BAD5170. Code: {code}.")

    def test_a_failed_run_says_its_fixable_cause_too(self):
        # The run may be gone, or the quote it was for: the steps hold for both.
        gone = "This run or its quote is no longer there. Open the quote again from the Dashboard, then start it again."
        lost = "The connection was interrupted. Check your internet connection, then try again."
        cases = [
            ("aiAnalysisFailureMessage", [{"fetch_failed": True}], f"{lost} Code: CONNECTION_LOST."),
            ("analysisJobFailureMessage", [{"error_code": "RATE_LIMITED"}], "Too many requests in a short time. Wait a minute, then try again. Code: RATE_LIMITED."),
            ("genericFailureMessage", [{"error_code": "NOT_FOUND"}, "EXPORT_FAILED"], f"{gone} Code: NOT_FOUND."),
            ("analysisJobFailureMessage", [{"error_code": "NOT_FOUND"}], f"{gone} Code: NOT_FOUND."),
            ("aiFailureText", [f"{lost} Code: CONNECTION_LOST."], f"AI analysis failed. {lost} Code: CONNECTION_LOST."),
            ("aiFailureText", [""], "AI analysis failed. Please try again. Contact support if this keeps happening. Code: ANALYSIS_FAILED."),
        ]
        for (name, args, expected), actual in zip(cases, self.said([[name, args] for name, args, _ in cases]), strict=True):
            with self.subTest(name=name, args=args):
                self.assertEqual(actual, expected)


class LostExcelRunTest(unittest.TestCase):
    def test_an_excel_run_the_server_no_longer_knows_says_so(self):
        # What the job route answers then, and a finished run whose rows cannot be read.
        lost = coded_answer({"error": "Not found"}, 404)
        broken = {"status": "completed", "output_rows": None}
        said = run_page(self, r"""
const page = load(["ERROR_CODES", "GENERIC_FAILURE_MESSAGE", "PRICING_AUTHORITY_VARIANTS"], [...HELPERS, "adoptGenerationOutputRows", "generationFailureMessages"],
  { state: { lineItems: [], outputRows: [] }, isPlainObject: (value) => Boolean(value) && typeof value === "object" && !Array.isArray(value) },
  "{ adoptGenerationOutputRows, generationFailureMessages }");
console.log(JSON.stringify(input.map((answer) => page.generationFailureMessages(page.adoptGenerationOutputRows(answer, []), "v1"))));
""", [lost, broken])
        self.assertEqual(said, [["This run or its quote is no longer there. Open the quote again from the Dashboard, then start it again. Code: NOT_FOUND."],
                                [f"{GENERIC} Code: EXPORT_FAILED."]])


class ChangedReferenceWordsTest(unittest.TestCase):
    """The steps each sentence gives were walked in a real browser (docs/testing-plan.md)."""

    CASES = (("pricing_reference_digest_mismatch", 2, CHANGED), ("pricing_reference_digest_mismatch", 1, CHANGED_ONLY_ONE),
             ("pricing_reference_unavailable", 2, GONE), ("pricing_reference_unavailable", 1, GONE_NO_OTHER), ("invalid_snapshot", 2, OTHER), ("pricing_basis_incomplete", 1, OTHER))

    def test_every_place_that_waits_for_a_pricing_review_says_the_same_steps(self):
        said = run_page(self, REVIEW_PAGE + r"""
console.log(JSON.stringify(input.map(([reason, count]) => {
  const out = {};
  const state = { quoteCommercialReview: review(reason), pricingReferences: references(count), activeSidePanel: "customer",
    pricingReferenceId: "synthetic-reference", pricingReferenceSource: "company" };
  const stubs = { state, renderMessages: (messages) => { if (messages.length) out.popup = messages[0]; }, setResultStatus() {}, clearAiFailureBanner() {},
    isPlainObject: (value) => Boolean(value) && typeof value === "object" && !Array.isArray(value), safeQuoteSessionErrorReference: () => "",
    quoteSaveConflict: {}, requireQuoteDraftReopen() {}, appIsBusy: () => false };
  const page = load(REVIEW_CONSTANTS, [...REVIEW_FUNCTIONS, "renderQuoteCommercialReviewState", "generationFailureMessages", "blockedAnalysisReason",
    "showAiBlockedBanner", "stepNotSaved", "quoteSessionSaveFailureCode", "quoteSessionDraftSynchronizationFailureMessage"], stubs,
    "{ quoteCommercialReviewText, blockedStepCode, renderQuoteCommercialReviewState, generationFailureMessages, blockedAnalysisReason, showAiBlockedBanner, stepNotSaved, quoteSessionDraftSynchronizationFailureMessage }");
  out.text = page.quoteCommercialReviewText();
  out.stepCode = page.blockedStepCode(out.text);
  page.renderQuoteCommercialReviewState();
  // The server's copies of the sentence never say why: the page says it from the review the answer carries.
  const refused = { status: "blocked", error_code: "PRICING_REFERENCE_UNAVAILABLE", errors: ["Server words"], quoteCommercialReview: review(reason) };
  state.quoteCommercialReview = null;
  out.excel = page.generationFailureMessages(refused, "v1", true);
  out.analysis = page.blockedAnalysisReason(refused, refused.errors);
  out.noReview = [page.generationFailureMessages({ ...refused, quoteCommercialReview: null }, "v1", true), page.blockedAnalysisReason({}, ["One.", "Two."])];
  out.saved = page.quoteSessionDraftSynchronizationFailureMessage({ status: 400, error_code: "PRICING_REFERENCE_UNAVAILABLE", review_reason: reason });
  // Next while the review stands: nothing was sent, so the review is the only cause there is.
  state.quoteCommercialReview = review(reason);
  const saveFailure = {};
  page.stepNotSaved(saveFailure);
  out.next = page.quoteSessionDraftSynchronizationFailureMessage(saveFailure.failure);
  return out;
})));
""", [case[:2] for case in self.CASES])
        for (reason, count, words), shown in zip(self.CASES, said, strict=True):
            with self.subTest(reason=reason, references=count):
                self.assertEqual(shown, {"text": words, "stepCode": "PRICING_REFERENCE_UNAVAILABLE", "popup": words + REVIEW_CODE,
                                         "excel": [words + REVIEW_CODE], "analysis": words, "saved": words + REVIEW_CODE, "next": words + REVIEW_CODE,
                                         "noReview": [["Server words" + "." + REVIEW_CODE], "One. Two."]})

    def test_a_quote_staff_can_only_view_gives_no_steps_they_cannot_take(self):
        said = run_page(self, REVIEW_PAGE + r"""
console.log(JSON.stringify(input.map((reason) => load(REVIEW_CONSTANTS, REVIEW_FUNCTIONS,
  { state: { quoteViewOnly: true, quoteCommercialReview: review(reason), pricingReferences: references(2) } }, "quoteCommercialReviewText")())));
""", ["pricing_reference_digest_mismatch", "pricing_reference_unavailable"])
        self.assertEqual(said, [OTHER, OTHER])

    def test_next_with_no_reference_chosen_says_none_exist_only_when_none_do(self):
        none = "No pricing references found. Please contact an admin or import a pricing reference in Settings before generating a quote."
        cases = [(0, "pricing_reference_unavailable", none), (2, "pricing_reference_unavailable", GONE), (2, "", "Choose a pricing reference, then press Next.")]
        said = run_page(self, REVIEW_PAGE + r"""
console.log(JSON.stringify(input.map(([count, reason]) => load([...REVIEW_CONSTANTS, "MISSING_PRICING_REFERENCES_MESSAGE", "CHOOSE_PRICING_REFERENCE_MESSAGE"],
  [...REVIEW_FUNCTIONS, "customerNextBlockReason"], { state: { quoteCommercialReview: reason ? review(reason) : null, pricingReferences: references(count) },
    hasReferenceFilesForNavigation: () => true, pendingPricingReference: () => null, currentPricingReference: () => null, customerDetailsBlockReason: () => "" },
  "customerNextBlockReason")())));
""", [case[:2] for case in cases])
        self.assertEqual(said, [words for *_, words in cases])

    def test_a_deleted_reference_asks_for_another_only_when_the_page_lists_one(self):
        # An open page keeps listing the deleted one and never lists one added later; a new tab lists what there is.
        own, other = {"id": "synthetic-reference", "source": "company"}, {"id": "synthetic-1", "source": "company"}
        cases = [([own], GONE_NO_OTHER), ([], GONE_NO_OTHER), ([own, other], GONE), ([other], GONE), ([{**own, "source": "local"}], GONE)]
        said = run_page(self, REVIEW_PAGE + r"""
console.log(JSON.stringify(input.map((listed) => load(REVIEW_CONSTANTS, REVIEW_FUNCTIONS,
  { state: { quoteCommercialReview: review("pricing_reference_unavailable"), pricingReferences: listed } }, "quoteCommercialReviewText")())));
""", [listed for listed, _ in cases])
        self.assertEqual(said, [words for _, words in cases])

    def test_next_without_a_review_keeps_the_general_save_words(self):
        said = run_page(self, REVIEW_PAGE + r"""
const page = load(["ERROR_CODES", ...["QUOTE_COMMERCIAL_REVIEW_STATUS"]], ["quoteCommercialReviewRequired", "stepNotSaved"],
  { state: { quoteCommercialReview: null } }, "{ stepNotSaved }");
const saveFailure = {};
console.log(JSON.stringify([page.stepNotSaved(saveFailure), saveFailure]));
""", None)
        self.assertEqual(said, [False, {"failure": {}}])

    def test_a_new_quote_that_is_not_made_says_why(self):
        lead = "The new quote was not made: "
        cases = [
            ("pricing_reference_digest_mismatch", "USD", 2, lead + "the pricing reference now uses another currency than this quote. Nothing was changed. Start a new quote instead."),
            ("pricing_reference_digest_mismatch", "SGD", 2, lead + "the pricing reference changed and could not be read again. Nothing was changed. Try again."),
            ("pricing_reference_unavailable", "", 2, lead + "this quote's pricing reference is no longer available. Nothing was changed. Start a new quote with another pricing reference instead."),
            ("pricing_reference_unavailable", "", 1, lead + "this quote's pricing reference is no longer available. Nothing was changed. Ask an admin to add a pricing reference, then start a new quote in a new tab."),
            ("invalid_snapshot", "SGD", 2, f"The new quote was not made. {OTHER}"),
        ]
        said = run_page(self, REVIEW_PAGE + r"""
console.log(JSON.stringify(input.map(([reason, currency, count]) => {
  const stubs = { state: { quoteCommercialReview: null, pricingReferences: references(count) },
    isPlainObject: (value) => Boolean(value) && typeof value === "object" && !Array.isArray(value),
    pricingReferenceFromSelectionValue: (value) => (value === "company::synthetic-reference" && currency ? { currency } : null),
    pricingReferenceAuthorityBasis: (reference) => reference && { currency: reference.currency },
    quoteCommercialSnapshotPricingBasis: () => ({ currency: "SGD" }) };
  const say = load(REVIEW_CONSTANTS, [...REVIEW_FUNCTIONS, "newQuoteNotMadeMessage"], stubs, "newQuoteNotMadeMessage");
  return [say({ status: "blocked", error_code: "PRICING_REFERENCE_UNAVAILABLE", quoteCommercialReview: review(reason) }), say({ fetch_failed: true })];
})));
""", [case[:3] for case in cases])
        for (reason, currency, count, words), (shown, other) in zip(cases, said, strict=True):
            with self.subTest(reason=reason, currency=currency, references=count):
                self.assertEqual(shown, words + REVIEW_CODE)
                self.assertEqual(other, "The connection was interrupted. Check your internet connection, then try again. Code: CONNECTION_LOST.")


class ServerNamesTheReasonTest(unittest.TestCase):
    """The page can only say what to do when the answer carries the typed reason; the server's own words stay in the log."""

    def test_a_refused_profile_or_reference_change_carries_its_reason(self):
        for reason, status in (("profile_collision", 409), ("profile_unavailable", 404), ("profile_revision_required", 409),
                               ("profile_revision_conflict", 409), ("pricing_reference_revision_conflict", 409), ("pricing_reference_missing", 404)):
            with self.subTest(reason), mock.patch.object(server, "write_local_log"):
                answer = server.storage_access_error_payload(server.SqagStorageAccessError("Synthetic internal words.", status=status, reason=reason))
                self.assertEqual((answer["reason"], answer["status"]), (reason, "blocked"))
                self.assertNotIn("Synthetic internal words", str(answer))

    def test_any_other_storage_reason_stays_out_of_the_answer(self):
        with mock.patch.object(server, "write_local_log"):
            answer = server.storage_access_error_payload(server.SqagStorageAccessError("Synthetic internal words.", status=503, reason="synthetic_reason"))
        self.assertNotIn("synthetic_reason", str(answer))

    def test_a_default_pricing_reference_says_it_cannot_be_deleted(self):
        with mock.patch.object(server, "DEFAULT_PRICING_REFERENCE_ID", "synthetic-default"), self.assertRaises(server.SettingsRefusal) as caught:
            server.delete_pricing_reference_pack("synthetic-default", save_revision=None)
        self.assertEqual(server.settings_refusal_answer(caught.exception)["reason"], "pricing_reference_is_default")

    def test_a_logo_the_server_refuses_carries_its_reason(self):
        big = "data:image/png;base64," + "A" * (4 * (server.MAX_PROFILE_LOGO_BYTES // 3 + 10))
        for name, logo in (("too large", big), ("another type", "data:image/gif;base64,R0lGOD=="), ("a renamed file", "data:image/png;base64,R0lGODlh")):
            with self.subTest(name), self.assertRaises(ValueError) as caught:
                server.check_profile_logo_data_url({"company": {"logo_data_url": logo}})
            self.assertEqual(server.settings_refusal_answer(caught.exception)["reason"], "profile_logo_refused")

    def test_an_untyped_refusal_has_no_reason(self):
        self.assertEqual(server.settings_refusal_answer(ValueError("Synthetic words.")), {"status": "blocked", "errors": ["Synthetic words."]})


class EveryCodeIsSortedTest(unittest.TestCase):
    """docs/error-codes.md says of every code whether staff read its own words or the general ones."""

    @staticmethod
    def sorted_codes(text):
        rows = table(section(text, "Own words or general"))
        return {side: [code for code, kind, _why in rows if kind == side] for side in ("Own words", "General")}, rows

    def test_every_code_is_in_exactly_one_list(self):
        sides, rows = self.sorted_codes(DOC.read_text(encoding="utf-8"))
        self.assertEqual(sorted(sides["Own words"] + sides["General"]), sorted(ERROR_CODES))
        self.assertEqual(len(rows), len(ERROR_CODES))

    def test_the_page_agrees_with_the_lists(self):
        sides, _ = self.sorted_codes(DOC.read_text(encoding="utf-8"))
        block = re.search(r"const FAILURE_CODE_MESSAGES = new Map\(\[(.*?)\n\]\);", PAGE.read_text(encoding="utf-8"), re.S).group(1)
        named = re.findall(r'^  \["([A-Z_]+)"', block, re.M)
        self.assertGreater(len(named), 7)
        self.assertLessEqual(set(named), set(sides["Own words"]))
        # The code of a failed run or an unexpected failure is never one staff can fix.
        self.assertLessEqual({"INTERNAL_ERROR", *JOB_CODES.values()}, set(sides["General"]))

    def test_the_reasons_the_page_knows_are_ones_the_server_sends(self):
        block = re.search(r"const FAILURE_REASON_MESSAGES = new Map\(\[(.*?)\n\]\);", PAGE.read_text(encoding="utf-8"), re.S).group(1)
        named = set(re.findall(r'^  \["([a-z_]+)"', block, re.M))
        self.assertEqual(named, set(server.STAFF_REFUSAL_REASONS) | set(server.SETTINGS_REFUSAL_REASONS))
        self.assertEqual({reason: REASON_CODES.get(reason) for reason in ("pricing_reference_name_taken", "profile_logo_refused")},
                         {"pricing_reference_name_taken": "NEEDS_INPUT", "profile_logo_refused": "NEEDS_INPUT"})


if __name__ == "__main__":
    unittest.main()
