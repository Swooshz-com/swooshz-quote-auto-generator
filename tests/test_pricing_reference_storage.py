"""Pricing save preconditions on disposable databases and synthetic objects."""
import base64
import contextlib
import http.client
import io
import json
import os
import sqlite3
import subprocess
import sys
import threading
import zipfile
from concurrent.futures import ThreadPoolExecutor
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import quote

from tests import test_runtime_privilege_contract as runtime
from tests.test_webapp import delete_opened_pricing_reference, highly_compressible_rgb_png, test_temp_root, with_required_pricing_metadata
from webapp import server


REFERENCE_ID = "synthetic-panel"
WORKSPACE_ID = "workspace-pricing"
OWNER = ("pricing_reference", REFERENCE_ID)


def pricing_reference(cost, *, width=2, visual=True):
    item = with_required_pricing_metadata({
        "id": "panel", "section": "Structures", "description": "Synthetic panel",
        "unit_hint": "sqm", "internal_cost": cost, "markup_multiplier": 1.5,
    })
    if visual:
        encoded = base64.b64encode(highly_compressible_rgb_png(width, 2)).decode("ascii")
        item["visual_references"] = [{"source": "xl/media/panel.png", "data_url": "data:image/png;base64," + encoded}]
    return server.normalize_pricing_reference_payload({
        "id": REFERENCE_ID, "label": "Synthetic panel", "currency": "MYR", "items": [item],
    })


PRICING_INTERRUPTION_WORKER = """
import os
import shutil
import sys
from pathlib import Path
from unittest import mock
from tests.test_pricing_reference_storage import pricing_reference
from webapp import server

root = Path(sys.argv[1])
point = sys.argv[2]
reference = pricing_reference(30, width=3)
extra = dict(pricing_reference(30, width=4)["items"][0]["visual_references"][0])
extra["source"] = "xl/media/alternate.png"
reference["items"][0]["visual_references"].append(extra)
store_original = Path.write_bytes
text_original = Path.write_text
rename_original = os.replace
remove_original = shutil.rmtree

def write_bytes(path, data):
    result = store_original(path, data)
    if "stage" in path.parts and point == "image:" + path.name:
        os._exit(71)
    return result

def write_text(path, text, *args, **kwargs):
    result = text_original(path, text, *args, **kwargs)
    if "stage" in path.parts and point == path.name:
        os._exit(71)
    return result

def rename(source, dest):
    source, dest = Path(source), Path(dest)
    if point == "config-temp" and dest.name == "reference.json":
        os._exit(71)
    if point == "stage-complete" and (source == store.directory or source == store.stage):
        os._exit(71)
    result = rename_original(source, dest)
    if (point == "config-replace" and dest.name == "reference.json"
        or point == "old-moved" and dest == store.previous
        or point == "promoted" and source == store.stage):
        os._exit(71)
    return result

def remove(path, *args, **kwargs):
    if point == "cleanup" and path == store.previous:
        (path / "reference.json").unlink()
        os._exit(71)
    return remove_original(path, *args, **kwargs)

with mock.patch.object(server, "pricing_references_root", return_value=root):
    store = server.LocalPricingReferenceStore(reference["id"])
    with (mock.patch.object(Path, "write_bytes", write_bytes),
          mock.patch.object(Path, "write_text", write_text),
          mock.patch.object(os, "replace", rename),
          mock.patch.object(shutil, "rmtree", remove)):
        server.save_pricing_reference_pack(reference)
"""


class LocalPricingReferenceRecoveryTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="pricing-transaction-", dir=test_temp_root())))
        self.enterContext(mock.patch.object(server, "pricing_references_root", return_value=self.root))
        self.enterContext(mock.patch.object(server, "configured_storage_mode", return_value="local"))
        self.logs = self.enterContext(mock.patch.object(server, "write_local_log"))
        self.store = server.LocalPricingReferenceStore(REFERENCE_ID)
        self.selection = {"pricing_reference_id": REFERENCE_ID, "pricing_reference": {"id": REFERENCE_ID, "source": "local"}}

    @staticmethod
    def files(root):
        return {path.relative_to(root): path.read_bytes() for path in root.rglob("*") if path.is_file()}

    def make_legacy(self):
        server.save_pricing_reference_pack(pricing_reference(10))
        pack = self.store.directory
        old_catalog = pack / "pricing-catalog.json"
        old_markdown = pack / "pricing-catalog.ai-reference.md"
        old_catalog.rename(pack / "legacy-catalogue.json")
        old_markdown.rename(pack / "legacy-catalogue.md")
        config = json.loads((pack / "reference.json").read_bytes())
        config.pop("_save_revision")
        config.update(pricing_catalog="legacy-catalogue.json", pricing_reference="legacy-catalogue.md")
        (pack / "reference.json").write_text(json.dumps(config), encoding="utf-8")
        (pack / "unmentioned.bin").write_bytes(b"fixture keep")
        return self.files(pack)

    def cost(self):
        detail = server.pricing_reference_pack_detail(REFERENCE_ID, "local")
        return detail["items"][0]["internal_cost"] if detail else None

    def test_process_exit_recovery_matrix(self):
        precommit = ("image:panel.png", "image:alternate.png", "pricing-catalog.json",
                     "pricing-catalog.ai-reference.md", "config-temp", "config-replace", "stage-complete")
        for editing, points in ((False, precommit + ("promoted",)),
                                (True, precommit + ("old-moved", "promoted", "cleanup"))):
            for point in points:
                with self.subTest(editing=editing, point=point), tempfile.TemporaryDirectory(dir=self.root) as directory:
                    root = Path(directory)
                    with mock.patch.object(server, "pricing_references_root", return_value=root):
                        self.store = server.LocalPricingReferenceStore(REFERENCE_ID)
                        expected = self.make_legacy() if editing else {}
                        worker = subprocess.run(
                            [sys.executable, "-B", "-c", PRICING_INTERRUPTION_WORKER, str(root), point],
                            capture_output=True, timeout=15,
                        )
                        self.assertEqual(worker.returncode, 71, worker.stderr.decode("utf-8", errors="replace"))
                        committed = point in {"promoted", "cleanup"}
                        if point == "old-moved":
                            self.assertFalse(self.store.directory.exists())
                            self.assertEqual(self.files(self.store.previous), expected)
                        # Listing is the first reader, including when the public name is absent.
                        self.assertEqual([pack["id"] for pack in server.list_local_pricing_references()],
                                         [REFERENCE_ID] if editing or committed else [])
                        self.assertEqual(self.cost(), 30 if committed else 10 if editing else None)
                        current = self.files(self.store.directory)
                        if committed and editing:
                            for name in ("legacy-catalogue.json", "legacy-catalogue.md", "unmentioned.bin"):
                                self.assertEqual(current[Path(name)], expected[Path(name)])
                        if not committed:
                            self.assertEqual(current, expected)
                        self.assertFalse(self.store.stage.exists())
                        self.assertFalse(self.store.previous.exists())
                        self.assertEqual(self.files(self.store.directory), current)

    def test_rollback_retry_and_postcommit_cleanup_failure(self):
        old = self.make_legacy()
        original_rename = os.replace

        def failing_rename(src, dst):
            if src in {self.store.stage, self.store.previous}:
                raise OSError("synthetic rename fault")
            original_rename(src, dst)

        with mock.patch.object(os, "replace", side_effect=failing_rename):
            with self.assertRaises(server.SqagStorageAccessError):
                server.save_pricing_reference_pack(pricing_reference(30))
            self.assertFalse(self.store.directory.exists())
            self.assertEqual(self.files(self.store.previous), old)
        self.assertEqual(self.cost(), 10)
        self.assertEqual(self.files(self.store.directory), old)

        with mock.patch("webapp.server.shutil.rmtree", side_effect=OSError("synthetic busy cleanup")):
            saved = server.save_pricing_reference_pack(pricing_reference(30))
            self.assertEqual(saved["id"], REFERENCE_ID)
            self.assertEqual(self.cost(), 30)
            self.assertTrue(self.store.previous.is_dir())
            with self.assertRaises(server.SqagStorageAccessError):
                server.save_pricing_reference_pack(pricing_reference(40))
        self.assertEqual(self.cost(), 30)
        self.assertFalse(self.store.previous.exists())
        self.assertIn(mock.call("error_pricing_reference_transaction_cleanup", {
            "reason": "pricing_reference_transaction_cleanup_pending", "slot": "previous",
        }), self.logs.call_args_list)

    def test_inconsistent_or_corrupt_committed_state_keeps_all_copies(self):
        self.make_legacy()
        self.store.previous.mkdir()
        self.store.stage.mkdir()
        copies = self.files(self.store.directory)
        with self.assertRaises(server.SqagStorageAccessError):
            self.cost()
        self.assertTrue(self.store.stage.exists())
        self.assertTrue(self.store.previous.exists())
        self.assertEqual(self.files(self.store.directory), copies)
        self.store.stage.rmdir()
        (self.store.directory / "reference.json").write_text("{}", encoding="utf-8")
        with self.assertRaises(server.SqagStorageAccessError):
            self.cost()
        self.assertTrue(self.store.previous.exists())


    def test_unowned_transaction_slots_are_retained(self):
        self.store.stage.mkdir(parents=True)
        unrelated = self.store.stage / "unowned.bin"
        unrelated.write_bytes(b"fixture unrelated file")
        with self.assertRaises(server.SqagStorageAccessError):
            self.cost()
        self.assertEqual(unrelated.read_bytes(), b"fixture unrelated file")

    def test_legacy_digest_and_new_exact_revision_match_the_generator(self):
        from scripts.generate_quote import catalog_payload_digest

        adjacent = 9007199254740992
        raw = {"currency": "MYR", "schema_version": 1, "items": [
            {"id": "synthetic-panel", "section": "Structures", "description": "Synthetic panel", "unit_hint": "sqm",
             "internal_cost": 24, "markup_multiplier": 1.5, "category_order": str(adjacent + 1), "item_order": adjacent + 1},
            {"id": "synthetic-rail", "section": "Structures", "description": "Synthetic rail", "unit_hint": "sqm",
             "internal_cost": 40, "markup_multiplier": 1.5, "category_order": str(adjacent + 1), "item_order": adjacent},
        ]}
        expected_legacy = "sha256:9f0af94a10a3e04b2c3225567e302b86cfdc3e4ae38e58e46de9cfa83ce05d30"
        self.store.directory.mkdir()
        (self.store.directory / "reference.json").write_text(json.dumps({"id": REFERENCE_ID, "currency": "MYR"}), encoding="utf-8")
        (self.store.directory / "pricing-catalog.json").write_text(json.dumps(raw), encoding="utf-8")
        job = self.root / ".job"
        job.mkdir()

        def check(snapshot):
            payload = {**self.selection, "_pricing_reference_snapshot": snapshot}
            catalogue = json.loads(server.pricing_catalog_path_for_payload(payload, job).read_bytes())
            self.assertEqual(catalog_payload_digest(catalogue), snapshot.digest)
            self.assertEqual(server.pricing_reference_catalog_digest(snapshot.detail()), snapshot.digest)
            self.assertNotIn("_save_revision", snapshot.detail())
            return [item["item_order"] for item in catalogue["items"]]

        legacy = server.capture_pricing_reference_snapshot(self.selection)
        self.assertEqual(legacy.digest, expected_legacy)
        self.assertEqual(check(legacy), [adjacent, adjacent])
        for row in raw["items"]:
            row.update(with_required_pricing_metadata(row))
        payload = {"id": REFERENCE_ID, "label": "Synthetic exact order", **raw}
        saved = server.save_pricing_reference_pack(server.normalize_pricing_reference_payload(payload))
        exact = server.capture_pricing_reference_snapshot(self.selection)
        self.assertEqual(exact.digest, saved["digest_sha256"])
        self.assertEqual(check(exact), [adjacent, adjacent + 1])
        self.assertNotEqual(exact.digest, expected_legacy)
        raw["items"][0]["item_order"] = adjacent
        changed = server.save_pricing_reference_pack(server.normalize_pricing_reference_payload(payload))
        self.assertNotEqual(changed["digest_sha256"], exact.digest)
        self.assertEqual(check(exact), [adjacent, adjacent + 1])

    def test_readers_wait_for_promotion_and_generator_uses_the_same_snapshot(self):
        self.make_legacy()
        other_id = "synthetic-independent"
        server.save_pricing_reference_pack({**pricing_reference(12), "id": other_id})
        original_rename = os.replace
        in_gap = threading.Event()
        resume = threading.Event()
        started = threading.Barrier(5)
        job = self.root / ".job"
        job.mkdir()

        def pause_rename(src, dst):
            original_rename(src, dst)
            if dst == self.store.previous:
                in_gap.set()
                if not resume.wait(8):
                    raise RuntimeError("Test failed to resume the writer")

        def reader(read):
            started.wait(timeout=4)
            return read()

        with ThreadPoolExecutor(max_workers=5) as pool, mock.patch.object(os, "replace", side_effect=pause_rename):
            writer = pool.submit(server.save_pricing_reference_pack, pricing_reference(30, width=3))
            try:
                self.assertTrue(in_gap.wait(5))
                readers = [
                    pool.submit(reader, server.list_local_pricing_references),
                    pool.submit(reader, lambda: server.pricing_reference_pack_detail(REFERENCE_ID)),
                    pool.submit(reader, lambda: server.pricing_reference_export_xlsx(REFERENCE_ID, "local")),
                    pool.submit(reader, lambda: server.capture_pricing_reference_snapshot(self.selection)),
                ]
                started.wait(timeout=4)
                self.assertEqual(server.pricing_reference_pack_detail(other_id)["items"][0]["internal_cost"], 12)
                self.assertTrue(all(not read.done() for read in readers))
            finally:
                resume.set()
            saved = writer.result(timeout=6)
            listing, detail, exported, snapshot = [read.result(timeout=7) for read in readers]

        self.assertEqual(next(pack for pack in listing if pack["id"] == REFERENCE_ID)["digest_sha256"], saved["digest_sha256"])
        self.assertEqual(detail["digest_sha256"], snapshot.digest)
        self.assertEqual(detail["items"][0]["internal_cost"], 30)
        with zipfile.ZipFile(io.BytesIO(exported[1])) as workbook:
            images = [name for name in workbook.namelist() if name.startswith("xl/media/")]
            self.assertEqual([workbook.read(name) for name in images], [highly_compressible_rgb_png(3, 2)])
        self.assertEqual(snapshot.visual_images()[0]["data_url"].split(",")[1],
                         base64.b64encode(highly_compressible_rgb_png(3, 2)).decode("ascii"))
        generation_input = {**self.selection, "_pricing_reference_snapshot": snapshot}
        path = server.pricing_catalog_path_for_payload(generation_input, job)
        server.save_pricing_reference_pack(pricing_reference(40, width=4))
        self.assertTrue(path.is_relative_to(job))
        self.assertEqual(json.loads(path.read_bytes())["items"][0]["internal_cost"], 30)


