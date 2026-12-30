"""The quote template tagged to a pricing reference pack (#167 S7b, owner decision INT-SQAG-202612040005).

Storage invariants on disposable SQLite (and PostgreSQL where CI provides it), the resolution table that picks
each quote's template, and that the tag never reaches a staff answer. Synthetic packs and templates only.
"""
import copy
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from scripts import quote_template
from tests import test_runtime_privilege_contract as runtime
from tests.test_pricing_reference_storage import REFERENCE_ID, pricing_reference
from tests.test_webapp import delete_opened_pricing_reference, test_temp_root
from webapp import server as s


WORKSPACE = "workspace-pricing-template"
KEY = "quote_template_id"
HOSTILE_CHOICES = (
    None, 7, 1.5, True, [], {}, ["standard"], {"id": "standard"}, "", " standard", "standard ", "Standard", "STANDARD",
    "Default", "own", "../x", "..\\x", "tpl-" + "a" * 31, "tpl-" + "a" * 33, "tpl-" + "A" * 32, "TPL-" + "a" * 32,
    "tpl-" + "a" * 31 + "g", "tpl-" + "a" * 32 + "\n", "tpl_" + "a" * 32, "x" * 65536,
    "stаndard", "ｓtandard", "tpl-" + "ａ" * 32, "default\x00", "=cmd()",
)


def definition(name):
    template = copy.deepcopy(quote_template.load_standard_quote_template())
    template["name"] = name
    return template


def selection(reference_id=REFERENCE_ID, source="company"):
    return {"ok": True, "reason": "", "id": reference_id, "source": source}


