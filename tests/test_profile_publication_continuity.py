"""Historical profile binding controls; full generation journeys are in publication_storage_support."""
import base64
import contextlib
import copy
import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from webapp import server as s
from webapp.profile_access import historical_profile_authority, content_profile
from webapp.forensics import (
    EVIDENCE_SCHEMA_VERSION,
    MAX_GENERATION_MANIFEST_BYTES,
    MAX_PUBLICATION_AUTHORITY_BYTES,
    PUBLICATION_AUTHORITY_EVIDENCE_TYPE,
    ForensicStore,
)

TEST_TMP_ROOT = Path("C:/tmp") if os.name == "nt" and Path("C:/tmp").is_dir() else None
RUN, JOB, WORKSPACE = "run-synthetic-433", "job-synthetic-433", "workspace-synthetic-433"
PROOF_KEYS = {"id", "source", "digest", "layout_digest", "layout_rules_digest"}


def checksum(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def logo(size_bytes):
    """A synthetic image data URL whose file is size_bytes long (content is never decoded)."""
    return "data:image/png;base64," + base64.b64encode(b"\x89PNG" + b"\x07" * (size_bytes - 4)).decode()


def full_manifest(*, profile_logo=0, quote_logo=0, rows=1, row_text=60, extra=None):
    """A generation manifest shaped as the job builds it, before compaction."""
    company = {"name": "Synthetic Pte Ltd"}
    if profile_logo:
        company["logo_data_url"] = logo(profile_logo)
    snapshot = {"id": "profile-synthetic", "source": "company", "label": "Synthetic profile",
                "defaults": {"company": company}}
    rules = {"page": {"size": "A4"}, "columns": [{"key": "description", "width": 40}]}
    brief_company = dict(company)
    if quote_logo:
        brief_company["logo_data_url"] = logo(quote_logo)
    catalogue = {"items": [{"id": f"item-{n}", "name": "Synthetic item " + "z" * 60} for n in range(150)]}
    manifest = {
        "generation_schema_version": 1,
        "job_id": JOB,
        "normalized_brief": {"company": brief_company, "project": {"name": "Synthetic booth"}},
        "approved_basis": [],
        "output_rows": [{"description": f"Synthetic row {n} " + "x" * row_text, "qty": 1} for n in range(rows)],
        "profile": {"snapshot": snapshot, "sha256": checksum(snapshot)},
        "pricing_reference": {"snapshot": catalogue, "sha256": checksum(catalogue)},
        "layout_template": {"filename": "quotation-layout.xlsx", "sha256": "a" * 64, "size_bytes": 1234},
        "quote_template": {"id": "standard", "definition": {"blocks": []}},
        "generation_configuration": {},
        "inputs": [],
        "layout_rules": {"snapshot": rules, "sha256": checksum(rules)},
        "artifacts": [],
        "artifacts_durable": False,
    }
    manifest.update(extra or {})
    return manifest


def has_receipt(manifest):
    return (manifest.get("profile") or {}).get("snapshot", {}).get("snapshot_compacted") is True


class GenerationPublicationAuthorityTest(unittest.TestCase):
    """Closure matrix, publish rows: which records keep a saved profile copy."""

    def test_publish_states_table(self):
        mib = 1024 * 1024
        table = (
            # (state, manifest kwargs, copy kept)
            ("small record", {"profile_logo": 19_000}, False),
            ("profile logo 950 KB", {"profile_logo": 950_000}, True),
            ("profile logo at the 2 MiB limit", {"profile_logo": s.MAX_PROFILE_LOGO_BYTES}, True),
            ("quote's own large logo, profile has none", {"quote_logo": 790_000}, True),
            ("long quote rows", {"rows": 1600, "row_text": 700}, True),
            ("profile over the 4 MiB copy bound", {"profile_logo": 3 * mib + mib // 4}, False),
        )
        for state, kwargs, kept in table:
            with self.subTest(state=state):
                manifest = full_manifest(**kwargs)
                compacted = s.compact_generation_canonical_manifest(copy.deepcopy(manifest))
                body = s.forensic_json_fingerprint(compacted)[0]
                self.assertLessEqual(body, MAX_GENERATION_MANIFEST_BYTES)
                parts = s.generation_publication_authority(manifest, compacted)
                if state == "small record":
                    # Unchanged record: no compaction, nothing new, bytes as before.
                    self.assertNotIn("evidence_compaction", compacted)
                    self.assertEqual(compacted, s.project_generation_configuration_evidence(manifest))
                    self.assertFalse(s.generation_manifest_dropped_publication_authority(compacted))
                else:
                    self.assertTrue(has_receipt(compacted))
                    self.assertTrue(s.generation_manifest_dropped_publication_authority(compacted))
                if not kept:
                    self.assertIsNone(parts)
                    continue
                self.assertEqual(set(parts), {"profile", "layout_rules", "layout_template"})
                self.assertEqual(parts["profile"], manifest["profile"])
                self.assertEqual(parts["layout_rules"], manifest["layout_rules"])
                self.assertEqual(parts["layout_template"], compacted["layout_template"])
                self.assertLessEqual(s.forensic_json_fingerprint(parts)[0], MAX_PUBLICATION_AUTHORITY_BYTES)

    def test_fallback_summary_keeps_no_copy(self):
        manifest = full_manifest(profile_logo=19_000, extra={"inputs": ["y" * MAX_GENERATION_MANIFEST_BYTES]})
        compacted = s.compact_generation_canonical_manifest(copy.deepcopy(manifest))
        self.assertTrue(compacted["evidence_compaction"].get("fallback_summary"))
        self.assertFalse(s.generation_manifest_dropped_publication_authority(compacted))
        self.assertIsNone(s.generation_publication_authority(manifest, compacted))


class SavedCopyStore:
    """Writes one run through the real ForensicStore on a migrated SQLite database."""

    def __init__(self, root):
        self.url = "sqlite:///" + (Path(root) / "evidence.sqlite3").as_posix()
        with mock.patch.dict(os.environ, {"APP_MODE": "local", "SQAG_STORAGE_MODE": "database",
                                          "SQAG_ARTIFACT_STORAGE_MODE": "database"}, clear=False):
            s.apply_sqag_storage_migrations(self.url)
            self.storage = s.DatabaseSqagStorage(self.url, WORKSPACE, role="admin", user_id="synthetic-admin")

    def finish(self, manifest, *, status="completed", run_id=RUN, keep_copy=True):
        compacted = s.compact_generation_canonical_manifest(copy.deepcopy(manifest))
        parts = s.generation_publication_authority(manifest, compacted) if keep_copy else None
        with self.storage.connection() as connection:
            store = ForensicStore(connection, WORKSPACE, "synthetic-actor")
            store.record_run_started("generate", {"image_count": 1}, run_id=run_id)
            store.finish_run(run_id, status, canonical_manifest=compacted, publication_authority=parts)
            return [dict(row) for row in connection.execute(
                "select evidence_type, evidence_json, evidence_sha256 from sqag_generation_evidence "
                "where workspace_id = ? and run_id = ? order by created_at, evidence_id", (WORKSPACE, run_id)).fetchall()]


class SavedCopyWriterTest(unittest.TestCase):
    """Invariants 1, 6 and 7: one bounded row, written only for a completed run that needs it."""

    def setUp(self):
        self.root = tempfile.TemporaryDirectory(dir=TEST_TMP_ROOT)
        self.addCleanup(self.root.cleanup)
        self.store = SavedCopyStore(self.root.name)

    def test_writer_table(self):
        table = (
            # (case, manifest kwargs, status, keep_copy, expected saved-copy rows)
            ("large logo, completed", {"profile_logo": 950_000}, "completed", True, 1),
            ("2 MiB logo, completed", {"profile_logo": s.MAX_PROFILE_LOGO_BYTES}, "completed", True, 1),
            ("large logo, failed run", {"profile_logo": 950_000}, "failed", True, 0),
            ("large logo, not a database publication", {"profile_logo": 950_000}, "completed", False, 0),
            ("small logo, completed", {"profile_logo": 19_000}, "completed", True, 0),
        )
        for number, (case, kwargs, status, keep_copy, expected) in enumerate(table):
            with self.subTest(case=case):
                rows = self.store.finish(full_manifest(**kwargs), status=status, keep_copy=keep_copy,
                                         run_id=f"run-synthetic-433-{number}")
                by_type = {}
                for row in rows:
                    by_type.setdefault(row["evidence_type"], []).append(row)
                    self.assertEqual(hashlib.sha256(row["evidence_json"].encode()).hexdigest(), row["evidence_sha256"])
                self.assertEqual(len(by_type["generation_manifest"]), 1)
                self.assertLessEqual(len(by_type["generation_manifest"][0]["evidence_json"].encode()), MAX_GENERATION_MANIFEST_BYTES)
                copies = by_type.get(PUBLICATION_AUTHORITY_EVIDENCE_TYPE, [])
                self.assertEqual(len(copies), expected)
                for row in copies:
                    self.assertLessEqual(len(row["evidence_json"].encode()), MAX_PUBLICATION_AUTHORITY_BYTES)
                    body = json.loads(row["evidence_json"])
                    self.assertEqual((body["schema"], body["generation_run_id"], body["workspace_id"], body["job_id"]),
                                     (EVIDENCE_SCHEMA_VERSION, f"run-synthetic-433-{number}", WORKSPACE, JOB))

    def test_copy_over_its_bound_is_never_truncated(self):
        oversized = {"profile": {"snapshot": {"logo": "x" * MAX_PUBLICATION_AUTHORITY_BYTES}, "sha256": "b" * 64},
                     "layout_rules": {"snapshot": {}, "sha256": "c" * 64}, "layout_template": {}}
        with self.store.storage.connection() as connection:
            store = ForensicStore(connection, WORKSPACE, "synthetic-actor")
            store.record_run_started("generate", {"image_count": 1}, run_id="run-synthetic-433-over")
            with self.assertRaisesRegex(ValueError, "canonical size limit"):
                store.finish_run("run-synthetic-433-over", "completed", canonical_manifest={"job_id": JOB, "artifacts": []},
                                 publication_authority=oversized, commit=False)
            connection.rollback()
            self.assertEqual(connection.execute(
                "select count(*) from sqag_generation_evidence where run_id = ? and evidence_type in (?, ?)",
                ("run-synthetic-433-over", "generation_manifest", PUBLICATION_AUTHORITY_EVIDENCE_TYPE)).fetchone()[0], 0)


class SavedCopyGateTest(unittest.TestCase):
    """Closure matrix publish rows: only a database publication keeps the copy."""

    def test_runs_that_publish_nothing_to_the_database_keep_no_copy(self):
        manifest = full_manifest(profile_logo=950_000)
        compacted = s.compact_generation_canonical_manifest(copy.deepcopy(manifest))
        parts = s.generation_publication_authority(manifest, compacted)
        self.assertIsNotNone(parts)
        table = (
            # (case, storage mode, post-commit projection failure)
            ("file mode", "local", False),
            ("file mode, projection failed after commit", "local", True),
            ("database mode, no quote publication", "database", False),
        )
        for case, storage_mode, post_commit in table:
            with self.subTest(case=case), tempfile.TemporaryDirectory(dir=TEST_TMP_ROOT) as root:
                env = {"APP_MODE": "local", "SQAG_STORAGE_MODE": storage_mode, "SQAG_DISABLE_DOTENV": "1",
                       "QUOTE_DATA_ROOT": str(Path(root) / "data"), "QUOTE_LOG_ROOT": str(Path(root) / "logs")}
                if storage_mode == "database":
                    env["SQAG_DATABASE_URL"] = "sqlite:///" + (Path(root) / "db.sqlite3").as_posix()
                with mock.patch.dict(os.environ, env, clear=False):
                    (Path(root) / "data").mkdir()
                    if storage_mode == "database":
                        s.apply_sqag_storage_migrations(env["SQAG_DATABASE_URL"])
                    auth = None
                    if storage_mode == "database":
                        from tests.test_webapp import WebappServerTest
                        auth = WebappServerTest().platform_auth_session(WORKSPACE)
                    with s.forensic_store_for_auth_session(auth) as store:
                        run_id = store.record_run_started("generate", {"image_count": 1})
                    result = {"status": "completed", "job_id": JOB}
                    if post_commit:
                        result["_post_commit_projection_failure"] = {"code": "post_commit_projection_failed"}
                    finished = s.finish_generation_forensics(run_id, result, auth, canonical_manifest=compacted,
                                                             publication_authority=parts)
                    self.assertEqual(finished["status"], "completed")
                    self.assertNotIn(s.PROFILE_COPY_KEPT_RESULT_KEY, finished)
                    with s.forensic_store_for_auth_session(auth) as store:
                        types = [row["evidence_type"] for row in store.connection.execute(
                            "select evidence_type from sqag_generation_evidence where run_id = ?", (run_id,)).fetchall()]
                    self.assertIn("generation_manifest", types)
                    self.assertNotIn(PUBLICATION_AUTHORITY_EVIDENCE_TYPE, types)


class SavedCopyProofTest(unittest.TestCase):
    """Closure matrix, proof rows: only the run's own, untouched copy proves the profile."""

    @classmethod
    def setUpClass(cls):
        root = tempfile.TemporaryDirectory(dir=TEST_TMP_ROOT)
        cls.addClassCleanup(root.cleanup)
        rows = SavedCopyStore(root.name).finish(full_manifest(profile_logo=950_000))
        cls.manifest = json.loads(next(r["evidence_json"] for r in rows if r["evidence_type"] == "generation_manifest"))
        cls.saved = json.loads(next(r["evidence_json"] for r in rows if r["evidence_type"] == PUBLICATION_AUTHORITY_EVIDENCE_TYPE))
        cls.expected = {"id": "company:profile-synthetic", "source": "company",
                        "digest": checksum(content_profile(full_manifest(profile_logo=950_000)["profile"]["snapshot"])),
                        "layout_digest": "a" * 64, "layout_rules_digest": cls.manifest["layout_rules"]["sha256"]}

    def prove(self, manifest, copies, **context):
        context = {"run_id": RUN, "job_id": JOB, "workspace_id": WORKSPACE, **context}
        restored = s.publication_manifest_with_saved_copy(manifest, copies, **context)
        return historical_profile_authority(restored, **context)

    def test_proof_table(self):
        def changed(**updates):
            saved = copy.deepcopy(self.saved)
            for path, value in updates.items():
                owner = saved
                keys = path.split("__")
                for key in keys[:-1]:
                    owner = owner[key]
                owner[keys[-1]] = value
            return saved

        def snapshot_changed(refresh_sha):
            saved = copy.deepcopy(self.saved)
            saved["profile"]["snapshot"]["label"] = "Tampered"
            if refresh_sha:
                saved["profile"]["sha256"] = checksum(saved["profile"]["snapshot"])
            return saved

        def access_metadata_added():
            # Same content digest, so only the manifest's receipt can catch it.
            saved = copy.deepcopy(self.saved)
            saved["profile"]["snapshot"]["_revision"] = 99
            return saved

        def rules_changed():
            saved = copy.deepcopy(self.saved)
            saved["layout_rules"]["snapshot"]["page"]["size"] = "A3"
            saved["layout_rules"]["sha256"] = checksum(saved["layout_rules"]["snapshot"])
            return saved

        table = (
            # (case, saved-copy rows, proves)
            ("own copy, untouched", [self.saved], True),
            ("copy missing (older record)", [], False),
            ("copy doubled", [self.saved, copy.deepcopy(self.saved)], False),
            ("other run inside", [changed(generation_run_id="run-other")], False),
            ("other job inside", [changed(job_id="job-other")], False),
            ("other workspace inside", [changed(workspace_id="workspace-other")], False),
            ("other schema", [changed(schema="swooshz.sqag.generation-evidence.v1")], False),
            ("snapshot changed, hash kept", [snapshot_changed(False)], False),
            ("snapshot changed, hash refreshed", [snapshot_changed(True)], False),
            ("access metadata added", [access_metadata_added()], False),
            ("layout rules changed, hash refreshed", [rules_changed()], False),
            ("layout workbook hash changed", [changed(layout_template__sha256="d" * 64)], False),
            ("profile part not a record", [changed(profile="not-a-record")], False),
            ("not a record", ["not-a-record"], False),
        )
        for case, copies, proves in table:
            with self.subTest(case=case):
                authority = self.prove(copy.deepcopy(self.manifest), copies)
                self.assertEqual(authority, self.expected if proves else {})
        for key in ("run_id", "job_id", "workspace_id"):
            with self.subTest(case=f"reader asks for another {key}"):
                self.assertEqual(self.prove(copy.deepcopy(self.manifest), [self.saved], **{key: "wrong"}), {})

    def test_proof_carries_hashes_only(self):
        authority = self.prove(copy.deepcopy(self.manifest), [self.saved])
        self.assertEqual(set(authority), PROOF_KEYS)
        self.assertNotIn("data:image", json.dumps(authority))

    def test_manifest_with_its_own_copy_ignores_any_saved_copy(self):
        small = full_manifest(profile_logo=19_000)
        manifest = {**small, "schema": EVIDENCE_SCHEMA_VERSION, "generation_run_id": RUN, "workspace_id": WORKSPACE}
        stray = copy.deepcopy(self.saved)
        stray["profile"]["snapshot"]["label"] = "Stray"
        self.assertIs(s.publication_manifest_with_saved_copy(manifest, [stray], run_id=RUN, job_id=JOB,
                                                             workspace_id=WORKSPACE), manifest)
        self.assertEqual(self.prove(manifest, [stray])["digest"], checksum(content_profile(small["profile"]["snapshot"])))


class ProfilePublicationContinuityTest(unittest.TestCase):
    def setUp(self):
        self.snapshot = {"id": "profile-synthetic", "source": "company", "defaults": {}}
        self.manifest = {"schema": EVIDENCE_SCHEMA_VERSION, "generation_run_id": "run-synthetic",
                         "job_id": "job-synthetic", "workspace_id": "workspace-synthetic",
                         "profile": {"snapshot": self.snapshot, "sha256": checksum(self.snapshot)},
                         "layout_template": {"sha256": "a" * 64},
                         "layout_rules": {"snapshot": {}, "sha256": checksum({})}}
        self.context = {"run_id": "run-synthetic", "job_id": "job-synthetic", "workspace_id": "workspace-synthetic"}

    def test_metadata_does_not_change_content_digest_and_snapshot_does_not_grant_live_access(self):
        before = checksum(self.snapshot)
        for owner, visibility in (("staff-a", "user"), ("staff-b", "user"), (None, "shared")):
            with_metadata = {**self.snapshot, "_access": {"version": 1, "owner_user_id": owner, "visibility": visibility}, "_revision": 8}
            self.assertEqual(checksum(content_profile(with_metadata)), before)
        authority = historical_profile_authority(self.manifest, **self.context)
        self.assertEqual(authority["digest"], before)
        from webapp.profile_access import ProfilePolicy
        self.assertFalse(ProfilePolicy("staff-a", "operator").can_read({**self.snapshot,
            "_access": {"version": 1, "owner_user_id": "staff-b", "visibility": "user"}}))

    def test_snapshot_tamper_missing_wrong_run_job_workspace_are_rejected(self):
        for key in self.context:
            self.assertEqual(historical_profile_authority(self.manifest, **{**self.context, key: "wrong"}), {})
        for key in ("profile", "layout_template", "layout_rules"):
            manifest = copy.deepcopy(self.manifest)
            manifest.pop(key)
            self.assertEqual(historical_profile_authority(manifest, **self.context), {})
        tampered = copy.deepcopy(self.manifest)
        tampered["profile"]["snapshot"]["label"] = "Tampered"
        self.assertEqual(historical_profile_authority(tampered, **self.context), {})

    def storage_reader(self, evidence_rows, metadata, run):
        connection = mock.MagicMock()
        def execute(sql, params):
            self.assertIn("workspace_id = ?", sql)
            self.assertEqual(params, ("workspace-synthetic", "run-synthetic"))
            return mock.Mock(fetchone=lambda: run, fetchall=lambda: evidence_rows)
        connection.execute.side_effect = execute
        storage = object.__new__(s.DatabaseSqagStorage)
        storage.workspace_id = "workspace-synthetic"
        @contextlib.contextmanager
        def connected():
            yield connection
        version = {"state": "published", "session_id": "quote-synthetic", "metadata_json": json.dumps(metadata)}
        return storage, connected, version

    def test_storage_requires_verified_persisted_version_and_manifest(self):
        profile = historical_profile_authority(self.manifest, **self.context)
        proof = {"profile": profile, "pricing_reference": {"id": "reference-synthetic", "source": "company", "digest": "b" * 64}}
        metadata = {"session_id": "quote-synthetic", "publication": {"run_id": "run-synthetic", "job_id": "job-synthetic", "proof": proof}}
        raw = json.dumps(self.manifest)
        evidence = {"evidence_type": "generation_manifest", "evidence_json": raw, "evidence_sha256": hashlib.sha256(raw.encode()).hexdigest()}
        run = {"job_id": "job-synthetic", "quote_session_id": "quote-synthetic"}
        storage, connected, version = self.storage_reader([evidence], metadata, run)
        with mock.patch.object(storage, "connection", connected), mock.patch.object(storage, "_publication_version_row", return_value=version):
            self.assertEqual(storage.historical_publication_profile(metadata), profile)
            evidence["evidence_sha256"] = "0" * 64
            self.assertEqual(storage.historical_publication_profile(metadata), {})
        self.assertTrue(s.quote_session_publication_authority_matches(metadata, proof))
        changed_pricing = copy.deepcopy(proof)
        changed_pricing["pricing_reference"]["digest"] = "c" * 64
        self.assertFalse(s.quote_session_publication_authority_matches(metadata, changed_pricing))
        changed_profile = copy.deepcopy(proof)
        changed_profile["profile"]["layout_digest"] = "d" * 64
        self.assertFalse(s.quote_session_publication_authority_matches(metadata, changed_profile))

    def test_storage_reads_the_saved_copy_row_only_when_every_row_verifies(self):
        snapshot = {**self.snapshot, "defaults": {"company": {"logo_data_url": logo(950_000)}}}
        full = {**self.manifest, "profile": {"snapshot": snapshot, "sha256": checksum(snapshot)},
                "pricing_reference": {"snapshot": {"items": ["z" * 400_000]}, "sha256": "e" * 64}}
        compacted = s.compact_generation_canonical_manifest(copy.deepcopy(full))
        self.assertTrue(has_receipt(compacted))
        saved = {"schema": EVIDENCE_SCHEMA_VERSION, "generation_run_id": "run-synthetic", "workspace_id": "workspace-synthetic",
                 "job_id": "job-synthetic", **s.generation_publication_authority(full, compacted)}

        def row(evidence_type, body):
            raw = json.dumps(body)
            return {"evidence_type": evidence_type, "evidence_json": raw, "evidence_sha256": hashlib.sha256(raw.encode()).hexdigest()}

        profile = historical_profile_authority(full, **self.context)
        metadata = {"session_id": "quote-synthetic", "publication": {"run_id": "run-synthetic", "job_id": "job-synthetic",
                                                                      "proof": {"profile": profile}}}
        run = {"job_id": "job-synthetic", "quote_session_id": "quote-synthetic"}
        bad_hash = {**row(PUBLICATION_AUTHORITY_EVIDENCE_TYPE, saved), "evidence_sha256": "0" * 64}
        table = (
            ("manifest and copy", [row("generation_manifest", compacted), row(PUBLICATION_AUTHORITY_EVIDENCE_TYPE, saved)], profile),
            ("copy row hash wrong", [row("generation_manifest", compacted), bad_hash], {}),
            ("copy row missing", [row("generation_manifest", compacted)], {}),
            ("copy row doubled", [row("generation_manifest", compacted)] + [row(PUBLICATION_AUTHORITY_EVIDENCE_TYPE, saved)] * 2, {}),
            ("manifest doubled", [row("generation_manifest", compacted)] * 2 + [row(PUBLICATION_AUTHORITY_EVIDENCE_TYPE, saved)], {}),
        )
        for case, rows, expected in table:
            with self.subTest(case=case):
                storage, connected, version = self.storage_reader(rows, metadata, run)
                with mock.patch.object(storage, "connection", connected), mock.patch.object(storage, "_publication_version_row", return_value=version):
                    self.assertEqual(storage.historical_publication_profile(metadata), expected)


if __name__ == "__main__":
    unittest.main()