class PricingReferenceStorageCases:
    artifact_modes: tuple[str, ...]

    def storage(self, workspace=WORKSPACE_ID):
        return server.DatabaseSqagStorage(self.database_url, workspace, expected_session_role="sqag_runtime")

    def stored_state(self, storage, mode):
        with storage.connection() as connection:
            row = connection.execute(
                "select payload_json from sqag_pricing_references where workspace_id = ? and reference_id = ?",
                (storage.workspace_id, REFERENCE_ID),
            ).fetchone()
            artifacts = []
            if mode != "local":
                table = "sqag_object_artifacts" if mode == "object" else "sqag_file_artifacts"
                artifacts = [
                    dict(entry) for entry in connection.execute(
                        f"select * from {table} where workspace_id = ? and owner_type = ? and owner_id = ? order by artifact_kind, created_at",
                        (storage.workspace_id, *OWNER),
                    ).fetchall()
                ]
        if mode == "object" and artifacts:
            artifact = storage._read_object_file_artifact(*OWNER, "visual_1_1")
            contents = artifact["content"] if artifact else None
        else:
            contents = None
        return dict(row) if row else None, artifacts, contents

    def assert_writer_holds_lock(self, other):
        with other.connection() as probe:
            if other.database_family == "sqlite":
                probe.execute("pragma busy_timeout = 0")
                with self.assertRaisesRegex(sqlite3.OperationalError, "locked"):
                    probe.execute("begin immediate")
            else:
                result = probe.execute(
                    "select pg_try_advisory_xact_lock(?) as acquired",
                    (other._object_lifecycle_lock_key(*OWNER),),
                ).fetchone()
                self.assertFalse(result["acquired"])
                # PostgreSQL advisory locks scope a matching ID by workspace.
                key = self.storage(other.workspace_id + "-other")._object_lifecycle_lock_key(*OWNER)
                self.assertTrue(probe.execute(
                    "select pg_try_advisory_xact_lock(?) as acquired", (key,),
                ).fetchone()["acquired"])

    def test_pricing_save_compares_and_writes_under_one_lock(self):
        for mode in self.artifact_modes:
            with (
                self.subTest(mode=mode),
                mock.patch.object(server, "configured_artifact_storage_mode", return_value=mode),
                mock.patch.object(server, "configured_object_storage_backend", return_value=server.InMemoryObjectStorageBackend()),
            ):
                writer, probe = (self.storage(WORKSPACE_ID + "-" + mode) for _ in range(2))
                self.assertIsNot(writer, probe)
                absent = writer.pricing_reference_save_snapshot(REFERENCE_ID, "company")
                original_read = writer._read_pricing_reference_for_save
                original_upsert = writer._execute_upsert_payload
                compared = []

                def read(connection, reference_id):
                    self.assert_writer_holds_lock(probe)
                    compared.append(connection)
                    return original_read(connection, reference_id)

                def upsert(connection, *args):
                    self.assert_writer_holds_lock(probe)
                    self.assertEqual(compared, [connection])
                    return original_upsert(connection, *args)

                with (
                    mock.patch.object(writer, "_read_pricing_reference_for_save", side_effect=read),
                    mock.patch.object(writer, "_execute_upsert_payload", side_effect=upsert),
                ):
                    saved = writer.save_pricing_reference(pricing_reference(10), before_save=absent)
                self.assertEqual(saved["item_count"], 1)
                row, artifacts, object_bytes = self.stored_state(probe, mode)
                self.assertIsNotNone(row)
                expected_bytes = highly_compressible_rgb_png(2, 2)
                if mode == "local":
                    self.assertEqual(artifacts, [])
                    self.assertIsNone(object_bytes)
                elif mode == "database":
                    self.assertEqual(len(artifacts), 1)
                    self.assertEqual(bytes(artifacts[0]["content_blob"]), expected_bytes)
                    self.assertIsNone(object_bytes)
                else:
                    self.assertEqual(len(artifacts), 1)
                    self.assertEqual(artifacts[0]["artifact_kind"], "visual_1_1")
                    self.assertEqual(object_bytes, expected_bytes)

    def test_stale_pricing_save_cannot_change_workspace_payload_or_artifacts(self):
        for mode in self.artifact_modes:
            backend = server.InMemoryObjectStorageBackend()
            with (
                self.subTest(mode=mode),
                mock.patch.object(server, "configured_artifact_storage_mode", return_value=mode),
                mock.patch.object(server, "configured_object_storage_backend", return_value=backend),
            ):
                workspace = WORKSPACE_ID + "-" + mode
                first, second, other = self.storage(workspace), self.storage(workspace), self.storage(workspace + "-other")
                initial = pricing_reference(10)
                winner = pricing_reference(30, width=3)
                stale = pricing_reference(20, visual=False)
                missing = first.pricing_reference_save_snapshot(REFERENCE_ID, "")
                other_missing = other.pricing_reference_save_snapshot(REFERENCE_ID, "")
                second.save_pricing_reference(initial, before_save=missing)
                # Simulate a pack written before save revisions were introduced.
                with second.connection() as connection:
                    legacy, _ = second._read_pricing_reference_for_save(connection, REFERENCE_ID)
                    legacy.pop("_save_revision")
                    second._execute_upsert_payload(connection, "sqag_pricing_references", "reference_id", REFERENCE_ID, legacy)
                    connection.commit()
                edited = first.pricing_reference_save_snapshot(REFERENCE_ID, "company")
                self.assertFalse(first.pricing_reference_save_snapshot(REFERENCE_ID, "bundled").selected)
                self.assertEqual(edited.selected["items"][0]["internal_cost"], 10)

                def assert_conflict(snapshot):
                    before = self.stored_state(first, mode)
                    with (
                        mock.patch.object(backend, "store_artifact", wraps=backend.store_artifact) as upload,
                        mock.patch.object(backend, "delete_artifact", wraps=backend.delete_artifact) as delete,
                    ):
                        for proposed in (stale, pricing_reference(20, width=4)):
                            with self.assertRaises(server.SqagStorageAccessError) as conflict:
                                first.save_pricing_reference(proposed, before_save=snapshot)
                            self.assertEqual((conflict.exception.status, conflict.exception.reason),
                                             (409, "pricing_reference_revision_conflict"))
                        upload.assert_not_called()
                        delete.assert_not_called()
                    self.assertEqual(self.stored_state(second, mode), before)

                assert_conflict(missing)
                second.save_pricing_reference(winner)
                assert_conflict(edited)
                winner_snapshot = first.pricing_reference_save_snapshot(REFERENCE_ID, "company")
                self.assertTrue(delete_opened_pricing_reference(second, REFERENCE_ID))
                assert_conflict(winner_snapshot)
                second.save_pricing_reference(winner)
                assert_conflict(winner_snapshot)
                other.save_pricing_reference(stale, before_save=other_missing)
                self.assertEqual(other.pricing_reference_detail(REFERENCE_ID)["items"][0]["internal_cost"], 20)
                self.assertEqual(first.pricing_reference_detail(REFERENCE_ID)["items"][0]["internal_cost"], 30)

    def stored_pictures(self, storage, mode):
        """The pictures the workspace's artifact storage holds for the reference, by kind."""
        _, artifacts, _ = self.stored_state(storage, mode)
        if mode == "object":
            artifacts = [entry for entry in artifacts if entry["status"] == "active" and not entry["deleted_at"]]
            return {entry["artifact_kind"]: storage._read_object_file_artifact(*OWNER, entry["artifact_kind"])["content"] for entry in artifacts}
        return {entry["artifact_kind"]: bytes(entry["content_blob"]) for entry in artifacts}

    def row_pictures(self, storage, mode):
        """Each row's own pictures, as its saved paths find them."""
        stored = self.stored_pictures(storage, mode)
        return {item["description"]: [stored[ref["path"].split("/")[4]] for ref in item.get("visual_references", [])]
                for item in storage.pricing_reference_detail(REFERENCE_ID)["items"]}

    def test_saving_a_change_keeps_the_pictures_and_drops_only_removed_ones(self):
        """#209 row 58: the editor sends back what it opened, with one thing changed."""
        picture = lambda width: highly_compressible_rgb_png(width, 2)
        for mode in (mode for mode in self.artifact_modes if mode != "local"):
            with (
                self.subTest(mode=mode),
                mock.patch.object(server, "configured_artifact_storage_mode", return_value=mode),
                mock.patch.object(server, "configured_object_storage_backend", return_value=server.InMemoryObjectStorageBackend()),
            ):
                storage = self.storage(WORKSPACE_ID + "-pictures-" + mode)

                def save(change):
                    opened = storage.pricing_reference_detail(REFERENCE_ID)
                    change(opened)
                    storage.save_pricing_reference(server.normalize_pricing_reference_payload(opened),
                                                   before_save=storage.pricing_reference_save_snapshot(REFERENCE_ID, "company"))
                    return storage.pricing_reference_detail(REFERENCE_ID)

                first = pricing_reference(10, width=2)
                other = pricing_reference(20, width=3)["items"][0]
                first["items"].append({**other, "id": "banner", "description": "Synthetic banner", "aliases": [], "item_order": 2})
                storage.save_pricing_reference(server.normalize_pricing_reference_payload(first))
                saved = storage.pricing_reference_detail(REFERENCE_ID)
                both = {"Synthetic panel": [picture(2)], "Synthetic banner": [picture(3)]}
                self.assertEqual(self.row_pictures(storage, mode), both)

                # Only the tax: the same catalogue, so no quote that uses it asks for a pricing review.
                taxed = save(lambda opened: opened.update(tax={"label": "GST", "rate": 0.2}))
                self.assertEqual((taxed["tax"]["rate"], taxed["digest_sha256"]), (0.2, saved["digest_sha256"]))
                self.assertEqual(self.row_pictures(storage, mode), both)
                save(lambda opened: opened["items"][0].update(internal_cost=11))
                self.assertEqual(self.row_pictures(storage, mode), both)

                # The first row goes, and a new row with a picture of its own takes its place.
                def replace_first(opened):
                    opened["items"][0].update(id="arch", description="Synthetic arch", aliases=[],
                                              visual_references=[{"source": "xl/media/panel.png", "data_url": "data:image/png;base64," + base64.b64encode(picture(4)).decode("ascii")}])
                save(replace_first)
                now = {"Synthetic arch": [picture(4)], "Synthetic banner": [picture(3)]}
                self.assertEqual(self.row_pictures(storage, mode), now)
                self.assertEqual(sorted(self.stored_pictures(storage, mode).values()), sorted([picture(3), picture(4)]))

                # The arch goes, so the banner is now the first row, as its picture's kind does not say. A new second row's
                # picture never takes the place of the banner's.
                def move_up(opened):
                    opened["items"] = [opened["items"][1], {**opened["items"][0], "id": "sign", "description": "Synthetic sign", "aliases": [], "item_order": 3,
                        "visual_references": [{"source": "xl/media/panel.png", "data_url": "data:image/png;base64," + base64.b64encode(picture(5)).decode("ascii")}]}]
                save(move_up)
                self.assertEqual(self.row_pictures(storage, mode), {"Synthetic banner": [picture(3)], "Synthetic sign": [picture(5)]})

                # Only a picture the admin took off goes, and another reference's picture never comes in.
                foreign = "artifact://pricing-reference/another-reference/visual_1_1/panel.png"
                save(lambda opened: opened["items"][1].update(visual_references=[{"source": "xl/media/panel.png", "path": foreign}]))
                self.assertEqual(self.row_pictures(storage, mode), {"Synthetic banner": [picture(3)], "Synthetic sign": []})
                self.assertEqual(list(self.stored_pictures(storage, mode).values()), [picture(3)])

    def test_corrupt_pricing_record_never_admits_a_save(self):
        corrupt_payloads = ["{", "null", "[]", "{}", '{"items":false}', '{"id":"other","items":[]}']
        for mode in self.artifact_modes:
            backend = server.InMemoryObjectStorageBackend()
            with (
                self.subTest(mode=mode),
                mock.patch.object(server, "configured_artifact_storage_mode", return_value=mode),
                mock.patch.object(server, "configured_object_storage_backend", return_value=backend),
            ):
                writer = self.storage(WORKSPACE_ID + "-corruption-" + mode)
                other = self.storage(writer.workspace_id + "-other")
                initial = pricing_reference(10)
                initial.pop("id")
                with writer.connection() as connection:
                    writer._execute_upsert_payload(connection, "sqag_pricing_references", "reference_id", REFERENCE_ID, initial)
                    connection.commit()
                self.assertEqual(writer.pricing_reference_detail(REFERENCE_ID)["id"], REFERENCE_ID)
                writer.save_pricing_reference(pricing_reference(10))
                other.save_pricing_reference(pricing_reference(90))
                other_before = self.stored_state(other, mode)
                edit = writer.pricing_reference_save_snapshot(REFERENCE_ID, "company")
                for corrupt in corrupt_payloads:
                    with self.subTest(corrupt=corrupt):
                        with writer.connection() as connection:
                            connection.execute(
                                "update sqag_pricing_references set payload_json = ? where workspace_id = ? and reference_id = ?",
                                (corrupt, writer.workspace_id, REFERENCE_ID),
                            )
                            connection.commit()
                        before = self.stored_state(writer, mode)
                        with (
                            mock.patch.object(backend, "store_artifact", wraps=backend.store_artifact) as store,
                            mock.patch.object(backend, "delete_artifact", wraps=backend.delete_artifact) as delete,
                        ):
                            for read in (
                                lambda: writer.pricing_reference_save_snapshot(REFERENCE_ID, "company"),
                                lambda: writer.pricing_reference_detail(REFERENCE_ID),
                            ):
                                with self.assertRaises(server.SqagStorageAccessError) as error:
                                    read()
                                self.assertEqual(error.exception.status, 503)
                            # One damaged row stays out of the list instead of failing it.
                            with mock.patch.object(server, "write_local_log") as log:
                                self.assertEqual(writer.list_pricing_references(), [])
                            self.assertEqual(log.call_args.args[1]["reference_id"], REFERENCE_ID)
                            self.assertTrue(log.call_args.args[1]["error_reference"])
                            self.assertEqual([pack["id"] for pack in other.list_pricing_references()], [REFERENCE_ID])
                            for expected in (edit, server.PricingReferenceSaveSnapshot(None, None), None):
                                with self.assertRaises(server.SqagStorageAccessError) as error:
                                    writer.save_pricing_reference(pricing_reference(20), before_save=expected)
                                self.assertEqual(error.exception.status, 503)
                            store.assert_not_called()
                            delete.assert_not_called()
                        self.assertEqual(self.stored_state(writer, mode), before)
                        self.assertEqual(self.stored_state(other, mode), other_before)


