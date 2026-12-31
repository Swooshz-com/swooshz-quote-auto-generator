"""What a refused sign-in says, and whose email the error log records (#250), over the real routes and real log files.

The sign-in page tells its kinds of refusal apart and never says whether an email is approved. A logged failure with a
reference names the signed-in staff member in the log only. Synthetic accounts, no provider calls.
"""
import base64
import contextlib
import html
import http.cookies
import json
import os
import re
import tempfile
import time
import unittest
import urllib.parse
from pathlib import Path
from unittest import mock

from tests import test_internal_password_auth_webapp as http_fixtures
from tests import test_webapp as fixtures
from tests.test_error_codes import run_page
from tests.test_internal_password_auth import email, password_for
from tests.test_reference_image_limits import compressible_png
from webapp import internal_password_auth as auth
from webapp import quote_api_auth
from webapp import server as webapp

ORIGIN = http_fixtures.ORIGIN
WRITE_LOG = webapp.write_local_log  # The HTTP fixture replaces it; these tests read the files it really writes.
REFERENCE = r"ERR-[0-9A-F]{8}"
WRONG_PASSWORD = "synthetic-wrong-password"
UNKNOWN = "not-approved@example.com"
END = " If this keeps happening, contact support with reference {reference}. Code: {code}."
WRONG_DETAILS = "The email or password is not right. Check both, then press Try again."
FORM_EXPIRED = ("This sign-in form has expired, usually because it was left open too long, "
                "or because another one was opened in this browser. Press Try again to open a new form, then sign in.")
TOO_MANY = "Too many sign-in tries in a short time. Wait one minute, then press Try again."
OUR_FAULT = ("Sign-in is not working because of a fault on our side, not because of your details. "
             "Wait a few minutes, then press Try again.")
FORM_INCOMPLETE = "The sign-in form did not arrive complete. Press Try again to open a new form, then sign in."
OTHER_PAGE = "This sign-in did not come from this app's own sign-in page. Press Try again to open it, then sign in."


class RealSignIn(unittest.TestCase):
    """The HTTP fixture with a clock the test moves and the app's own log files."""

    extra_env = {}

    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.site = http_fixtures.InternalPasswordAuthWebappTest(methodName="runTest")
        self.site.setUp(extra_env={"QUOTE_LOG_ROOT": str(self.folder / "logs"), **self.extra_env})
        self.addCleanup(self.site.doCleanups)
        self.enterContext(mock.patch.object(webapp, "write_local_log", WRITE_LOG))
        self.enterContext(mock.patch.object(webapp, "safe_stderr"))
        self.now = [1_800_000_000]
        self.server = self.site.server
        self.server.internal_auth = auth.InternalAuthState(clock=lambda: self.now[0])
        self.addCleanup(self.fresh_limits)

    @staticmethod
    def fresh_limits():
        webapp.RATE_LIMIT_BUCKETS.clear()
        webapp.RATE_LIMIT_OVERFLOW_BUCKETS.clear()

    def log_text(self):
        return "".join(path.read_text(encoding="utf-8") for path in sorted((self.folder / "logs").rglob("*.*")))

    def records(self):
        return [json.loads(line) for path in sorted((self.folder / "logs").rglob("*.jsonl"))
                for line in path.read_text(encoding="utf-8").splitlines()]

    def record_for(self, reference, event=None):
        found = [record for record in self.records() if record["details"].get("error_reference") == reference
                 and event in (None, record["event"])]
        self.assertEqual(len(found), 1, found)
        return found[0]

    def post_form(self, typed, password, *, form=None, headers=None):
        nonce, binding = form or self.site.start()
        body = urllib.parse.urlencode({"nonce": nonce, "email": typed, "password": password})
        return self.site.http("POST", "/login", {
            "Origin": ORIGIN, "Cookie": binding, "Content-Type": "application/x-www-form-urlencoded", **(headers or {}),
        }, body)

    def refused(self, answer, status, code, words):
        """The refusal page says exactly these words, with its code and a reference; returns the reference."""
        got, headers, body = answer
        page = body.decode("utf-8")
        shown = html.unescape(re.search(r'<p id="authPageMessage">([^<]*)</p>', page).group(1))
        reference = re.search(REFERENCE, shown)
        self.assertIsNotNone(reference, shown)
        self.assertEqual(shown, words + END.format(reference=reference.group(0), code=code))
        self.assertEqual(got, status)
        self.assertIn('<h1 id="authPageTitle">Could not sign in</h1>', page)
        self.assertIn('href="/login">Try again</a>', page)
        self.assertEqual([value for value in headers.get_all("Set-Cookie", [])
                          if value.startswith(webapp.SESSION_COOKIE_NAME + "=")], [])
        return reference.group(0)

    def signed_in(self, alias=None):
        status, headers, _ = self.site.login(alias)
        self.assertEqual(status, 302)
        cookie = webapp.SESSION_COOKIE_NAME + "=" + self.site.cookie(headers, webapp.SESSION_COOKIE_NAME)
        _, _, body = self.site.http("GET", "/api/session", {"Cookie": cookie})
        session = json.loads(body)
        return {"Cookie": cookie, "Origin": ORIGIN, "Content-Type": "application/json",
                session["csrf_header"]: session["csrf_token"]}