class TagStorageCases:
    artifact_modes: tuple[str, ...]

    def storage(self, workspace=WORKSPACE):
        return s.DatabaseSqagStorage(self.database_url, workspace, expected_session_role="sqag_runtime")

    def row(self, storage, reference_id=REFERENCE_ID):
        with storage.connection() as connection:
            found = connection.execute(
                "select payload_json from sqag_pricing_references where workspace_id = ? and reference_id = ?",
                (storage.workspace_id, reference_id),
            ).fetchone()
        return json.loads(found["payload_json"]) if found else None

    def each_mode(self, check):
        for mode in self.artifact_modes:
            with self.subTest(mode=mode),                     mock.patch.object(s, "configured_artifact_storage_mode", return_value=mode),                     mock.patch.object(s, "configured_object_storage_backend", return_value=s.InMemoryObjectStorageBackend()):
                check(self.storage(WORKSPACE + "-" + mode))

    def test_a_save_of_rows_keeps_the_tag_and_ignores_one_in_its_input(self):
        """Invariant 1: only the tag route changes the tag; every pack save copies it from the row it locks."""
        def check(storage):
            template = s.QuoteTemplateStore(storage).create(definition("Tagged look"))
            storage.save_pricing_reference(pricing_reference(10))
            storage.set_pricing_reference_quote_template(REFERENCE_ID, template["id"])
            edit = pricing_reference(20, width=3)
            edit[KEY] = "standard"  # a forged tag in the saved pack is never taken
            storage.save_pricing_reference(edit, before_save=storage.pricing_reference_save_snapshot(REFERENCE_ID, "company"))
            stored = self.row(storage)
            self.assertEqual((stored[KEY], stored["items"][0]["internal_cost"]), (template["id"], 20))
            # An untagged pack stays untagged, whatever the save carries.
            storage.set_pricing_reference_quote_template(REFERENCE_ID, "default")
            storage.save_pricing_reference(edit, before_save=storage.pricing_reference_save_snapshot(REFERENCE_ID, "company"))
            self.assertNotIn(KEY, self.row(storage))

        self.each_mode(check)

    def test_a_tag_written_while_the_editor_is_open_survives_the_save_of_its_rows(self):
        def check(storage):
            storage.save_pricing_reference(pricing_reference(10))
            opened = storage.pricing_reference_save_snapshot(REFERENCE_ID, "company")
            self.storage(storage.workspace_id).set_pricing_reference_quote_template(REFERENCE_ID, "standard")
            storage.save_pricing_reference(pricing_reference(30, width=4), before_save=opened)
            stored = self.row(storage)
            self.assertEqual((stored[KEY], stored["items"][0]["internal_cost"]), ("standard", 30))

        self.each_mode(check)

    def test_a_tag_write_changes_only_the_tag_under_the_pack_lock(self):
        """Invariant 2: rows, saved_at, the save revision and the catalogue digest stay; the save lock is held."""
        def check(storage):
            template = s.QuoteTemplateStore(storage).create(definition("Only the tag"))
            storage.save_pricing_reference(pricing_reference(10))
            before, detail = self.row(storage), storage.pricing_reference_detail(REFERENCE_ID)
            probe = self.storage(storage.workspace_id)
            original = storage._execute_upsert_payload
            locked = []

            def upsert(connection, *args):
                with probe.connection() as other:
                    if probe.database_family == "sqlite":
                        other.execute("pragma busy_timeout = 0")
                        with self.assertRaisesRegex(sqlite3.OperationalError, "locked"):
                            other.execute("begin immediate")
                    else:
                        acquired = other.execute("select pg_try_advisory_xact_lock(?) as acquired",
                                                 (probe._object_lifecycle_lock_key("pricing_reference", REFERENCE_ID),)).fetchone()
                        self.assertFalse(acquired["acquired"])
                locked.append(True)
                return original(connection, *args)

            with mock.patch.object(storage, "_execute_upsert_payload", side_effect=upsert):
                self.assertEqual(storage.set_pricing_reference_quote_template(REFERENCE_ID, template["id"]), template["id"])
            self.assertEqual(locked, [True])
            after = self.row(storage)
            self.assertEqual({key: value for key, value in after.items() if key != KEY}, before)
            self.assertEqual(after[KEY], template["id"])
            self.assertEqual(storage.pricing_reference_detail(REFERENCE_ID)["digest_sha256"], detail["digest_sha256"])
            self.assertEqual(storage.pricing_reference_save_snapshot(REFERENCE_ID, "company").destination_revision,
                             before["_save_revision"])
            storage.set_pricing_reference_quote_template(REFERENCE_ID, "default")
            self.assertEqual(self.row(storage), before)

        self.each_mode(check)

    def test_deleting_a_pack_removes_its_tag(self):
        """Invariant 3: the tag lives in the pack's row, so a pack made again under the same id starts untagged."""
        def check(storage):
            storage.save_pricing_reference(pricing_reference(10))
            storage.set_pricing_reference_quote_template(REFERENCE_ID, "standard")
            self.assertTrue(delete_opened_pricing_reference(storage, REFERENCE_ID))
            self.assertIsNone(storage.pricing_reference_quote_template_tag(REFERENCE_ID))
            storage.save_pricing_reference(pricing_reference(10))
            self.assertNotIn(KEY, self.row(storage))
            self.assertIsNone(storage.pricing_reference_quote_template_tag(REFERENCE_ID))

        self.each_mode(check)

    def test_refused_tags_write_nothing(self):
        storage = self.storage()
        storage.save_pricing_reference(pricing_reference(10))
        storage.set_pricing_reference_quote_template(REFERENCE_ID, "standard")
        before = self.row(storage)
        other = s.QuoteTemplateStore(self.storage("workspace-other")).create(definition("Another workspace"))
        for choice in HOSTILE_CHOICES:
            with self.subTest(choice=repr(choice)[:40]), self.assertRaisesRegex(ValueError, "^Quote template choice is invalid.$"):
                storage.set_pricing_reference_quote_template(REFERENCE_ID, choice)
        for label, reference_id, choice, status, reason in (
            ("never saved", REFERENCE_ID, "tpl-" + "f" * 32, 400, "template_not_found"),
            ("another workspace's template", REFERENCE_ID, other["id"], 400, "template_not_found"),
            ("missing pack", "synthetic-missing", "standard", 404, "pricing_reference_missing"),
        ):
            with self.subTest(refusal=label), self.assertRaises(s.SqagStorageAccessError) as refused:
                storage.set_pricing_reference_quote_template(reference_id, choice)
            self.assertEqual((refused.exception.status, refused.exception.reason), (status, reason))
        for reference_id in ("", "../x", "Synthetic Panel", "x" * 200 + "/"):
            with self.subTest(reference_id=reference_id), self.assertRaises(ValueError):
                storage.set_pricing_reference_quote_template(reference_id, "standard")
        self.assertEqual(self.row(storage), before)
        self.assertIsNone(self.row(storage, "synthetic-missing"))

    def test_staff_answers_never_carry_the_tag(self):
        """Invariant 4: only the admin Settings projections show it; snapshots and exports never hold it."""
        storage = self.storage()
        template = s.QuoteTemplateStore(storage).create(definition("Private tag"))
        storage.save_pricing_reference(pricing_reference(10))
        storage.set_pricing_reference_quote_template(REFERENCE_ID, template["id"])
        listed = next(item for item in storage.list_pricing_references() if item["id"] == REFERENCE_ID)
        detail = storage.pricing_reference_detail(REFERENCE_ID)
        _, exported = storage.pricing_reference_export_xlsx(REFERENCE_ID)
        for answer in (listed, detail, s.public_company_pricing_reference(self.row(storage)),
                       storage.save_pricing_reference(pricing_reference(11))):
            self.assertNotIn(KEY, answer)
            self.assertNotIn(template["id"], json.dumps(answer))
        self.assertNotIn(template["id"].encode("ascii"), exported)
        listed = next(item for item in storage.list_pricing_references() if item["id"] == REFERENCE_ID)
        admin_listed = next(item for item in storage.list_pricing_references(with_quote_template=True) if item["id"] == REFERENCE_ID)
        self.assertEqual(admin_listed, {**listed, KEY: template["id"]})
        self.assertEqual(storage.admin_pricing_reference_detail(REFERENCE_ID)[0],
                         {**storage.pricing_reference_detail(REFERENCE_ID), KEY: template["id"]})
        storage.set_pricing_reference_quote_template(REFERENCE_ID, "default")
        self.assertEqual(storage.admin_pricing_reference_detail(REFERENCE_ID)[0][KEY], "default")

    def test_tagged_template_and_deleted_template_resolve_from_the_live_row(self):
        storage = self.storage()
        store = s.QuoteTemplateStore(storage)
        tagged, fallback = store.create(definition("Tagged")), store.create(definition("Workspace default"))
        storage.save_pricing_reference(pricing_reference(10))
        storage.set_pricing_reference_quote_template(REFERENCE_ID, tagged["id"])
        store.set_default(fallback["id"])
        result = s.resolve_quote_template(selection(), storage)
        self.assertEqual((result.record["id"], result.record["source"], result.note), (tagged["id"], "pricing_reference", ""))
        store.delete(tagged["id"], 1)
        result = s.resolve_quote_template(selection(), storage)
        self.assertEqual((result.record["id"], result.record["source"], result.note),
                         (fallback["id"], "workspace_default", s.QUOTE_TEMPLATE_DELETED_NOTE))
        self.assertEqual(s.QUOTE_TEMPLATE_DELETED_NOTE,
                         "The template tagged to this pricing reference was deleted, so the default template was used.")


