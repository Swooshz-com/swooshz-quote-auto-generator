"""What staff read and keep when the server refuses what they pressed (#250), on the production page script.

`tests/refused_requests_harness.cjs` runs webapp/static/app.js with a stand-in screen; the refusals it is given are the
server's own answers. Synthetic data only: no provider, no paid AI, no browser.
"""
import json
import os
import subprocess
import unittest
from unittest import mock

from tests import test_webapp as fixtures
from webapp import error_codes

webapp = fixtures.webapp
PRICING_BASIS = {"currency": "SGD", "source": "company", "id": "synthetic-reference", "digest": "sha256:" + "a" * 64}
REVIEWS = {
    reason: {"status": 400, "body": {
        "status": "blocked", "errors": [webapp.QUOTE_COMMERCIAL_REVIEW_MESSAGE], "error_code": "PRICING_REFERENCE_UNAVAILABLE",
        "quoteCommercialReview": webapp.build_quote_commercial_review(reason, pricing_basis=PRICING_BASIS)}}
    for reason in ("pricing_reference_digest_mismatch", "pricing_reference_unavailable")
}


def coded(status, body):
    return {"status": status, "body": error_codes.coded_answer(body, status)}


# Answers a synthetic server cannot be made to give in a moment, in its own shapes.
OTHER_REFUSALS = {
    **REVIEWS,
    "started before": coded(400, {"job_id": "job-refused-12345678", "type": "draft", "status": "blocked",
                                  "errors": ["This AI request was already accepted."], "idempotent_replay": True}),
    "storage": coded(503, webapp.storage_access_error_payload(webapp.SqagStorageAccessError(
        "AI spend storage is unavailable.", status=503, reason="quote_spend_claim_unavailable"))),
    "page out of date": coded(403, {"status": "blocked", "errors": ["Missing or invalid local session token."], "error_code": "CSRF_INVALID"}),
    "too many requests": coded(429, {"status": "blocked", "errors": ["Too many requests. Please wait and try again."]}),
}
CONFLICT = {"conflict": coded(409, {"status": "conflict", "reason_code": "quote_draft_stale", "errors": ["Synthetic"]})}