class RefusedSignInWordsTest(RealSignIn):
    def test_wrong_details_never_say_which_one(self):
        pages = {}
        for label, typed, password in (
            ("approved email, wrong password", email(), WRONG_PASSWORD),
            ("approved email, other role's password", email(), password_for(email("operator"))),
            ("unknown email, real password", UNKNOWN, password_for(email())),
            ("not an email", "staff", WRONG_PASSWORD),
            ("password too short", email(), "short"),
        ):
            with self.subTest(label), mock.patch.object(
                    auth.hashlib, "pbkdf2_hmac", wraps=auth.hashlib.pbkdf2_hmac) as derive:
                answer = self.post_form(typed, password)
                reference = self.refused(answer, 403, "AUTH_REQUIRED", WRONG_DETAILS)
                self.assertEqual(derive.call_count, 1)  # The same single slow check whoever is typed.
                pages[label] = answer[2].replace(reference.encode(), b"")
        self.assertEqual(len(set(pages.values())), 1)

    def test_a_form_left_open_too_long_says_so_for_every_email(self):
        for typed in (email(), UNKNOWN):
            with self.subTest(typed):
                form = self.site.start()
                self.now[0] += auth.LOGIN_NONCE_TTL_SECONDS
                with mock.patch.object(auth.hashlib, "pbkdf2_hmac", side_effect=AssertionError("password check")):
                    self.refused(self.post_form(typed, password_for(email()), form=form), 403, "AUTH_REQUIRED", FORM_EXPIRED)
        # The browser drops the form's cookie at the same moment, so a real late form arrives without it.
        nonce, _ = self.site.start()
        self.refused(self.post_form(email(), password_for(email()), form=(nonce, "")), 403, "AUTH_REQUIRED", FORM_EXPIRED)
        # A form already sent once is refused the same way, and a new one still signs in.
        form = self.site.start()
        self.assertEqual(self.post_form(email(), password_for(email()), form=form)[0], 302)
        self.refused(self.post_form(email(), password_for(email()), form=form), 403, "AUTH_REQUIRED", FORM_EXPIRED)

    def test_too_many_tries_say_so_for_every_email(self):
        form = self.site.start()
        for _ in range(webapp.POST_RATE_LIMITS["/login"]):
            self.assertEqual(self.post_form(UNKNOWN, WRONG_PASSWORD, form=form)[0], 403)
        with mock.patch.object(auth.hashlib, "pbkdf2_hmac", side_effect=AssertionError("password check")):
            for typed in (email(), UNKNOWN):
                with self.subTest(typed):
                    self.refused(self.post_form(typed, WRONG_PASSWORD, form=form), 429, "RATE_LIMITED", TOO_MANY)

    def test_opening_the_form_too_often_says_the_same(self):
        for _ in range(webapp.POST_RATE_LIMITS["/login/nonce"]):
            self.site.start()
        self.refused(self.site.http("GET", "/login"), 429, "RATE_LIMITED", TOO_MANY)

    def test_a_fault_on_our_side_says_so(self):
        def capacity():
            with mock.patch.object(auth, "MAX_LOGIN_NONCES", 0):
                return self.site.http("GET", "/login")

        def settings_changed_since_start():
            with mock.patch.dict("os.environ", {"SQAG_INTERNAL_LOGIN_PASSWORD": "changed-synthetic-password"}):
                return self.post_form(email(), password_for(email()))

        def no_room_for_a_session():
            with mock.patch.object(auth, "MAX_INTERNAL_SESSIONS", 0):
                return self.post_form(email(), password_for(email()))

        # The log names the cause: a full table is not a wrong setting (#250).
        for fault, logged in ((capacity, "login_capacity"), (settings_changed_since_start, "login_configuration"),
                              (no_room_for_a_session, "login_capacity")):
            with self.subTest(fault.__name__):
                reference = self.refused(fault(), 503, "CAPACITY_UNAVAILABLE", OUR_FAULT)
                self.assertEqual(self.record_for(reference, "security_event")["details"]["reason"], logged)

    def test_a_form_that_is_cut_short_or_from_another_page_says_so(self):
        form = {"Origin": ORIGIN, "Content-Type": "application/x-www-form-urlencoded"}
        self.refused(self.site.http("POST", "/login", form, "email=x"), 403, "AUTH_REQUIRED", FORM_INCOMPLETE)
        for other in ({"Origin": "https://other.example.test"}, {"Referer": "https://other.example.test/"}):
            with self.subTest(other):
                self.refused(self.post_form(email(), WRONG_PASSWORD, headers=other), 403, "CSRF_INVALID", OTHER_PAGE)