class SqlitePricingReferenceStorageTest(PricingReferenceStorageCases, unittest.TestCase):
    artifact_modes = ("local", "database", "object")

    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="pr-", dir=test_temp_root())))
        self.database_url = "sqlite:///" + (root / "pricing.sqlite3").as_posix()
        server.apply_sqag_storage_migrations(self.database_url)


@unittest.skipUnless(runtime.postgres_test_enabled(), "real disposable PostgreSQL-17 service is not configured")
class PostgresPricingReferenceStorageTest(PricingReferenceStorageCases, unittest.TestCase):
    artifact_modes = ("local", "object")

    @classmethod
    def setUpClass(cls):
        runtime.RuntimePrivilegeContractPostgresIntegrationTest.setUpClass()

    def setUp(self):
        fixture = runtime.RuntimePrivilegeContractPostgresIntegrationTest("runTest")
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.database_url = runtime.safe_postgres_url("sqag_runtime", fixture.database_name)


class DamagedPricingReferenceHttpTest(unittest.TestCase):
    """One damaged saved pack must not take down the boot and settings lists."""

    LIST_PATHS = ("/api/profiles", "/api/settings", "/api/settings/pricing-references")

    def setUp(self):
        # Module access keeps unittest from collecting the shared fixture class here.
        from tests import test_webapp

        self.webapp_tests = test_webapp
        self.fixture = test_webapp.WebappServerTest()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.logs = self.enterContext(mock.patch.object(server, "write_local_log"))

    @staticmethod
    def get(runner, path, cookie=None):
        host, port = runner.server.server_address
        connection = http.client.HTTPConnection(host, port, timeout=20)
        try:
            connection.request("GET", path, headers={"Cookie": cookie} if cookie else {})
            response = connection.getresponse()
            body = response.read()
            if response.getheader("Content-Type", "").startswith("application/json"):
                return response.status, json.loads(body)
            return response.status, body
        finally:
            connection.close()

    def assert_lists_survive(self, runner, source, cookie=None):
        for path in self.LIST_PATHS:
            with self.subTest(path=path):
                self.logs.reset_mock()
                status, body = self.get(runner, path, cookie)
                self.assertEqual(status, 200, body)
                ids = {reference["id"] for reference in body["pricing_references"]}
                self.assertIn("healthy-pack", ids)
                self.assertNotIn("damaged-pack", ids)
                logged = [call.args[1] for call in self.logs.call_args_list
                          if call.args[0] == "server_error" and call.args[1].get("source") == "pricing_reference_listing"]
                self.assertEqual([entry["reference_id"] for entry in logged], ["damaged-pack"])
                self.assertTrue(logged[0]["error_reference"])
                # The page's own list says which one it left out, so a quote that uses it is held instead of losing its
                # prices (#250): its id and source only, and never a deleted one.
                left_out = [{"id": "damaged-pack", "source": source}] if path == "/api/profiles" else None
                self.assertEqual(body.get("pricing_references_unavailable"), left_out)

    def assert_damaged_reads_fail_closed(self, runner, source, cookie=None):
        base = "/api/settings/pricing-references/damaged-pack"
        for path in (base, base + "/export.xlsx"):
            with self.subTest(path=path):
                self.logs.reset_mock()
                status, body = self.get(runner, f"{path}?source={source}", cookie)
                self.assertEqual(status, 503, body)
                self.assertEqual(body["status"], "failed")
                self.assertTrue(body["error_reference"])
                self.assertTrue(any(
                    call.args[1].get("error_reference") == body["error_reference"]
                    for call in self.logs.call_args_list if call.args[0] == "server_error"
                ))
        status, body = self.get(runner, f"/api/settings/pricing-references/healthy-pack?source={source}", cookie)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["pricing_reference"]["id"], "healthy-pack")

    def post(self, runner, path, body, cookie=None):
        host, port = runner.server.server_address
        status, session = self.get(runner, "/api/session", cookie)
        self.assertEqual(status, 200, session)
        headers = {"Accept": "application/json", "Content-Type": "application/json",
                   "Origin": runner.base_url, session["csrf_header"]: session["csrf_token"]}
        if cookie:
            headers["Cookie"] = cookie
        connection = http.client.HTTPConnection(host, port, timeout=20)
        try:
            connection.request("POST", path, json.dumps(body).encode("utf-8"), headers)
            response = connection.getresponse()
            return response.status, json.loads(response.read() or b"{}")
        finally:
            connection.close()

    def quote_use_requests(self, reference_id, source):
        """Every quote action that resolves the selected pack, with and without a saved basis."""
        selected = self.webapp_tests.valid_payload()
        saved = self.webapp_tests.recovered_convergence_payload()
        saved["quote_session"]["draft_state"]["quoteDetails"]["commercial_snapshot"]["pricing_basis"].update(
            {"id": reference_id, "source": source})
        requests = []
        for basis, payload in (("selected", selected), ("saved-basis", saved)):
            payload["pricing_reference_id"] = reference_id
            payload["pricing_reference_source"] = source
            payload["pricing_reference"] = {"id": reference_id, "source": source, "currency": "SGD"}
            selection = {
                **payload,
                "quote_session": payload.get("quote_session") or {"session_id": "quote-damagedpack0001"},
                "pricing_selections": [{"source_basis_line_id": "row-1", "catalog_item_id": "workspace-row", "expected_revision": 0}],
            }
            requests += [
                (basis, "normalize", "/api/line-items/normalize", payload),
                (basis, "draft", "/api/draft", payload),
                (basis, "pricing-selections", "/api/quote-sessions/pricing-selections", selection),
            ]
        if source == "company":
            # Only a signed-in save re-checks the saved basis against the pack before writing.
            requests.append(("saved-basis", "quote-sessions", "/api/quote-sessions", saved))
        return requests

    def assert_quote_use_fails_closed(self, runner, source, cookie=None):
        downstream_names = ("draft_quote_basis", "apply_pricing_selections", "normalize_line_items_for_quote_basis_review")
        with contextlib.ExitStack() as stack:
            downstream = {
                name: stack.enter_context(mock.patch.object(server, name, side_effect=AssertionError(name + " ran")))
                for name in downstream_names
            }
            for basis, label, path, body in self.quote_use_requests("damaged-pack", source):
                with self.subTest(basis=basis, route=label):
                    self.logs.reset_mock()
                    status, reply = self.post(runner, path, body, cookie)
                    self.assertEqual(status, 503, reply)
                    self.assertEqual(reply["status"], "failed")
                    self.assertTrue(reply["error_reference"])
                    self.assertTrue(any(
                        call.args[1].get("error_reference") == reply["error_reference"]
                        for call in self.logs.call_args_list if call.args[0] == "server_error"
                    ))
            for name, patched in downstream.items():
                with self.subTest(downstream=name):
                    patched.assert_not_called()
        # The healthy pack still goes through the same handler.
        status, reply = self.post(runner, "/api/line-items/normalize",
                                  self.quote_use_requests("healthy-pack", source)[0][3], cookie)
        self.assertEqual(status, 200, reply)
        self.assertEqual(reply["status"], "normalized")

    def test_local_damaged_pack_is_left_out_and_reads_fail_closed(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="pricing-damaged-", dir=test_temp_root())))
        self.enterContext(mock.patch.dict(os.environ, {
            "APP_MODE": "local", "USER_TYPE": "admin", "SQAG_STORAGE_MODE": "local",
        }))
        self.enterContext(mock.patch.object(server, "pricing_references_root", return_value=root))
        for reference_id in ("healthy-pack", "damaged-pack", "deleted-pack"):
            server.save_pricing_reference_pack(self.webapp_tests.workspace_pricing_reference(reference_id))
        catalogue = root / "damaged-pack" / "pricing-catalog.json"
        catalogue.write_text('{"items": [', encoding="utf-8")
        damaged_bytes = catalogue.read_bytes()
        self.assertTrue(delete_opened_pricing_reference(server.LocalSqagStorage(), "deleted-pack"))
        # A confirmed delete leaves nothing to recover, so the id stops being a listing candidate.
        self.assertNotIn("deleted-pack", server.LocalPricingReferenceStore.transaction_ids(root))
        (root / ".locks" / "_deleted-pack").unlink()
        locks_before = sorted(path.name for path in (root / ".locks").iterdir())

        with self.webapp_tests.LocalRunnerServer() as runner:
            self.assert_lists_survive(runner, "local")
            self.assert_damaged_reads_fail_closed(runner, "local")
            self.assert_quote_use_fails_closed(runner, "local")

        self.assertEqual(catalogue.read_bytes(), damaged_bytes)
        # Listing never creates a lock file for an id that has no pack.
        self.assertEqual(sorted(path.name for path in (root / ".locks").iterdir()), locks_before)

    def test_database_damaged_row_is_left_out_and_reads_fail_closed(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="pricing-damaged-db-", dir=test_temp_root())))
        url = "sqlite:///" + (folder / "pricing.sqlite3").as_posix()
        auth = self.fixture.platform_auth_session("workspace-damaged-listing", membership_role="admin")
        self.enterContext(mock.patch.dict(os.environ, {
            "APP_MODE": "local", "USER_TYPE": "admin", "SQAG_STORAGE_MODE": "database",
            "SQAG_DATABASE_URL": url, "SESSION_SECRET": "fixture-session-only",
            "QUOTE_DATA_ROOT": os.environ["QUOTE_DATA_ROOT"], "SQAG_DISABLE_DOTENV": "1",
        }, clear=True))
        server.apply_sqag_storage_migrations(url)
        storage = server.app_storage_for_auth_session(auth)
        for reference_id in ("healthy-pack", "damaged-pack"):
            storage.save_pricing_reference(self.webapp_tests.workspace_pricing_reference(reference_id))
        damaged = '{"items":"bad"}'
        with storage.connection() as connection:
            connection.execute(
                "update sqag_pricing_references set payload_json = ? where workspace_id = ? and reference_id = ?",
                (damaged, storage.workspace_id, "damaged-pack"),
            )
            connection.commit()
        cookie = f"{server.SESSION_COOKIE_NAME}={server.signed_cookie_value(auth)}"

        with self.webapp_tests.LocalRunnerServer() as runner:
            self.assert_lists_survive(runner, "company", cookie)
            self.assert_damaged_reads_fail_closed(runner, "company", cookie)
            self.assert_quote_use_fails_closed(runner, "company", cookie)

        with storage.connection() as connection:
            row = connection.execute(
                "select payload_json from sqag_pricing_references where workspace_id = ? and reference_id = ?",
                (storage.workspace_id, "damaged-pack"),
            ).fetchone()
        self.assertEqual(row["payload_json"], damaged)