class SqliteTagStorageTest(TagStorageCases, unittest.TestCase):
    artifact_modes = ("local", "database", "object")

    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="prt-", dir=test_temp_root())))
        self.database_url = "sqlite:///" + (root / "tag.sqlite3").as_posix()
        s.apply_sqag_storage_migrations(self.database_url)

    def test_resolution_table(self):
        """tag x source x store x workspace default; the expected column is the owner's rule, row by row."""
        storage = self.storage()
        store = s.QuoteTemplateStore(storage)
        tagged, saved_default, gone = (store.create(definition(name)) for name in ("Tagged", "Saved default", "Gone"))
        store.delete(gone["id"], 1)
        standard = s.STANDARD_QUOTE_TEMPLATE_ID
        deleted = s.QUOTE_TEMPLATE_DELETED_NOTE
        tags = {"absent": None, "standard": standard, "saved": tagged["id"], "saved then deleted": gone["id"],
                "damaged": "Standard", "not a string": 7}

        def stored(reference_id, tag):
            storage.save_pricing_reference({**pricing_reference(10, visual=False), "id": reference_id})
            if tag is not None:
                payload = self.row(storage, reference_id)
                payload[KEY] = tag
                storage._upsert_payload("sqag_pricing_references", "reference_id", reference_id, payload)

        def expected(tag_name, source, default_id):
            uses_tag = source == "company live row"
            if not uses_tag or tag_name == "absent":
                return default_id, "workspace_default", ""
            if tag_name == "standard":
                return standard, "pricing_reference", ""
            if tag_name == "saved":
                return tagged["id"], "pricing_reference", ""
            return default_id, "workspace_default", deleted

        rows = 0
        for default_id in (standard, saved_default["id"]):
            store.set_default(default_id)
            for tag_name, tag in tags.items():
                reference_id = "synthetic-" + tag_name.replace(" ", "-")
                stored(reference_id, tag)
                for source, chosen in (
                    ("company live row", selection(reference_id)),
                    ("company row gone (a snapshot of a deleted pack)", selection("synthetic-deleted-pack")),
                    ("bundled", selection(reference_id, "bundled")),
                    ("local", selection(reference_id, "local")),
                    ("no selection", {"ok": False, "reason": "pricing_reference_identity_mismatch", "id": "", "source": ""}),
                ):
                    with self.subTest(default=default_id, tag=tag_name, source=source):
                        result = s.resolve_quote_template(chosen, storage)
                        self.assertEqual((result.record["id"], result.record["source"], result.note),
                                         expected(tag_name, source, default_id))
                        rows += 1
        self.assertEqual(rows, 60)
        # Local file storage keeps no templates or tags: Standard, whatever is selected.
        for chosen in (selection(), selection(source="local")):
            result = s.resolve_quote_template(chosen, None)
            self.assertEqual((result.record["id"], result.record["source"], result.note), (standard, "workspace_default", ""))
        # Before migration 013 there is no template store: Standard, and no tag is read at all.
        with storage.connection() as connection:
            connection.execute("drop table sqag_quote_templates")
            connection.commit()
        with mock.patch.object(storage, "pricing_reference_quote_template_tag", side_effect=AssertionError("tag read")):
            result = s.resolve_quote_template(selection("synthetic-saved"), storage)
        self.assertEqual((result.record["id"], result.record["source"], result.note), (standard, "workspace_default", ""))
        with self.assertRaises(s.SqagStorageAccessError) as refused:
            storage.set_pricing_reference_quote_template("synthetic-saved", "standard")
        self.assertEqual((refused.exception.status, refused.exception.reason), (503, "quote_templates_not_migrated"))

    def test_the_record_names_the_exact_template_used(self):
        storage = self.storage()
        tagged = s.QuoteTemplateStore(storage).create(definition("Recorded"))
        storage.save_pricing_reference(pricing_reference(10, visual=False))
        storage.set_pricing_reference_quote_template(REFERENCE_ID, tagged["id"])
        result = s.resolve_quote_template(selection(), storage)
        self.assertEqual(result.record, {"id": tagged["id"], "name": "Recorded", "save_number": 1, "builtin": False,
                                         "sha256": tagged["fingerprint"], "source": "pricing_reference"})
        self.assertEqual(result.definition, tagged["definition"])
        storage.set_pricing_reference_quote_template(REFERENCE_ID, "standard")
        result = s.resolve_quote_template(selection(), storage)
        self.assertEqual(result.record["sha256"], quote_template.quote_template_fingerprint(quote_template.load_standard_quote_template()))
        self.assertEqual((result.record["builtin"], result.record["source"]), (True, "pricing_reference"))


@unittest.skipUnless(runtime.postgres_test_enabled(), "real disposable PostgreSQL-17 service is not configured")
class PostgresTagStorageTest(TagStorageCases, unittest.TestCase):
    artifact_modes = ("local", "object")

    @classmethod
    def setUpClass(cls):
        runtime.RuntimePrivilegeContractPostgresIntegrationTest.setUpClass()

    def setUp(self):
        fixture = runtime.RuntimePrivilegeContractPostgresIntegrationTest("runTest")
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.database_url = runtime.safe_postgres_url("sqag_runtime", fixture.database_name)


class TagRouteRateLimitTest(unittest.TestCase):
    def test_the_tag_route_has_its_own_rate_limit_row(self):
        path = "/api/settings/pricing-references/synthetic-panel/quote-template"
        self.assertEqual(s.rate_limit_path_key(path), "/api/settings/pricing-references/:id/quote-template")
        self.assertEqual(s.POST_RATE_LIMITS["/api/settings/pricing-references/:id/quote-template"], 20)
        self.assertEqual(s.rate_limit_path_key("/api/settings/pricing-references/synthetic-panel"),
                         "/api/settings/pricing-references/:id")


if __name__ == "__main__":
    unittest.main()