class SignInFormWorksOnceTest(RealSignIn):
    """A form works once, for ten minutes, in the browser it was made for (#209 row 87).

    A browser holds one form cookie, the newest form's, whichever of its windows sends a form. The first test is the form
    that must sign in; each case after it is a way to send one that must not (one server for all, to keep them quick).
    """

    FORM_COOKIE = "sqag_login_binding"

    def setUp(self):
        super().setUp()
        self.new_browser()

    def new_browser(self):
        self.cookies = {}  # Every answer's cookies are kept, replaced or dropped as a browser does.
        self.fresh_limits()

    def keep_cookies(self, headers):
        for raw in headers.get_all("Set-Cookie", []):
            for name, cookie in http.cookies.SimpleCookie(raw).items():
                if cookie["max-age"] == "0":
                    self.cookies.pop(name, None)
                else:
                    self.cookies[name] = cookie.value

    def open_form(self):
        """Opens the sign-in form in one more window of the browser and returns its number."""
        status, headers, body = self.site.http("GET", "/login")
        self.assertEqual(status, 200)
        self.keep_cookies(headers)
        return re.search(rb'name="nonce" value="([^"]+)"', body).group(1).decode()

    def send(self, number, password=None, cookies=None):
        cookies = self.cookies if cookies is None else cookies
        cookie = "; ".join(f"{name}={value}" for name, value in cookies.items())
        answer = self.post_form(email(), password or password_for(email()), form=(number, cookie))
        if cookies is self.cookies:
            self.keep_cookies(answer[1])
        return answer

    def assert_never_signs_in(self, number, cookies=None):
        """The right email and password do not help, and the password is not even looked at."""
        with mock.patch.object(auth.hashlib, "pbkdf2_hmac", side_effect=AssertionError("password check")):
            status, headers, _ = self.send(number, cookies=cookies)
        self.assertEqual(status, 403)
        self.assertEqual(self.site.cookie(headers, webapp.SESSION_COOKIE_NAME), "")

    def test_the_newest_form_signs_in_after_an_older_one_was_refused(self):
        older, newest = self.open_form(), self.open_form()
        self.assertEqual(self.send(older)[0], 403)
        self.assertIn(self.FORM_COOKIE, self.cookies, "refusing the older form took the newest form's cookie away")
        self.assertEqual(self.send(newest)[0], 302)
        self.assertNotIn(self.FORM_COOKIE, self.cookies)

    def an_older_form_sent_again_never_signs_in(self):
        older = self.open_form()
        its_own = dict(self.cookies)
        newest = self.open_form()
        for cookies in (None, None, its_own):  # The last try brings back the cookie the form was made with.
            self.assert_never_signs_in(older, cookies)
        self.assertEqual(self.send(newest)[0], 302)

    def no_form_signs_in_once_the_newest_was_used(self):
        older, newest = self.open_form(), self.open_form()
        before = dict(self.cookies)
        self.assertEqual(self.send(newest)[0], 302)
        for number in (older, newest):
            for cookies in (None, before):
                with self.subTest(older=number == older, cookie_kept=cookies is before):
                    self.assert_never_signs_in(number, cookies)

    def a_wrong_password_uses_the_newest_form_up(self):
        number = self.open_form()
        before = dict(self.cookies)
        self.assertEqual(self.send(number, WRONG_PASSWORD)[0], 403)
        self.assertNotIn(self.FORM_COOKIE, self.cookies)
        self.assert_never_signs_in(number, before)

    def a_form_of_another_browser_never_signs_in(self):
        theirs, their_cookie = self.site.start()
        mine = self.open_form()
        self.assert_never_signs_in(theirs)
        self.assert_never_signs_in(theirs, dict([their_cookie.split("=", 1)]))
        self.assertEqual(self.send(mine)[0], 302)

    def a_kept_cookie_gives_a_form_no_more_than_its_ten_minutes(self):
        older, newest = self.open_form(), self.open_form()
        self.assert_never_signs_in(older)
        before = dict(self.cookies)
        self.now[0] += auth.LOGIN_NONCE_TTL_SECONDS
        self.assert_never_signs_in(newest, before)

    def a_form_without_its_cookie_never_signs_in(self):
        number = self.open_form()
        for cookies in ({}, {self.FORM_COOKIE: ""}):
            self.assert_never_signs_in(number, cookies)

    def of_two_windows_opened_together_the_one_the_browser_kept_signs_in(self):
        # Both answers are on their way at once, so the cookie that arrives last may be the first form's.
        first, first_cookie = self.site.start()
        second, _ = self.site.start()
        self.cookies = dict([first_cookie.split("=", 1)])
        self.assert_never_signs_in(second)
        self.assertEqual(self.send(first)[0], 302)

    def test_no_other_way_to_send_a_form_signs_in(self):
        for case in (
            self.an_older_form_sent_again_never_signs_in,
            self.no_form_signs_in_once_the_newest_was_used,
            self.a_wrong_password_uses_the_newest_form_up,
            self.a_form_of_another_browser_never_signs_in,
            self.a_kept_cookie_gives_a_form_no_more_than_its_ten_minutes,
            self.a_form_without_its_cookie_never_signs_in,
            self.of_two_windows_opened_together_the_one_the_browser_kept_signs_in,
        ):
            with self.subTest(case.__name__):
                self.new_browser()
                case()