class SharedPricingReferenceHttpTest(unittest.TestCase):
    """Two admins on one pricing reference (#209): a save or delete made on an older version changes nothing."""

    LIST = "/api/settings/pricing-references"
    PACK = "shared-pack"

    def setUp(self):
        from tests import test_webapp

        self.webapp_tests = test_webapp
        self.fixture = test_webapp.WebappServerTest()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.enterContext(mock.patch.object(server, "write_local_log"))
        self.enrich = self.enterContext(mock.patch.object(
            server, "pricing_reference_with_ai_metadata_before_save", side_effect=lambda reference: (reference, "not_configured"),
        ))

    @contextlib.contextmanager
    def workspace(self, mode):
        """A runner with one saved pack: its source, and one call per signed-in admin."""
        folder = Path(self.enterContext(tempfile.TemporaryDirectory(prefix=f"shared-{mode}-", dir=test_temp_root())))
        env = {"APP_MODE": "local", "USER_TYPE": "admin", "SQAG_STORAGE_MODE": mode, "SQAG_DISABLE_DOTENV": "1",
               "SESSION_SECRET": "fixture-session-only", "QUOTE_DATA_ROOT": os.environ["QUOTE_DATA_ROOT"]}
        if mode == "database":
            env["SQAG_DATABASE_URL"] = "sqlite:///" + (folder / "pricing.sqlite3").as_posix()
        with (
            mock.patch.dict(os.environ, env, clear=True),
            mock.patch.object(server, "pricing_references_root", return_value=folder / "packs"),
            mock.patch.object(server, "bundled_pricing_references_root", return_value=folder / "bundled"),
        ):
            pack = self.webapp_tests.workspace_pricing_reference(self.PACK)
            cookies, storage = [None, None], server.LocalSqagStorage()
            if mode == "database":
                server.apply_sqag_storage_migrations(env["SQAG_DATABASE_URL"])
                sessions = [self.fixture.platform_auth_session("workspace-shared", membership_role="admin", user_id=user)
                            for user in ("admin-a", "admin-b")]
                cookies = [f"{server.SESSION_COOKIE_NAME}={server.signed_cookie_value(session)}" for session in sessions]
                storage = server.app_storage_for_auth_session(sessions[0])
            storage.save_pricing_reference(pack)
            self.folder, self.storage_in_use = folder, storage
            with self.webapp_tests.LocalRunnerServer() as runner:
                yield "local" if mode == "local" else "company", *(
                    lambda method, path, body=None, cookie=cookie: self.call(runner, method, path, body, cookie) for cookie in cookies
                )

    def call(self, runner, method, path, body, cookie):
        self.fixture.reset_rate_limit_state()
        host, port = runner.server.server_address
        headers = {"Accept": "application/json", "Content-Type": "application/json", "Origin": runner.base_url}
        if cookie:
            headers["Cookie"] = cookie
        if method != "GET":
            _, session = self.call(runner, "GET", "/api/session", None, cookie)
            headers[session["csrf_header"]] = session["csrf_token"]
        connection = http.client.HTTPConnection(host, port, timeout=20)
        try:
            connection.request(method, path, None if body is None else json.dumps(body), headers)
            response = connection.getresponse()
            return response.status, json.loads(response.read() or b"{}")
        finally:
            connection.close()

    def opened(self, admin, source):
        status, answer = admin("GET", f"{self.LIST}/{self.PACK}?source={source}")
        self.assertEqual(status, 200, answer)
        return answer

    @staticmethod
    def edit(opened, *, cost=None, rate=None, **sent):
        """The save an editor sends for the version it opened."""
        reference = json.loads(json.dumps(opened["pricing_reference"]))
        if cost is not None:
            reference["items"][0]["internal_cost"] = cost
        if rate is not None:
            reference["tax"]["rate"] = rate
        return {**reference, "update_existing": True, "editing_reference_id": reference["id"],
                "save_revision": opened.get("save_revision"), **sent}

    def contents(self, admin, source):
        reference = self.opened(admin, source)["pricing_reference"]
        return reference["tax"]["rate"], reference["items"][0]["internal_cost"]

    def assert_refused(self, answer):
        status, body = answer
        self.assertEqual((status, body.get("reason")), (409, "pricing_reference_revision_conflict"), body)

    def test_a_save_made_on_an_older_version_changes_nothing(self):
        for mode in ("local", "database"):
            with self.subTest(mode=mode), self.workspace(mode) as (source, a, b):
                opened_a, opened_b = self.opened(a, source), self.opened(b, source)
                status, saved = b("POST", self.LIST, self.edit(opened_b, rate=0.08))
                self.assertEqual((status, saved["status"]), (200, "saved"), saved)
                self.enrich.reset_mock()
                old_page = self.edit(opened_a, cost=25)
                old_page.pop("save_revision")
                for sent in (self.edit(opened_a, cost=25), old_page, self.edit(opened_a, cost=25, save_revision=7),
                             self.edit(opened_a, cost=25, save_revision="other")):
                    self.assert_refused(a("POST", self.LIST, sent))
                self.enrich.assert_not_called()  # refused before any AI call
                self.assertEqual(self.contents(a, source), (0.08, 10))
                # On the newest version the same change saves, and both changes are there.
                status, answer = a("POST", self.LIST, self.edit(self.opened(a, source), cost=25))
                self.assertEqual(status, 200, answer)
                self.assertEqual(self.contents(b, source), (0.08, 25))

    def test_one_editor_saves_again_with_the_revision_of_its_last_answer(self):
        for mode in ("local", "database"):
            with self.subTest(mode=mode), self.workspace(mode) as (source, a, _):
                opened = self.opened(a, source)
                self.assertNotIn("save_revision", opened["pricing_reference"])
                status, first = a("POST", self.LIST, self.edit(opened, cost=21))
                self.assertEqual(status, 200, first)
                self.assertNotIn("_save_revision", json.dumps(first))
                self.assertNotEqual(first["save_revision"], opened["save_revision"])
                self.assertEqual(self.opened(a, source)["save_revision"], first["save_revision"])
                # The answer was lost: the same contents sent again are unchanged, and the answer names the stored version.
                status, again = a("POST", self.LIST, self.edit(opened, cost=21))
                self.assertEqual((status, again["status"], again["save_revision"]), (200, "unchanged", first["save_revision"]), again)
                status, second = a("POST", self.LIST, self.edit(opened, cost=22, save_revision=again["save_revision"]))
                self.assertEqual((status, second["status"]), (200, "saved"), second)
                self.assertEqual(self.contents(a, source)[1], 22)

    def test_a_delete_made_on_an_older_version_changes_nothing(self):
        for mode in ("local", "database"):
            with self.subTest(mode=mode), self.workspace(mode) as (source, a, b):
                opened = self.opened(a, source).get("save_revision")
                b("POST", self.LIST, self.edit(self.opened(b, source), rate=0.08))
                path = f"{self.LIST}/{self.PACK}?source={source}"
                self.assert_refused(a("DELETE", path + "&save_revision=" + quote(str(opened), safe="")))
                self.assert_refused(a("DELETE", path))
                self.assertEqual(self.contents(b, source), (0.08, 10))
                newest = self.opened(a, source)["save_revision"]
                status, answer = a("DELETE", path + "&save_revision=" + quote(newest, safe=""))
                self.assertEqual((status, answer["status"]), (200, "deleted"), answer)
                self.assertNotIn(self.PACK, [item["id"] for item in answer["pricing_references"]])

    def test_a_reference_from_before_save_revisions_is_known_by_its_contents(self):
        with self.workspace("database") as (source, a, b):
            storage = self.storage_in_use
            with storage.connection() as connection:
                stored, _ = storage._read_pricing_reference_for_save(connection, self.PACK)
                del stored["_save_revision"]
                storage._execute_upsert_payload(connection, "sqag_pricing_references", "reference_id", self.PACK, stored)
                connection.commit()
            opened = self.opened(a, source)
            # Another admin tags it while the editor is open: only the tag changed, so the rows still save.
            storage.set_pricing_reference_quote_template(self.PACK, "standard")
            status, answer = a("POST", self.LIST, self.edit(opened, cost=25))
            self.assertEqual((status, answer["status"]), (200, "saved"), answer)
            self.assert_refused(b("POST", self.LIST, self.edit(opened, cost=30)))
            self.assertEqual(self.opened(b, source)["pricing_reference"]["quote_template_id"], "standard")

    def test_a_bundled_reference_has_no_version_and_a_copy_of_it_still_saves(self):
        with self.workspace("local") as (_, a, _b):
            bundled = self.folder / "bundled" / self.PACK
            bundled.parent.mkdir()
            (self.folder / "packs" / self.PACK).rename(bundled)
            opened = self.opened(a, "bundled")
            self.assertIsNone(opened["save_revision"])
            status, answer = a("POST", self.LIST, self.edit(opened, cost=25))
            self.assertEqual((status, answer["status"], answer["pricing_reference"]["source"]), (200, "saved", "local"), answer)
            self.assert_refused(a("POST", self.LIST, self.edit(opened, cost=30)))
            self.assertEqual(self.contents(a, "local")[1], 25)

    def test_a_damaged_reference_can_still_be_deleted(self):
        with self.workspace("local") as (_, a, _b):
            (self.folder / "packs" / self.PACK / "pricing-catalog.json").write_text('{"items": [', encoding="utf-8")
            status, answer = a("DELETE", f"{self.LIST}/{self.PACK}?source=local")
            self.assertEqual((status, answer["status"]), (200, "deleted"), answer)
            self.assertFalse((self.folder / "packs" / self.PACK).exists())
        with self.workspace("database") as (_, a, _b):
            storage = self.storage_in_use
            with storage.connection() as connection:
                connection.execute("update sqag_pricing_references set payload_json = ? where reference_id = ?", ('{"items":"bad"}', self.PACK))
                connection.commit()
            status, answer = a("DELETE", f"{self.LIST}/{self.PACK}?source=company")
            self.assertEqual((status, answer["status"]), (200, "deleted"), answer)