class RefusedRequestsTest(unittest.TestCase):
    def run_case(self, name, refusals):
        completed = subprocess.run([fixtures.require_node(self), "tests/refused_requests_harness.cjs", name], cwd=fixtures.ROOT,
                                   input=json.dumps(refusals), text=True, encoding="utf-8", capture_output=True, timeout=60)
        self.assertEqual(completed.returncode, 0, completed.stderr[-3000:])
        return completed.stdout

    def server_refusals(self):
        """The server's own answers to an analysis it refuses to start."""
        helper = fixtures.WebappServerTest("test_run410_non_string_top_level_output_text_is_shape_failure")
        helper.setUp()
        self.addCleanup(helper.doCleanups)
        helper.reset_rate_limit_state()
        changes = {
            "no picture": lambda payload: payload.update(images=[]),
            "details missing": lambda payload: payload["client"].update(address=""),
            "known details too long": lambda payload: payload["project"].update(known_details="x" * 2001),
            "rate 0": lambda payload: payload.update(quote_exchange_rate=0),
            "quote deleted": lambda payload: payload.update(quote_session={"session_id": "quote-20261225-000000-deadbeef"}),
        }
        refused = {}
        with mock.patch.dict(os.environ, {"APP_MODE": "local", "USER_TYPE": "user"}), \
                mock.patch.object(webapp, "draft_quote_basis", side_effect=AssertionError("no AI")), \
                fixtures.LocalRunnerServer() as runner:
            session = helper.http_json(runner, "GET", "/api/session")["body"]
            for name, change in changes.items():
                payload = fixtures.valid_payload()
                change(payload)
                answer = helper.http_json(runner, "POST", "/api/jobs", headers={session["csrf_header"]: session["csrf_token"]},
                                          body={"type": "draft", "payload": payload, "job_id": "job-refused-12345678"})
                refused[name] = {"status": answer["status"], "body": answer["body"]}
        return refused

    def test_a_refused_analysis_says_the_same_after_a_refresh(self):
        words = json.loads(self.run_case("start", {**self.server_refusals(), **OTHER_REFUSALS}))
        self.assertEqual(words["rate 0"], "AI analysis blocked. Enter an exchange rate above 0 on the Customer step. Code: NEEDS_INPUT.")
        self.assertEqual(words["started before"], "AI analysis failed. This analysis was already started once, and its result is no longer "
                         "there. Start the analysis again: it is a new AI run and is charged. Code: IDEMPOTENCY_CONFLICT.")
        self.assertEqual(words["page out of date"], "AI analysis failed. This page is out of date. Refresh it, then try again. Code: CSRF_INVALID.")
        self.assertRegex(words["storage"], r"^AI analysis failed\. Please try again\. .* Reference: ERR-[0-9A-F]{8}\. Code: CAPACITY_UNAVAILABLE\.$")
        # A refusal with a support reference is a failure, not something staff still have to fill in.
        self.assertRegex(words["quote deleted"], r"^AI analysis failed\. This run or its quote is no longer there\. .* Reference: ERR-[0-9A-F]{8}\. Code: NOT_FOUND\.$")
        for reason in REVIEWS:
            self.assertRegex(words[reason], r"^AI analysis blocked\. Pricing review required: ")

    def test_a_start_whose_save_is_refused_is_the_not_saved_dialog_after_a_refresh_too(self):
        self.run_case("notSaved", {**CONFLICT, "too long": coded(413, webapp.quote_too_long_answer())})

    def test_a_refused_excel_or_pdf_says_the_same_after_a_refresh(self):
        for words in json.loads(self.run_case("files", OTHER_REFUSALS)).values():
            self.assertEqual(words["page out of date"], "This page is out of date. Refresh it, then try again. Code: CSRF_INVALID.")

    def test_an_excel_or_pdf_whose_save_is_refused_is_the_not_saved_dialog_after_a_refresh_too(self):
        self.run_case("filesNotSaved", CONFLICT)

    def test_a_refused_confirm_leaves_a_finished_quote_as_it_was(self):
        self.run_case("confirmAlone", REVIEWS)

    def test_what_staff_changed_is_saved_beside_a_refused_confirm(self):
        self.run_case("confirmAfterAChange", REVIEWS)

    def test_an_analysis_without_a_result_leaves_a_finished_quote_as_it_was(self):
        self.run_case("analysisAlone", {**self.server_refusals(), **OTHER_REFUSALS, **CONFLICT})

    def test_what_staff_changed_is_saved_before_a_refused_analysis(self):
        self.run_case("analysisAfterAChange", REVIEWS)

    def test_a_sign_in_that_ends_during_an_analysis_keeps_the_finished_quote(self):
        self.run_case("analysisAndSignIn", {})

    def test_a_quote_an_earlier_page_saved_as_analyzing_never_takes_another_quotes_step(self):
        self.run_case("savedWhileAnalysing", {})

    def test_an_older_output_names_confirm_and_no_changed_reference(self):
        self.run_case("olderOutput", {})

    def test_a_deleted_quote_is_never_called_changed(self):
        # What the server answers of a quote that is gone: tests/test_quote_page_saves.py asks it on each storage.
        gone = {**CONFLICT["conflict"]["body"], "quote_gone": True}
        words = json.loads(self.run_case("deletedQuote", {"save": {"status": 409, "body": gone}, "run": {**gone, "status": "failed"}}))
        for press, (said, others) in words.items():
            with self.subTest(press=press):
                self.assertRegex(said, r"^This quote is no longer in the Dashboard: it was deleted, or you can no longer open it\. .*Code: NOT_FOUND\.$")
                self.assertEqual(others, 0)

    def test_a_lost_save_before_an_analysis_costs_no_total(self):
        self.run_case("lostSaveThenReview", {})

    def test_a_page_with_nothing_new_is_not_told_that_it_loses_changes(self):
        # The server looked at this page's own saves: the change is somebody else's.
        conflict = {"status": 409, "body": {**CONFLICT["conflict"]["body"], "page_saves_checked": True}}
        words = json.loads(self.run_case("nothingNew", {"conflict": conflict}))
        self.assertEqual(words["nothing of their own"], [
            "This quote changed in another tab or session. Reopen it to see the latest version, then try again. Code: BASIS_STALE.", "", "dashboard", [], True])
        for own, losses, leaves in (("a change of their own", ["unsaved"], False), ("a Re message half typed", ["unsaved", "message"], True)):
            with self.subTest(own=own):
                again, *left = words[own]
                self.assertIn("Reopen drops the changes on this page", again)
                self.assertEqual(left, [again, "quote", losses, leaves])

    def test_a_long_re_message_is_said_back_whole(self):
        self.run_case("longReMessage", {})

    def test_an_undone_change_does_not_stay_on_the_server(self):
        self.run_case("undone", {})

    def test_an_analysis_that_never_started_says_so(self):
        words = json.loads(self.run_case("neverStarted", {"gone": coded(404, {"error": "Not found"})}))
        for never in ("kept over a sign-in", "asked for by Re-Analyse"):
            self.assertRegex(words[never], r"^The analysis did not start, or its result is no longer there\. Press Re-Analyse to start it\. .*Code: NOT_FOUND\.$")
        self.assertRegex(words["had started"], r"^AI analysis failed\. This run or its quote is no longer there\. ")


if __name__ == "__main__":
    unittest.main()