class RefusedSignInLogTest(RealSignIn):
    """The typed email is logged only when it is an approved staff email, and never shown."""

    def assert_logged(self, answer, expected, typed=""):
        reference = re.search(REFERENCE, answer[2].decode("utf-8")).group(0)
        record = self.record_for(reference, "security_event")
        self.assertEqual(record.get("staff_email"), expected)
        if typed:
            self.assertNotIn(html.escape(typed).encode(), answer[2])
            self.assertNotIn(typed, str(answer[1]))
        self.assertNotIn(WRONG_PASSWORD, self.log_text())

    def test_only_an_approved_typed_email_is_logged(self):
        for typed, expected in (
            (email(), email()),
            ("  " + email("operator").upper() + " ", email("operator")),
            (UNKNOWN, None),
            ("FAKE-password-in-the-email-box", None),
            (email() + ".example.com", None),
            ("", None),
        ):
            with self.subTest(typed):
                self.assert_logged(self.post_form(typed, WRONG_PASSWORD), expected, typed)
        for never in (UNKNOWN, "FAKE-password-in-the-email-box", email() + ".example.com"):
            self.assertNotIn(never, self.log_text())

    def test_every_kind_of_refused_form_follows_the_same_rule(self):
        def expired(typed):
            form = self.site.start()
            self.now[0] += auth.LOGIN_NONCE_TTL_SECONDS
            return self.post_form(typed, WRONG_PASSWORD, form=form)

        def too_many(typed):
            form = self.site.start()
            with mock.patch.object(webapp, "is_rate_limited", return_value=True):
                return self.post_form(typed, WRONG_PASSWORD, form=form)

        def our_fault(typed):
            with mock.patch.dict("os.environ", {"SQAG_INTERNAL_LOGIN_PASSWORD": "changed-synthetic-password"}):
                return self.post_form(typed, WRONG_PASSWORD)

        for refuse in (expired, too_many, our_fault):
            for typed, expected in ((email(), email()), (UNKNOWN, None)):
                with self.subTest(refuse.__name__, typed=typed):
                    self.assert_logged(refuse(typed), expected, typed)

    def test_a_refusal_before_anything_is_typed_names_nobody(self):
        signed_in = self.signed_in()
        with mock.patch.object(webapp, "is_rate_limited", return_value=True):
            self.assert_logged(self.site.http("GET", "/login", {"Cookie": signed_in["Cookie"]}), None)


