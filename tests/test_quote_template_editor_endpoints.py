"""Server routes behind the Quote Templates editor, over real loopback HTTP; all identities and data are fake."""
import copy
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
import io
import zipfile
from unittest import mock

from scripts import quote_template
from tests import test_internal_password_auth_webapp as auth_http
from tests import test_quote_template_permissions as permissions_test
from webapp import server as s

# The password-login host stubs the log writer and empties the environment; these are the real ones.
WRITE_LOCAL_LOG = s.write_local_log
WINDOWS_PROCESS_ENV = {name: os.environ[name] for name in ("SystemRoot", "ComSpec", "PATHEXT") if name in os.environ}


def definition(name):
    template = copy.deepcopy(quote_template.load_standard_quote_template())
    template["name"] = name
    return template


def reset_rate_limits():
    with s.RATE_LIMIT_LOCK:
        s.RATE_LIMIT_BUCKETS.clear()
        overflow = getattr(s, "RATE_LIMIT_OVERFLOW_BUCKETS", None)
        if overflow is not None:
            overflow.clear()
        if hasattr(s, "RATE_LIMIT_LAST_PRUNE_AT"):
            s.RATE_LIMIT_LAST_PRUNE_AT = 0.0


class QuoteTemplateEditorEndpointsTest(permissions_test.QuoteTemplatePermissionsTest):
    """Reuses the permissions test's sqlite + password-login host; its own tests are not re-run here."""

    test_route_permission_table = None
    test_staff_cannot_list_templates_and_bad_requests_are_refused = None
    test_refused_saves_say_why_without_internals = None
    test_hostile_tag_bodies_are_refused_and_write_nothing = None
    test_a_profile_save_cannot_set_a_template = None

    def setUp(self):
        super().setUp()
        reset_rate_limits()
        self.addCleanup(reset_rate_limits)

    def raw(self, headers, method, route, body=None):
        return self.host.http(method, route, headers, json.dumps(body) if body is not None else None)

    def temp_dir(self):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        return Path(folder)

    def own_log_root(self):
        """Server logs of this test only, so a returned reference can be looked up in them."""
        root = self.temp_dir()
        for patcher in (mock.patch.object(s, "configured_log_root", return_value=root),
                        mock.patch.object(s, "write_local_log", WRITE_LOCAL_LOG)):
            patcher.start()
            self.addCleanup(patcher.stop)
        return root

    def own_tmp_root(self):
        root = self.temp_dir()
        patcher = mock.patch.object(s, "configured_tmp_root", return_value=root)
        patcher.start()
        self.addCleanup(patcher.stop)
        return root

    def logged(self, root, reference):
        """The one server log entry that holds the reference the browser was given."""
        self.assertRegex(reference, r"^ERR-[0-9A-F]{8}$")
        records = [json.loads(line) for path in root.rglob("*.jsonl")
                   for line in path.read_text(encoding="utf-8").splitlines()]
        matches = [record for record in records if record["details"].get("error_reference") == reference]
        self.assertEqual(len(matches), 1, f"{reference} is not in the server log")
        return matches[0]

    def converter(self, body):
        """A folder to use as the whole PATH, holding a `soffice` that runs `body`; None for no converter at all.

        The preview child finds its PDF converter on PATH, so the real child process and the real conversion
        code run; only LibreOffice itself is replaced.
        """
        if os.name == "nt":
            installed = [path for path in (r"C:\Program Files\LibreOffice\program\soffice.exe",
                                           r"C:\Program Files (x86)\LibreOffice\program\soffice.exe") if Path(path).exists()]
            if installed:
                self.skipTest("This Windows machine has LibreOffice at a fixed path; CI (Linux) runs this test.")
        folder = self.temp_dir()
        if body is not None:
            script = folder / "fake_converter.py"
            script.write_text("import pathlib, sys\nout = pathlib.Path(sys.argv[sys.argv.index('--outdir') + 1])\n"
                              "pdf = out / (pathlib.Path(sys.argv[-1]).stem + '.pdf')\n" + body + "\n", encoding="utf-8")
            if os.name == "nt":
                (folder / "soffice.cmd").write_text(f'@"{sys.executable}" "{script}" %*\r\n', encoding="utf-8")
            else:
                launcher = folder / "soffice"
                launcher.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n', encoding="utf-8")
                launcher.chmod(0o755)
        return mock.patch.dict(os.environ, {**WINDOWS_PROCESS_ENV, "PATH": str(folder)})

    def test_preview_sends_the_sample_quote_as_a_download(self):
        admin = self.login(auth_http.email())
        draft = definition("Draft")
        status, headers, body = self.raw(admin, "POST", "/api/settings/quote-templates/preview",
                                         {"definition": draft, "format": "xlsx"})
        self.assertEqual(status, 200, body[:300])
        self.assertEqual(headers.get("Content-Type"), s.QUOTE_TEMPLATE_PREVIEW_TYPES["xlsx"])
        self.assertEqual(headers.get("Content-Disposition"), 'attachment; filename="quote-template-preview.xlsx"')
        with zipfile.ZipFile(io.BytesIO(body)) as workbook:
            sheet = workbook.read("xl/worksheets/sheet1.xml").decode()
            strings = workbook.read("xl/sharedStrings.xml").decode() if "xl/sharedStrings.xml" in workbook.namelist() else ""
        self.assertIn("Sample booth wall panels with printed graphics", sheet + strings)

    def test_preview_pdf_unavailable_and_failures_answer_plainly(self):
        admin = self.login(auth_http.email())
        route = "/api/settings/quote-templates/preview"
        with mock.patch.object(s, "render_quote_template_preview", side_effect=s.QuoteTemplatePreviewUnavailable()):
            status, body = self.call(admin, "POST", route, {"definition": definition("Draft"), "format": "pdf"})
        self.assertEqual((status, body["errors"]),
                         (503, ["PDF preview is not available on this server right now. Use Preview Excel instead."]))
        with mock.patch.object(s, "render_quote_template_preview", return_value=b"%PDF-1.4 synthetic"):
            status, headers, raw = self.raw(admin, "POST", route, {"definition": definition("Draft"), "format": "pdf"})
        self.assertEqual((status, raw), (200, b"%PDF-1.4 synthetic"))
        with mock.patch.object(s, "render_quote_template_preview", side_effect=RuntimeError("synthetic crash /tmp/x")):
            status, body = self.call(admin, "POST", route, {"definition": definition("Draft"), "format": "xlsx"})
        self.assertEqual(status, 500)
        self.assertRegex(body.get("error_reference", ""), r"^ERR-[0-9A-F]{8}$")
        self.assertNotIn("synthetic crash", json.dumps(body))
        # The last three would leave the preview folder or add a header if the format were used as text.
        steering = ("/../../../other.xlsx", "xlsx/../../../other", 'xlsx"\r\nX-Synthetic: 1')
        for bad in ("docx", "", 7, None, [], ["xlsx"], {"xlsx": 1}, *steering):
            reset_rate_limits()  # more checks than the 6-a-minute preview limit allows
            with self.subTest(format=bad), mock.patch.object(s, "render_quote_template_preview") as render:
                status, body = self.call(admin, "POST", route, {"definition": definition("Draft"), "format": bad})
                self.assertEqual(status, 400, body)
                render.assert_not_called()
        for bad in steering:
            with self.subTest(renderer=bad), mock.patch.object(s.subprocess, "run") as child:
                self.assertRaises(ValueError, s.render_quote_template_preview, definition("Draft"), bad)
                child.assert_not_called()
        # A broken draft is refused before anything renders, with the reader's own words.
        broken = definition("Draft")
        broken["blocks"] = []
        with mock.patch.object(s, "render_quote_template_preview") as render:
            status, body = self.call(admin, "POST", route, {"definition": broken, "format": "xlsx"})
        self.assertEqual(status, 400, body)
        render.assert_not_called()

    def test_preview_pdf_comes_from_the_real_child_and_its_failures_are_logged(self):
        admin = self.login(auth_http.email())
        log_root, tmp_root = self.own_log_root(), self.own_tmp_root()
        route = "/api/settings/quote-templates/preview"
        request = {"definition": definition("Draft"), "format": "pdf"}

        with self.converter(None):
            status, body = self.call(admin, "POST", route, request)
        self.assertEqual((status, body["errors"]),
                         (503, ["PDF preview is not available on this server right now. Use Preview Excel instead."]))

        with self.converter("pdf.write_bytes(b'%PDF-1.4 synthetic converter')"):
            status, headers, raw = self.raw(admin, "POST", route, request)
        self.assertEqual((status, raw), (200, b"%PDF-1.4 synthetic converter"))
        self.assertEqual(headers.get("Content-Type"), "application/pdf")

        failures = (
            # (case, what the converter does)
            ("converter fails", "raise SystemExit(1)"),
            ("converter fails after writing half a file", "pdf.write_bytes(b'%PDF-1.4 half'); raise SystemExit(1)"),
            ("converter says it worked but wrote nothing", "pass"),
        )
        for case, converter in failures:
            with self.subTest(case=case):
                with self.converter(converter):
                    status, body = self.call(admin, "POST", route, request)
                self.assertEqual(status, 500, body)
                record = self.logged(log_root, body["error_reference"])
                self.assertEqual(record["event"], "quote_template_preview_failed")
                self.assertEqual(record["details"]["preview_format"], "pdf")
                self.assertEqual(record["details"]["exit_code"], 1)
        self.assertEqual(list(tmp_root.iterdir()), [], "preview folders are removed")

    def test_preview_child_that_is_too_slow_or_crashes_is_refused_and_logged(self):
        admin = self.login(auth_http.email())
        log_root, tmp_root = self.own_log_root(), self.own_tmp_root()
        route = "/api/settings/quote-templates/preview"
        request = {"definition": definition("Draft"), "format": "xlsx"}

        # The real child, with less time than a Python process needs to start.
        with mock.patch.object(s, "QUOTE_TEMPLATE_PREVIEW_TIMEOUT_SECONDS", 0.01):
            status, body = self.call(admin, "POST", route, request)
        self.assertEqual(status, 500, body)
        self.assertEqual(self.logged(log_root, body["error_reference"])["details"]["error_type"], "TimeoutExpired")

        # A child that leaves a file behind and then crashes: the file is never sent.
        crashing = self.temp_dir() / "crashing_preview.py"
        crashing.write_text(
            "import pathlib, sys\nout = pathlib.Path(sys.argv[sys.argv.index('--out') + 1])\nout.mkdir(parents=True)\n"
            "(out / 'quote-template-preview.xlsx').write_bytes(b'PK half a workbook')\n"
            "raise RuntimeError('synthetic secret detail')\n", encoding="utf-8")
        with mock.patch.object(s, "QUOTE_TEMPLATE_PREVIEW_PATH", crashing):
            status, body = self.call(admin, "POST", route, request)
        self.assertEqual(status, 500, body)
        record = self.logged(log_root, body["error_reference"])
        self.assertEqual((record["details"]["exit_code"], record["details"]["preview_format"]), (1, "xlsx"))
        self.assertNotIn("synthetic secret detail", json.dumps([record, body]))
        self.assertEqual(list(tmp_root.iterdir()), [], "preview folders are removed")

    def test_any_unexpected_failure_answers_with_a_reference_the_server_logged(self):
        admin = self.login(auth_http.email())
        saved = self.call(admin, "POST", "/api/settings/quote-templates", {"definition": definition("Saved")})[1]["template"]
        log_root = self.own_log_root()
        base = "/api/settings/quote-templates"
        # (store method that breaks, method, route, body)
        table = (
            ("list", "GET", base, None),
            ("get", "GET", f"{base}/{saved['id']}", None),
            ("create", "POST", base, {"definition": definition("New")}),
            ("update", "POST", f"{base}/{saved['id']}", {"definition": definition("New"), "save_number": 1}),
            ("set_default", "POST", f"{base}/default", {"template_id": saved["id"]}),
            ("delete", "DELETE", f"{base}/{saved['id']}?save_number=1", None),
        )
        for store_method, method, route, body in table:
            with self.subTest(route=f"{method} {route}"):
                with mock.patch.object(s.QuoteTemplateStore, store_method, side_effect=RuntimeError("synthetic crash /tmp/x")):
                    status, answer = self.call(admin, method, route, body)
                self.assertEqual(status, 500, answer)
                record = self.logged(log_root, answer["error_reference"])
                self.assertEqual(record["details"]["reason"], "quote_template_request_failed")
                self.assertNotIn("synthetic crash", json.dumps([record, answer]))
        # A database fault while a pricing reference is tagged: logged with the reference given, nothing written.
        self.seed_pack()
        before = self.pack_row()
        with mock.patch.object(s.QuoteTemplateStore, "_row", side_effect=RuntimeError("synthetic crash /tmp/x")):
            status, answer = self.call(admin, "POST", f"/api/settings/pricing-references/{permissions_test.REFERENCE_ID}/quote-template",
                                       {"source": "company", "quote_template_id": saved["id"]})
        self.assertEqual(status, 500, answer)
        record = self.logged(log_root, answer["error_reference"])
        self.assertEqual(record["details"]["reason"], "quote_template_request_failed")
        self.assertNotIn("synthetic crash", json.dumps([record, answer]))
        self.assertEqual(self.pack_row(), before)
        # The profile list no longer reads templates, so a template fault never stops the page loading.
        with mock.patch.object(s.QuoteTemplateStore, "_table_present", side_effect=RuntimeError("synthetic crash")):
            status, answer = self.call(admin, "GET", "/api/profiles")
        self.assertEqual(status, 200, answer)

    def test_preview_is_rate_limited_per_client_before_rendering(self):
        admin = self.login(auth_http.email())
        route = "/api/settings/quote-templates/preview"
        limit = s.POST_RATE_LIMITS[route]
        self.assertEqual(limit, 6)
        for attempt in range(limit):
            with self.subTest(attempt=attempt):
                self.assertEqual(self.call(admin, "POST", route, {"definition": definition("Draft")})[0], 200)
        with mock.patch.object(s, "render_quote_template_preview") as render:
            status, _ = self.call(admin, "POST", route, {"definition": definition("Draft"), "format": "pdf"})
        self.assertEqual(status, 429)
        render.assert_not_called()
        # Saving is counted separately, so a burst of previews never blocks the save.
        self.assertEqual(self.call(admin, "POST", "/api/settings/quote-templates",
                                   {"definition": definition("Saved after previews")})[0], 200)

    def test_operator_cannot_preview_and_admin_list_carries_layout_and_usage(self):
        admin, operator = self.login(auth_http.email()), self.login(auth_http.email("operator"))
        with mock.patch.object(s, "render_quote_template_preview") as render:
            status, _ = self.call(operator, "POST", "/api/settings/quote-templates/preview",
                                  {"definition": definition("Draft"), "format": "xlsx"})
        self.assertEqual(status, 403)
        render.assert_not_called()
        status, body = self.call(admin, "POST", "/api/settings/quote-templates", {"definition": definition("Blue")})
        blue = body["template"]
        inspection = self.inspection()
        # Usage counts pricing references: untagged ones, and one tagged with a template since deleted, follow the default.
        for reference_id, tag in (("synthetic-a", blue["id"]), ("synthetic-b", None), ("synthetic-c", "standard"),
                                  ("synthetic-d", "tpl-" + "d" * 32)):
            payload = {"id": reference_id, "items": []}
            if tag is not None:
                payload["quote_template_id"] = tag
            inspection._upsert_payload("sqag_pricing_references", "reference_id", reference_id, payload)
        # Profiles holding a choice from an earlier release count for nothing.
        saved = inspection.save_profile(s.normalize_profile_payload({"id": "synthetic-profile", "defaults": {}}))
        payload = inspection._read_payload("sqag_profiles", "profile_id", saved["id"])
        inspection._upsert_payload("sqag_profiles", "profile_id", saved["id"], {**payload, "quote_template_id": blue["id"]})
        listed = self.call(admin, "GET", "/api/settings/quote-templates")[1]
        by_name = {item["name"]: item for item in listed["templates"]}
        self.assertEqual((by_name["Standard"]["usage"], by_name["Blue"]["usage"]), (3, 1))
        self.assertEqual(by_name["Blue"]["definition"]["name"], "Blue")
        self.assertEqual(self.call(admin, "POST", "/api/settings/quote-templates/default", {"template_id": blue["id"]})[0], 200)
        by_name = {item["name"]: item for item in self.call(admin, "GET", "/api/settings/quote-templates")[1]["templates"]}
        self.assertEqual((by_name["Standard"]["usage"], by_name["Blue"]["usage"]), (1, 3))
        for item in listed["templates"]:
            self.assertNotIn("synthetic-a", json.dumps(item))
        self.assertEqual(self.call(operator, "GET", "/api/settings/quote-templates")[0], 403)

    def test_profile_list_carries_no_templates(self):
        admin, operator = self.login(auth_http.email()), self.login(auth_http.email("operator"))
        blue = self.call(admin, "POST", "/api/settings/quote-templates", {"definition": definition("Blue")})[1]["template"]
        self.call(admin, "POST", "/api/settings/quote-templates/default", {"template_id": blue["id"]})
        # The page loads this list every time; it reads no template at all.
        with mock.patch.object(s.QuoteTemplateStore, "_table_present", side_effect=AssertionError("templates were read")):
            for who in (admin, operator):
                status, body = self.call(who, "GET", "/api/profiles")
                self.assertEqual(status, 200, body)
                self.assertNotIn("quote_templates", body)
                self.assertNotIn("quote_template_id", json.dumps(body))
                self.assertNotIn("Blue", json.dumps(body))

    def test_profile_list_works_before_migration_013(self):
        """A database without the template table: the page loads; Settings says templates are unavailable."""
        admin, operator = self.login(auth_http.email()), self.login(auth_http.email("operator"))
        status, body = self.call(operator, "POST", "/api/settings/profiles", {
            "operation": "create", "id": "synthetic-own", "label": "Synthetic own", "defaults": {}})
        self.assertEqual(status, 200, body)
        storage = s.DatabaseSqagStorage(self.url, self.workspace, "admin", "inspection")
        with storage.connection() as connection:
            connection.execute("drop table sqag_quote_templates")
            connection.commit()
        for who in (admin, operator):
            status, listed = self.call(who, "GET", "/api/profiles")
            self.assertEqual(status, 200, listed)
            self.assertNotIn("quote_templates", listed)
        self.assertEqual([item["label"] for item in listed["company_profiles"]], ["Synthetic own"])
        # Settings says the same, with a reference the server logged.
        log_root = self.own_log_root()
        status, answer = self.call(admin, "GET", "/api/settings/quote-templates")
        self.assertEqual(status, 503, answer)
        self.assertEqual(self.logged(log_root, answer["error_reference"])["details"]["reason"], "quote_templates_not_migrated")

    def test_the_own_layout_choice_is_gone_and_its_old_marker_never_leaves_the_server(self):
        """Profile workbooks are retired (#167 S7a, INT-SQAG-202611260018): "own" is no longer a choice."""
        admin, operator = self.login(auth_http.email()), self.login(auth_http.email("operator"))
        blue = self.call(admin, "POST", "/api/settings/quote-templates", {"definition": definition("Blue")})[1]["template"]
        profiles = "/api/settings/profiles"
        inspection = s.DatabaseSqagStorage(self.url, self.workspace, "admin", "inspection")

        def stored(profile_id):
            return inspection._read_payload("sqag_profiles", "profile_id", profile_id)

        def listed(headers, profile_id):
            body = self.call(headers, "GET", "/api/profiles")[1]
            return next((item for item in body["company_profiles"] if item["id"] == profile_id), None)

        def create(headers, label, **legacy):
            status, body = self.call(headers, "POST", profiles, {"operation": "create", "id": "x", "label": label, "defaults": {}})
            self.assertEqual(status, 200, body)
            payload = stored(body["profile"]["id"])
            if legacy:  # as an earlier release stored it
                payload.pop("quote_template_id", None)
                payload.update(legacy.get("stored", {}))
                inspection._upsert_payload("sqag_profiles", "profile_id", payload["id"], payload)
            return {**body["profile"], "revision": payload["_revision"]}

        def choose(headers, profile_id, choice, revision):
            reset_rate_limits()  # more profile changes than one minute allows
            return self.call(headers, "POST", profiles, {
                "operation": "template", "id": profile_id, "quote_template_id": choice, "revision": revision})

        # A profile saved before templates existed lists no choice and no own-layout flag; no choice can be picked
        # at all, the retired "own" included, and nothing changes.
        own = create(operator, "Synthetic own", stored={})
        self.assertNotIn("quote_template_id", listed(operator, own["id"]))
        self.assertNotIn("own_layout", listed(operator, own["id"]))
        before = stored(own["id"])
        for choice in ("own", blue["id"], "standard"):
            with self.subTest(choice=choice):
                status, body = choose(operator, own["id"], choice, own["revision"])
                self.assertEqual((status, body["errors"]), (400, ["Invalid profile operation."]))
                self.assertEqual(stored(own["id"]), before)

        # A shared profile carrying the marker and template choice an earlier release stored: no answer ever
        # shows either, and a save drops the marker while the stored choice stays as it was.
        shared = create(admin, "Synthetic shared", stored={"_own_layout": True, "quote_template_id": blue["id"]})
        status, body = self.call(admin, "POST", profiles, {
            "operation": "access", "id": shared["id"], "revision": shared["revision"],
            "access": {"version": 1, "owner_user_id": None, "visibility": "shared"}})
        self.assertEqual(status, 200, body)
        self.assertIs(stored(shared["id"])["_own_layout"], True)
        self.assertNotIn("_own_layout", listed(admin, shared["id"]))
        self.assertNotIn("own_layout", listed(operator, shared["id"]))
        self.assertNotIn("_own_layout", inspection.profile_detail(shared["id"], source="company"))
        access = {"version": 1, "owner_user_id": None, "visibility": "shared"}
        for label, method, route, body in (
            ("list", "GET", profiles, None),
            ("export", "GET", f"{profiles}/{shared['id']}/export.json", None),
            ("access", "POST", profiles, {"operation": "access", "access": access}),
            ("update", "POST", profiles, {"operation": "update", "label": "Synthetic shared", "defaults": {}}),
        ):
            with self.subTest(answer=label):
                reset_rate_limits()
                now = stored(shared["id"])["_revision"]
                status, _, raw = self.raw(admin, method, route, {"id": shared["id"], "revision": now, **body} if body else None)
                answer = raw.decode("utf-8") if isinstance(raw, bytes) else raw
                self.assertEqual(status, 200, answer)
                self.assertIn(shared["id"], answer)
                self.assertNotIn("_own_layout", answer)
                self.assertNotIn("own_layout", answer)
                self.assertNotIn("quote_template_id", answer)
        self.assertNotIn("_own_layout", stored(shared["id"]))
        self.assertEqual(stored(shared["id"])["quote_template_id"], blue["id"])
        self.assertEqual(choose(operator, shared["id"], "own", stored(shared["id"])["_revision"])[0], 400)

        # A save cannot bring the marker along, and a template choice in it is dropped.
        fresh = create(operator, "Synthetic fresh")
        self.assertNotIn("quote_template_id", stored(fresh["id"]))
        status, body = self.call(operator, "POST", profiles, {
            "operation": "update", "id": fresh["id"], "label": "x", "defaults": {}, "revision": fresh["revision"],
            "_own_layout": True})
        self.assertEqual(status, 400, body)
        self.assertEqual(stored(fresh["id"])["_revision"], fresh["revision"])
        reset_rate_limits()
        status, body = self.call(operator, "POST", profiles, {
            "operation": "update", "id": fresh["id"], "label": "x", "defaults": {}, "revision": fresh["revision"],
            "quote_template_id": "own"})
        self.assertEqual(status, 200, body)
        self.assertNotIn("quote_template_id", stored(fresh["id"]))


if __name__ == "__main__":
    unittest.main()
