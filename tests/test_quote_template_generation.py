"""Which template lays out a quote, what the run records, and that old quotes never change."""
import contextlib
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import zipfile

from scripts import quote_template
from tests import test_webapp as tw
from webapp import server as s


ROOT = Path(__file__).resolve().parents[1]
# What a Windows child process needs when a test replaces the whole environment.
WINDOWS_PROCESS_ENV = {name: os.environ[name] for name in ("SystemRoot", "ComSpec", "PATHEXT") if name in os.environ}


def definition(name, *, total_label=None):
    template = copy.deepcopy(quote_template.load_standard_quote_template())
    template["name"] = name
    if total_label is not None:
        template["labels"]["total"] = total_label
    return template


def members(path):
    with zipfile.ZipFile(path) as archive:
        return {name: hashlib.sha256(archive.read(name)).hexdigest() for name in sorted(archive.namelist())}


def sheet_text(path):
    with zipfile.ZipFile(path) as archive:
        return "".join(archive.read(name).decode("utf-8") for name in archive.namelist()
                       if name.startswith("xl/worksheets/sheet") or name == "xl/sharedStrings.xml")


class QuoteTemplateEvidenceCompactionTest(unittest.TestCase):
    def test_an_oversized_run_record_compacts_the_template_definition_before_the_brief(self):
        standard = quote_template.load_standard_quote_template()
        record = {"id": "tpl-" + "a" * 32, "name": "Standard copy", "save_number": 3, "builtin": False,
                  "sha256": quote_template.quote_template_fingerprint(standard), "note": ""}
        definition_size, definition_sha = s.forensic_json_fingerprint(standard)

        def manifest(padding):
            return {"generation_schema_version": 1, "job_id": "job-template-compaction",
                    "quote_template": {**record, "definition": copy.deepcopy(standard)},
                    "normalized_brief": {"notes": "synthetic " + "x" * padding},
                    "approved_basis": [], "output_rows": [], "artifacts": [], "artifacts_durable": False}

        # Size the brief so the record is over the limit by half the definition: compacting the definition
        # alone must bring it under, and nothing after it in the order may be touched.
        limit = s.GENERATION_MANIFEST_COPIES_BYTES - s.FORENSIC_MANIFEST_ENVELOPE_RESERVE_BYTES
        base_size, _ = s.forensic_json_fingerprint(manifest(0))
        oversized = manifest(limit - base_size + definition_size // 2)
        self.assertGreater(s.forensic_json_fingerprint(oversized)[0], limit)
        compacted = s.compact_generation_canonical_manifest(oversized)
        self.assertEqual(compacted["evidence_compaction"]["compacted_fields"], ["quote_template.definition"])
        summary = compacted["quote_template"]["definition"]
        self.assertTrue(summary["snapshot_compacted"])
        self.assertEqual((summary["canonical_size_bytes"], summary["canonical_sha256"]), (definition_size, definition_sha))
        self.assertEqual({key: value for key, value in compacted["quote_template"].items() if key != "definition"}, record)
        self.assertEqual(compacted["normalized_brief"], oversized["normalized_brief"])


class QuoteTemplateGenerationTest(unittest.TestCase):
    """Real generator runs through the web job path; the quote's pricing reference is the fixture's local pack,
    which has no tag, so these quotes use the workspace default. Tagged company packs: DatabaseProfileTemplateTest."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory(dir=str(tw.test_temp_root()))
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        url = "sqlite:///" + (self.root / "templates.sqlite3").as_posix()
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(mock.patch.dict(os.environ, tw.isolated_env(
            SQAG_DISABLE_DOTENV="1", QUOTE_DATA_ROOT=str(self.root / "data")), clear=True))
        # The synthetic fixture profile and pricing reference the web tests use; no company data.
        empty_bundled = self.root / "empty-bundled-pricing"
        empty_bundled.mkdir()
        fixture_pricing_root = stack.enter_context(tw.local_pricing_fixture_root())
        for name, value in (
            ("DEFAULT_PROFILE_ID", "synthetic-exhibition-fixture-template"),
            ("DEFAULT_PRICING_REFERENCE_ID", "synthetic-exhibition-fixture-pricing"),
            ("BUNDLED_DEFAULT_PROFILE_ID", "synthetic-exhibition-fixture-template"),
            ("BUNDLED_DEFAULT_PRICING_REFERENCE_ID", "synthetic-exhibition-fixture-pricing"),
        ):
            stack.enter_context(mock.patch.object(s, name, value))
        stack.enter_context(mock.patch.object(s, "profiles_root", return_value=tw.QUOTE_GENERATOR_FIXTURE_ROOT / "profiles"))
        stack.enter_context(mock.patch.object(s, "pricing_references_root", return_value=fixture_pricing_root))
        stack.enter_context(mock.patch.object(s, "bundled_pricing_references_root", return_value=empty_bundled))
        s.apply_sqag_storage_migrations(url)
        self.storage = s.DatabaseSqagStorage(url, "workspace-synthetic", "admin", "admin-user")
        self.store = s.QuoteTemplateStore(self.storage)
        stack.enter_context(mock.patch.object(s, "database_profile_storage_for_auth_session", return_value=self.storage))
        self.finish = stack.enter_context(mock.patch.object(
            s, "finish_generation_forensics", wraps=s.finish_generation_forensics))
        self.commands = []
        real_run = s.subprocess.run

        def run(command, **kwargs):
            self.commands.append(list(command))
            return real_run(command, **kwargs)

        stack.enter_context(mock.patch.object(s.subprocess, "run", side_effect=run))

    def generate(self):
        payload = tw.valid_payload()
        payload["line_items"] = [{
            "section": "Synthetic Floors", "quantity": 12, "unit": "sqm",
            "description": "sqm synthetic carpet tile",
            "pricing_keyword": "synthetic-floors-synthetic-carpet-tile",
            "source_basis_line_id": "template-carpet",
        }]
        tw.with_server_analysis_seal(payload)
        result = s.run_quote_job(payload, output_root=self.root / "out", tmp_root=self.root / "tmp")
        self.assertEqual(result["status"], "completed", result)
        manifest = self.finish.call_args.kwargs["canonical_manifest"]
        return result, Path(result["output_dir"]) / "quotation.xlsx", manifest, self.commands[-1]

    def test_a_quote_without_a_tagged_pack_exports_with_the_workspace_default_template(self):
        """Profile workbooks are retired (#167 S7a): the fixture profile's own workbook differs from the bundled
        one, and its quote still comes out exactly as the Standard template lays it out."""
        profile_layout = tw.QUOTE_GENERATOR_FIXTURE_ROOT / "profiles" / "synthetic-exhibition-fixture-template" / "quotation-layout.xlsx"
        self.assertNotEqual(members(profile_layout), members(s.DEFAULT_QUOTE_LAYOUT_TEMPLATE_PATH))
        result, xlsx, manifest, command = self.generate()
        self.assertEqual(Path(command[command.index("--layout-template") + 1]), s.DEFAULT_QUOTE_LAYOUT_TEMPLATE_PATH)
        template_path = Path(command[command.index("--quote-template") + 1])
        standard = quote_template.load_standard_quote_template()
        self.assertEqual(json.loads(template_path.read_text(encoding="utf-8")), standard)
        expected = {"id": "standard", "name": "Standard", "save_number": 0, "builtin": True,
                    "sha256": quote_template.quote_template_fingerprint(standard), "source": "workspace_default", "note": ""}
        self.assertEqual(result["quote_template"], expected)
        self.assertEqual(manifest["quote_template"], {**expected, "definition": standard})
        # The same brief and template through the plain generator gives the same workbook, member for member,
        # whichever workbook --layout-template names.
        for name, layout in (("bundled", s.DEFAULT_QUOTE_LAYOUT_TEMPLATE_PATH), ("profile", profile_layout)):
            with self.subTest(layout=name):
                direct = self.root / f"direct-{name}"
                cli = [sys.executable, str(ROOT / "scripts" / "generate_quote.py"), *command[2:]]
                cli[cli.index("--out") + 1] = str(direct)
                cli[cli.index("--layout-template") + 1] = str(layout)
                completed = subprocess.run(cli, capture_output=True, text=True, cwd=str(ROOT))
                self.assertEqual(completed.returncode, 0, completed.stderr)
                self.assertEqual(members(xlsx), members(direct / "quotation.xlsx"))
        # A saved workspace default lays out the next quote.
        saved = self.store.create(definition("Workspace look", total_label="Workspace sum"))
        self.store.set_default(saved["id"])
        result, xlsx, _, _ = self.generate()
        self.assertEqual(result["quote_template"]["id"], saved["id"])
        self.assertIn("Workspace sum", sheet_text(xlsx))

    def test_saved_template_lays_out_the_quote_and_is_recorded_in_full(self):
        saved = self.store.create(definition("Wide columns", total_label="Grand sum (sqm)"))
        self.store.set_default(saved["id"])
        result, xlsx, manifest, command = self.generate()
        template_path = Path(command[command.index("--quote-template") + 1])
        self.assertEqual(json.loads(template_path.read_text(encoding="utf-8")), saved["definition"])
        self.assertIn("Grand sum (sqm)", sheet_text(xlsx))
        self.assertNotIn("m2", sheet_text(xlsx))
        expected = {"id": saved["id"], "name": "Wide columns", "save_number": 1, "builtin": False,
                    "sha256": saved["fingerprint"], "source": "workspace_default", "note": ""}
        self.assertEqual(result["quote_template"], expected)
        self.assertEqual(manifest["quote_template"], {**expected, "definition": saved["definition"]})

    def download(self, result):
        url = next(item["url"] for item in result["files"] if item["name"] == "quotation.xlsx")
        with mock.patch.object(s, "configured_output_root", return_value=self.root / "out"), \
                tw.LocalRunnerServer() as runner:
            return tw.local_http_get_bytes(runner, url)

    def test_editing_or_deleting_the_template_never_changes_an_old_quote(self):
        saved = self.store.create(definition("Original", total_label="Original sum"))
        self.store.set_default(saved["id"])
        first, xlsx, manifest, _ = self.generate()
        before, recorded = xlsx.read_bytes(), copy.deepcopy(manifest["quote_template"])
        self.assertEqual(self.download(first), (200, before))
        edited = self.store.update(saved["id"], definition("Edited", total_label="Edited sum"), 1)
        self.assertEqual(xlsx.read_bytes(), before)
        self.assertEqual(self.download(first), (200, before))
        _, second_xlsx, second_manifest, _ = self.generate()
        self.assertIn("Edited sum", sheet_text(second_xlsx))
        self.assertEqual(second_manifest["quote_template"]["save_number"], 2)
        self.store.delete(saved["id"], edited["save_number"])
        self.assertEqual(xlsx.read_bytes(), before)
        self.assertEqual(self.download(first), (200, before))
        self.assertEqual(recorded["definition"]["name"], "Original")
        # Deleting the workspace default makes Standard the default again (a deleted tag's note: the database tests).
        result, third_xlsx, third_manifest, _ = self.generate()
        self.assertEqual((result["quote_template"]["id"], result["quote_template"]["note"]), ("standard", ""))
        self.assertEqual(third_manifest["quote_template"]["id"], "standard")
        self.assertNotIn("Edited sum", sheet_text(third_xlsx))

    def test_formula_like_template_text_stays_plain_text(self):
        saved = self.store.create(definition("Guarded", total_label="=SUM(A1:A9)"))
        self.store.set_default(saved["id"])
        _, xlsx, _, _ = self.generate()
        text = sheet_text(xlsx)
        self.assertNotIn("SUM(A1:A9)</f>", text)
        self.assertIn("SUM(A1:A9)", text)


class DatabaseProfileTemplateTest(unittest.TestCase):
    """The rehearsal and live path: the profile and the company pricing reference with its tag come from the database.

    The generator subprocess is stubbed as in the web suite's database generation tests, so these
    check which template the job passes and records; QuoteTemplateGenerationTest covers the workbook.
    """

    platform_consume_payload = tw.WebappServerTest.platform_consume_payload
    platform_auth_session = tw.WebappServerTest.platform_auth_session

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        url = f"sqlite:///{(self.root / 'sqag.sqlite3').as_posix()}"
        env = {"SQAG_STORAGE_MODE": "database", "SQAG_ARTIFACT_STORAGE_MODE": "database", "SQAG_DATABASE_URL": url,
               "QUOTE_DATA_ROOT": str(self.root / "data"), "QUOTE_OUTPUT_ROOT": str(self.root / "output"),
               "QUOTE_TMP_ROOT": str(self.root / "tmp"), "QUOTE_LOG_ROOT": str(self.root / "logs")}
        patcher = mock.patch.dict(os.environ, env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        s.apply_sqag_storage_migrations(url)
        self.session = self.platform_auth_session("workspace-template-profiles")
        self.storage = s.app_storage_for_auth_session(self.session)
        self.storage.save_pricing_reference(tw.workspace_pricing_reference("workspace-pricing"))
        self.store = s.QuoteTemplateStore(self.storage)

    def stored(self, profile_id):
        return self.storage._read_payload("sqag_profiles", "profile_id", profile_id)

    def generate(self, profile_id):
        payload = tw.payload_with_workspace_pricing("workspace-pricing")
        payload["profile_id"] = profile_id
        for key in ("company", "tax", "quote_text", "signature", "rich_text"):
            payload.pop(key, None)
        captured = {}

        def run(command, **kwargs):
            tw.write_generator_diagnostic_fixture(command)
            captured["command"] = list(command)
            if "--quote-template" in command:
                path = Path(command[command.index("--quote-template") + 1])
                captured["template"] = json.loads(path.read_text(encoding="utf-8"))
            return s.subprocess.CompletedProcess(args=[], returncode=0, stdout="Wrote quotation.xlsx\n", stderr="")

        with mock.patch.object(s.subprocess, "run", side_effect=run):
            result = s.run_quote_job(payload, output_root=self.root / "out", tmp_root=self.root / "tmp",
                                     auth_session=self.session)
        self.assertEqual(result["status"], "completed", result)
        return result, captured

    def pin_profile(self, profile_id, choice):
        """A profile holding a template choice, as releases before S7b stored it."""
        payload = self.stored(profile_id)
        self.storage._upsert_payload("sqag_profiles", "profile_id", profile_id, {**payload, "quote_template_id": choice})

    def test_the_pricing_reference_tag_chooses_the_template_and_a_deleted_one_falls_back(self):
        saved = self.store.create(definition("Tagged look", total_label="Tagged total"))
        other = self.store.create(definition("Pinned look", total_label="Pinned total"))
        fallback = self.store.create(definition("Workspace look"))
        self.store.set_default(fallback["id"])
        self.storage.save_profile(tw.workspace_profile_with_layout("pinned-profile"))
        self.pin_profile("pinned-profile", other["id"])
        self.storage.set_pricing_reference_quote_template("workspace-pricing", saved["id"])
        result, captured = self.generate("pinned-profile")
        # The profile pinned to another template changes nothing: the pack's tag decides.
        self.assertEqual(captured["template"], saved["definition"])
        self.assertEqual({key: result["quote_template"][key] for key in ("id", "name", "save_number", "source", "note")},
                         {"id": saved["id"], "name": "Tagged look", "save_number": 1, "source": "pricing_reference", "note": ""})

        # A profile save, with or without a choice in it, leaves both the pin and the tag alone.
        update = {**tw.workspace_profile_with_layout("pinned-profile"), "label": "Pinned renamed", "quote_template_id": "standard"}
        self.storage.save_profile(s.normalize_profile_payload(update), operation="update",
                                  revision=self.stored("pinned-profile")["_revision"])
        self.assertEqual((self.stored("pinned-profile")["label"], self.stored("pinned-profile")["quote_template_id"]),
                         ("Pinned renamed", other["id"]))
        self.assertEqual(self.generate("pinned-profile")[1]["template"]["name"], "Tagged look")

        # "standard" pins the built-in template even with a saved workspace default.
        self.storage.set_pricing_reference_quote_template("workspace-pricing", "standard")
        result, captured = self.generate("pinned-profile")
        self.assertEqual((result["quote_template"]["id"], result["quote_template"]["source"]), ("standard", "pricing_reference"))

        # After the tagged template is deleted, quotes use the workspace default and say why.
        self.storage.set_pricing_reference_quote_template("workspace-pricing", saved["id"])
        self.store.delete(saved["id"], 1)
        result, captured = self.generate("pinned-profile")
        self.assertEqual((result["quote_template"]["id"], result["quote_template"]["source"], result["quote_template"]["note"]),
                         (fallback["id"], "workspace_default", s.QUOTE_TEMPLATE_DELETED_NOTE))
        self.assertEqual(captured["template"], fallback["definition"])

        # "default" removes the tag: the workspace default, no note.
        self.storage.set_pricing_reference_quote_template("workspace-pricing", "default")
        result, _ = self.generate("pinned-profile")
        self.assertEqual((result["quote_template"]["id"], result["quote_template"]["source"], result["quote_template"]["note"]),
                         (fallback["id"], "workspace_default", ""))

    def generate_for_real(self, profile_id):
        """The real generator on a stored profile; returns the workbook and the PDF made from it.

        The generator finds its PDF converter on PATH. Here it is a small program whose "PDF" lists the
        workbook parts it was given, so two PDFs are equal exactly when they were made from equal workbooks.
        """
        tools = self.root / "tools"
        if not tools.is_dir():
            tools.mkdir()
            script = tools / "fake_converter.py"
            script.write_text(
                "import hashlib, pathlib, sys, zipfile\n"
                "source = pathlib.Path(sys.argv[-1]); out = pathlib.Path(sys.argv[sys.argv.index('--outdir') + 1])\n"
                "book = zipfile.ZipFile(source)\n"
                "parts = [name + ' ' + hashlib.sha256(book.read(name)).hexdigest() for name in sorted(book.namelist())]\n"
                "(out / (source.stem + '.pdf')).write_bytes(b'%PDF-1.4\\n' + '\\n'.join(parts).encode() + b'\\n%%EOF\\n')\n",
                encoding="utf-8")
            if os.name == "nt":
                (tools / "soffice.cmd").write_text(f'@"{sys.executable}" "{script}" %*\r\n', encoding="utf-8")
            else:
                launcher = tools / "soffice"
                launcher.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n', encoding="utf-8")
                launcher.chmod(0o755)
        payload = tw.payload_with_workspace_pricing("workspace-pricing")
        payload["profile_id"] = profile_id
        for key in ("company", "tax", "quote_text", "signature", "rich_text"):
            payload.pop(key, None)
        payload["line_items"] = [{
            "section": "Graphics", "quantity": 3, "unit": "sqm", "description": "Workspace printed graphics",
            "pricing_keyword": "workspace-row", "source_basis_line_id": "template-row",
        }]
        tw.with_server_analysis_seal(payload, self.session)
        shutil.rmtree(self.root / "out", ignore_errors=True)
        with mock.patch.dict(os.environ, {**WINDOWS_PROCESS_ENV, "PATH": str(tools)}):
            result = s.run_quote_job(payload, output_root=self.root / "out", tmp_root=self.root / "tmp",
                                     auth_session=self.session, pdf_mode="workbook")
        self.assertEqual(result["status"], "completed", result)
        output = Path(result["output_dir"])
        return result, members(output / "quotation.xlsx"), (output / "quotation.pdf").read_bytes()

    def test_a_tagged_pack_gives_its_template_workbook_member_for_member(self):
        """The real generator: a pack tagged to a template gives the same workbook and PDF as that template
        being the workspace default, and a profile pinned to another template changes nothing."""
        tagged = self.store.create(definition("Tagged look", total_label="Tagged total"))
        pinned = self.store.create(definition("Pinned look", total_label="Pinned total"))
        self.storage.save_profile(tw.workspace_profile_with_layout("real-profile"))
        self.storage.set_pricing_reference_quote_template("workspace-pricing", tagged["id"])
        by_tag, tag_book, tag_pdf = self.generate_for_real("real-profile")
        self.assertEqual((by_tag["quote_template"]["id"], by_tag["quote_template"]["source"]), (tagged["id"], "pricing_reference"))
        self.pin_profile("real-profile", pinned["id"])
        _, pinned_book, pinned_pdf = self.generate_for_real("real-profile")
        self.assertEqual((pinned_book, pinned_pdf), (tag_book, tag_pdf))
        self.storage.set_pricing_reference_quote_template("workspace-pricing", "default")
        untagged, standard_book, _ = self.generate_for_real("real-profile")
        self.assertEqual((untagged["quote_template"]["id"], untagged["quote_template"]["source"]), ("standard", "workspace_default"))
        self.assertNotEqual(standard_book, tag_book)
        self.store.set_default(tagged["id"])
        by_default, default_book, default_pdf = self.generate_for_real("real-profile")
        self.assertEqual((by_default["quote_template"]["id"], by_default["quote_template"]["source"]),
                         (tagged["id"], "workspace_default"))
        self.assertEqual((default_book, default_pdf), (tag_book, tag_pdf))

    def legacy_profile(self, profile_id, **stored):
        """A profile as releases before templates saved it: its own layout workbook and no template choice."""
        self.storage.save_profile(tw.workspace_profile_with_layout(profile_id))
        payload = self.stored(profile_id)
        payload.pop("quote_template_id", None)
        payload.update(stored)
        self.storage._upsert_payload("sqag_profiles", "profile_id", profile_id, payload)
        self.assertIsNotNone(self.storage.profile_layout_artifact(profile_id))

    def test_a_former_own_layout_profile_exports_with_the_default_template(self):
        """Profile workbooks are retired everywhere (#167 S7a, INT-SQAG-202611260018): a quote of a profile
        that used its own workbook comes out in the workspace default template, Excel and PDF alike."""
        self.legacy_profile("former-own-profile")
        fresh = tw.workspace_profile_with_layout("default-profile")
        for key in ("_pack_assets", "pack", "profile_pack"):
            fresh.pop(key, None)
        self.storage.save_profile(fresh)
        self.assertNotIn("quote_template_id", self.stored("default-profile"))
        former, former_book, former_pdf = self.generate_for_real("former-own-profile")
        following, following_book, following_pdf = self.generate_for_real("default-profile")
        self.assertEqual((former["quote_template"]["id"], former["quote_template"]["note"]), ("standard", ""))
        self.assertEqual(following["quote_template"]["id"], "standard")
        self.assertEqual(former_book, following_book)
        self.assertEqual(former_pdf, following_pdf)
        self.assertTrue(former_pdf.startswith(b"%PDF-1.4"))

        saved = self.store.create(definition("Linked look", total_label="Linked total"))
        self.store.set_default(saved["id"])
        moved, moved_book, moved_pdf = self.generate_for_real("former-own-profile")
        self.assertEqual(moved["quote_template"]["name"], "Linked look")
        self.assertNotEqual(moved_book, former_book)
        self.assertNotEqual(moved_pdf, former_pdf)
        # The stored workbook is kept, untouched (deleting stored workbooks is a separate owner-approved step).
        self.assertIsNotNone(self.storage.profile_layout_artifact("former-own-profile"))

    def test_the_same_pack_id_in_two_workspaces_keeps_its_own_tag(self):
        others = s.DatabaseSqagStorage(self.storage.database_url, "workspace-another", "admin", "another-admin")
        others.save_pricing_reference(tw.workspace_pricing_reference("workspace-pricing"))
        theirs = s.QuoteTemplateStore(others).create(definition("Theirs"))
        others.set_pricing_reference_quote_template("workspace-pricing", theirs["id"])
        before = others._read_payload("sqag_pricing_references", "reference_id", "workspace-pricing")
        self.storage.set_pricing_reference_quote_template("workspace-pricing", "standard")
        self.assertEqual(others._read_payload("sqag_pricing_references", "reference_id", "workspace-pricing"), before)
        self.assertEqual(self.storage.pricing_reference_quote_template_tag("workspace-pricing"), "standard")
        # Another workspace's template cannot be tagged here.
        with self.assertRaises(s.SqagStorageAccessError) as refused:
            self.storage.set_pricing_reference_quote_template("workspace-pricing", theirs["id"])
        self.assertEqual(refused.exception.reason, "template_not_found")

    def test_the_own_layout_choice_is_gone(self):
        """No profile says it has its own workbook, and a save drops the marker an earlier release stored."""
        self.legacy_profile("way-back-profile", _own_layout=True, quote_template_id="standard")
        detail = next(item for item in self.storage.list_company_profiles() if item["id"] == "way-back-profile")
        summary = next(item for item in self.storage.list_profiles() if item["id"] == "way-back-profile")
        for listed in (detail, summary):
            for key in ("own_layout", "_own_layout", "quote_template_id"):
                self.assertNotIn(key, listed)
        saved = self.storage.save_profile(tw.workspace_profile_with_layout("way-back-profile"), operation="update",
                                          revision=self.stored("way-back-profile")["_revision"])
        self.assertNotIn("own_layout", saved)
        self.assertNotIn("_own_layout", self.stored("way-back-profile"))
        self.assertEqual(self.stored("way-back-profile")["quote_template_id"], "standard")

    def test_profiles_with_their_own_workbook_use_templates_and_new_ones_follow_the_default(self):
        self.legacy_profile("legacy-profile")
        result, captured = self.generate("legacy-profile")
        command = captured["command"]
        self.assertEqual(Path(command[command.index("--layout-template") + 1]), s.DEFAULT_QUOTE_LAYOUT_TEMPLATE_PATH)
        self.assertEqual(captured["template"], quote_template.load_standard_quote_template())
        self.assertEqual(result["quote_template"]["id"], "standard")

        # New profiles follow the workspace default, those created with a layout workbook too.
        for label, keep_layout in (("without a workbook", False), ("with a workbook", True)):
            with self.subTest(label):
                fresh = tw.workspace_profile_with_layout("fresh-profile")
                if not keep_layout:
                    for key in ("_pack_assets", "pack", "profile_pack"):
                        fresh.pop(key, None)
                created = self.storage.save_profile(fresh, operation="create")
                self.assertNotIn("quote_template_id", self.stored(created["id"]))
                self.store.set_default("standard")
                result, captured = self.generate(created["id"])
                self.assertEqual(result["quote_template"]["id"], "standard")
                self.assertEqual(captured["template"]["name"], "Standard")
                workspace_default = self.store.create(definition(f"Workspace look {label}"))
                self.store.set_default(workspace_default["id"])
                self.assertEqual(self.generate(created["id"])[0]["quote_template"]["id"], workspace_default["id"])
        self.assertEqual(self.generate("legacy-profile")[0]["quote_template"]["name"], "Workspace look with a workbook")


if __name__ == "__main__":
    unittest.main()