class ErrorLogNamesWhoHitItTest(RealSignIn):
    """Every logged failure with a reference carries the signed-in person's email, in the log file only."""

    def assert_named(self, answer, who, *, event=None):
        status, headers, body = answer
        self.assertGreaterEqual(status, 400, body)
        text = body.decode("utf-8")
        self.assertNotIn("@", text + str(headers))
        record = self.record_for(re.search(REFERENCE, text).group(0), event)
        self.assertEqual(record.get("staff_email"), who)
        self.assertNotIn("@", json.dumps({key: value for key, value in record.items() if key != "staff_email"}))

    def broken_notes(self):
        return mock.patch.object(self.server.whats_new, "public_payload", side_effect=RuntimeError("synthetic"))

    def test_a_failed_action_names_the_person_signed_in(self):
        for alias in (email(), email("operator")):
            with self.subTest(alias), self.broken_notes():
                self.assert_named(self.site.http("GET", "/api/whats-new", self.signed_in(alias)), alias)

    def test_a_failure_the_page_reports_names_the_server_s_own_record_of_the_person(self):
        headers = self.signed_in(email("operator"))
        details = {"error_reference": "ERR-1234ABCD", "url": "/api/quote-sessions", "staff_email": email("forged"),
                   "nested": {"staff_email": email("forged")}}
        status, _, body = self.site.http("POST", "/api/log", headers, json.dumps({"event": "client_error", "details": details}))
        self.assertEqual((status, json.loads(body)), (200, {"status": "logged"}))
        self.assertEqual(self.record_for("ERR-1234ABCD")["staff_email"], email("operator"))
        self.assertNotIn(email("forged"), self.log_text())

    def test_a_line_without_a_real_reference_names_nobody(self):
        headers = self.signed_in()
        for details in ({}, {"error_reference": ""}, {"error_reference": "none"}, {"error_reference": ["ERR-1234ABCD"]}):
            self.site.http("POST", "/api/log", headers, json.dumps({"event": "client_error", "details": details}))
        self.site.http("POST", "/api/log", {**headers, "Origin": "https://other.example.test"}, "{}")
        self.assertEqual(self.site.http("POST", "/logout", headers)[0], 204)
        self.assertGreaterEqual(len(self.records()), 6)
        self.assertNotIn("@", self.log_text())

    def test_a_refused_api_call_names_the_person_without_using_their_session(self):
        headers = self.signed_in()
        session = webapp.verified_cookie_payload(headers["Cookie"].split("=", 1)[1], allow_expired=True)["session_id"]
        before = dict(self.server.internal_auth._sessions[session])
        self.now[0] += 600
        answer = self.site.http("GET", "/api/v1/quote-requests/quote-request-1", {"Cookie": headers["Cookie"],
                                quote_api_auth.SERVICE_HEADER: "Bearer synthetic"})
        self.assert_named(answer, email(), event="security_event")
        self.assertEqual(self.server.internal_auth._sessions[session], before)
        # Nobody is signed in once the session has ended, and a service call has no person.
        self.now[0] += auth.INTERNAL_SESSION_IDLE_SECONDS
        for cookie in ({"Cookie": headers["Cookie"]}, {}):
            self.assert_named(self.site.http("GET", "/api/v1/quote-requests/quote-request-1", {
                **cookie, quote_api_auth.SERVICE_HEADER: "Bearer synthetic"}), None, event="security_event")

    def test_one_request_never_names_the_person_of_another(self):
        with self.broken_notes():
            self.assert_named(self.site.http("GET", "/api/whats-new", self.signed_in()), email())
        reference = webapp.new_error_reference()
        self.assertTrue(webapp.write_local_log("server_error", {"error_reference": reference}))
        self.assertNotIn("staff_email", self.record_for(reference))


class StoredQuoteLogTest(RealSignIn):
    """With quotes in storage: a job's line names who started it, though it fails on its own thread after the request is
    answered, and no line holds an uploaded file's name."""

    def setUp(self):
        self.own_environment = dict(os.environ)  # Node needs it; the HTTP fixture clears it.
        pricing = fixtures.WebappServerTest(methodName="runTest")  # Its setUp provides the synthetic pricing data.
        pricing.setUp()
        self.addCleanup(pricing.doCleanups)
        self.database = Path(self.enterContext(tempfile.TemporaryDirectory(ignore_cleanup_errors=True))) / "jobs.sqlite3"
        url = "sqlite:///" + self.database.as_posix()
        self.extra_env = {
            "SQAG_STORAGE_MODE": "database", "SQAG_ARTIFACT_STORAGE_MODE": "database", "SQAG_DATABASE_URL": url,
            "SQAG_TRACKING_HMAC_KEY": "synthetic-tracking-hmac-key-value", "SQAG_TRACKING_HMAC_KEY_VERSION": "test-v1",
            "OPENROUTER_API_KEY": "synthetic-key", **fixtures.SYNTHETIC_DRAFT_CONFIG,
        }
        super().setUp()
        webapp.apply_sqag_storage_migrations(url)

    def failed_analysis(self, headers, images=None):
        """Starts a real analysis job as this person and returns its failed answer."""
        session = webapp.session_from_cookie_header(headers["Cookie"], auth_state=self.server.internal_auth)
        storage = webapp.app_storage_for_auth_session(session)
        payload, _ = fixtures.eligible_database_publication_fixture(storage, "quote-log-synthetic", suffix="log")
        storage.create_or_update_quote_session(payload)
        if images:
            payload["images"] = images
        status, _, body = self.site.http("POST", "/api/jobs", headers, json.dumps({"type": "draft", "payload": payload}))
        self.assertEqual(status, 202, body)
        job_id = json.loads(body)["job_id"]
        self.addCleanup(webapp.JOBS.pop, job_id, None)
        deadline = time.monotonic() + 30
        job = {}
        while job.get("status") != "failed" and time.monotonic() < deadline:
            time.sleep(0.05)
            job = json.loads(self.site.http("GET", "/api/jobs/" + job_id, headers)[2])
        self.assertEqual(job.get("status"), "failed", job)
        self.assertNotIn("@", json.dumps(job))
        return job

    def test_a_failed_analysis_names_who_started_it_and_its_usage_record_does_not(self):
        headers = self.signed_in(email("operator"))

        def fail(*_args, **_kwargs):
            webapp.log_ai_call_attempt(feature="draft_quote_basis", provider=webapp.AI_PROVIDER_OPENROUTER,
                                       status="failed", error_reference="ERR-0000AAAA")
            raise RuntimeError("synthetic failure")

        with mock.patch.object(webapp, "draft_quote_basis", side_effect=fail):
            job = self.failed_analysis(headers)
        record = self.record_for(job["error_reference"], "draft_worker_failed")
        self.assertEqual(record["staff_email"], email("operator"))
        usage = self.record_for("ERR-0000AAAA", "ai_call_attempt")
        self.assertNotIn("staff_email", usage)
        self.assertNotIn("@", "".join(path.read_text(encoding="utf-8") for path in self.folder.rglob("*.summary.md")))

    def test_an_unreadable_picture_names_the_person_in_the_log_and_the_picture_only_to_them(self):
        unreadable = "data:image/jpeg;base64," + base64.b64encode(b"\xff\xd8\xff\xe0 not a picture").decode()
        with mock.patch.object(webapp.urllib.request, "urlopen", side_effect=AssertionError("nothing may be sent")):
            job = self.failed_analysis(self.signed_in(email("operator")), [{"name": "booth-front.jpg", "data_url": unreadable}])
        self.assertEqual(job["error_code"], "FILE_UNREADABLE")
        self.assertIn("We could not read booth-front.jpg.", job["errors"][0])
        self.assertEqual(self.record_for(job["error_reference"], "draft_failed")["staff_email"], email("operator"))
        self.assertNotIn("booth-front", self.log_text())

    # Each way the page asks the server something, given the server's refusal; returns what it then posts to /api/log.
    PAGE_LOGS = r"""
const posted = [];
const answer = (url, options) => {
  if (url === "/api/log") { posted.push(JSON.parse(options.body)); return Promise.resolve({ ok: true }); }
  return Promise.resolve({ ok: false, status: input.status, json: async () => structuredClone(input.answer), headers: { get: () => "" } });
};
const names = [...HELPERS, "logClientEvent", "postJson", "fetchAnswer", "getJson", "fetchFile", "heldBecause", "quoteSessionSaveFailureFrom", "quoteSessionSaveFailureCode",
  "safeQuoteSessionErrorReference", "quoteSessionDraftSynchronizationFailureMessage"];
const page = load(["ERROR_CODES", "GENERIC_FAILURE_MESSAGE", "SERVER_ANSWER_LIMIT_MS"], names, {
  state: {}, fetch: answer, fetchPostJsonResponse: answer, jsonFromResponse: (response) => response.json(), QUOTE_COMMERCIAL_REVIEW_REASONS: new Set(),
  adoptServerQuoteCommercialReview: async () => {}, serverQuoteCommercialReviewFromResponse: () => null, recoverFromAuthenticationResponse: async () => false,
}, `{ ${names.join(", ")} }`);
(async () => {
  const result = {};
  for (const [way, ask] of Object.entries({
    save: () => page.postJson("/api/quote-sessions", {}, { persistSession: false }), post: () => page.postJson("/api/draft", {}),
    read: () => page.getJson("/api/jobs/job-1", { persistSession: false }), get: () => page.getJson("/api/jobs/job-1"),
    file: () => page.fetchFile("/api/settings/profiles/one/export.json", "one.json"),
  })) { posted.length = 0; await ask(); result[way] = [...posted]; }
  console.log(JSON.stringify(result));
})();
"""

    def test_the_page_logs_an_unreadable_pictures_code_and_never_its_name(self):
        headers = self.signed_in()

        def refused_save(picture):
            save = {"draft_files": [{"name": "Acme-Secret-Booth.png", "data_url": "data:image/png;base64," + base64.b64encode(picture).decode(),
                                     "session_file_key": "r", "file_role": "reference"}], "notes": "n" * 20_000}
            with mock.patch.object(webapp, "MAX_REQUEST_BYTES", 16_384):
                status, _, body = self.site.http("POST", "/api/quote-sessions", headers, json.dumps(save))
            self.assertEqual(status, 413, body)
            return json.loads(body)

        def page_logs(answer):
            with mock.patch.dict(os.environ, self.own_environment):
                return run_page(self, self.PAGE_LOGS, {"status": 413, "answer": answer}).items()

        unreadable = refused_save(b"a text file renamed to a picture")
        self.assertIn("We could not read Acme-Secret-Booth.png.", unreadable["limit_message"])
        for way, posts in page_logs(unreadable):
            with self.subTest(way):
                self.assertEqual(len(posts), 1)
                self.assertEqual(posts[0]["details"]["errors"], ["FILE_UNREADABLE"])
                before = len(self.records())
                self.assertEqual(self.site.http("POST", "/api/log", headers, json.dumps(posts[0]))[0], 200)
                self.assertEqual([record["details"]["errors"] for record in self.records()[before:]], [["FILE_UNREADABLE"]])
        self.assertNotIn("Acme-Secret", self.log_text())
        # The server's fixed texts name no file and are still logged in full.
        too_large = refused_save(compressible_png(8000, 5001))
        self.assertEqual(too_large["limit_message"], webapp.REFERENCE_IMAGE_DIMENSION_MESSAGE)
        for way, posts in page_logs(too_large):
            with self.subTest(way):
                self.assertIn(webapp.REFERENCE_IMAGE_DIMENSION_MESSAGE, " ".join(posts[0]["details"]["errors"]))


if __name__ == "__main__":
    unittest.main()
