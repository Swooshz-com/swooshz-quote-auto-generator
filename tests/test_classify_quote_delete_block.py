"""Tests for scripts/classify_quote_delete_block.py, the read-only delete-block classifier (#517 S4a).

The file-only tests need no database. The class tests run on CI's disposable PostgreSQL 17
(tests/disposable_database_mode.py: the migrations live has, the app's runtime role) against
quotes the app's own writer saves, with stored files written through the app's own S3 adapter
into a fake bucket. Nothing reaches a network, a real bucket or a live database. Every value is
synthetic; canary text stands in for customer text and must never reach the report.
"""

from __future__ import annotations

import contextlib
import copy
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Mapping
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import scripts.classify_quote_delete_block as classify  # noqa: E402
from webapp import object_storage  # noqa: E402

POSTGRES_SERVICE_NAMES = ("SQAG_TEST_POSTGRES_HOST", "SQAG_TEST_POSTGRES_PORT", "SQAG_TEST_POSTGRES_USER")
BUCKET = "bucket-canary-name"
WORKSPACE = "ws-canary-delete-block"
OTHER_WORKSPACE = "ws-canary-other-workspace"
OWNER = "user-canary-owner"
OTHER_OWNER = "user-canary-other"
ADMIN = "user-canary-admin"
CUSTOMER = "CANARY-CUSTOMER-NAME"
TITLE = "CANARY-PROJECT-TITLE"
SHOW = "CANARY-SHOW-NAME"
FILENAME = "canary-booth-render.png"
R2_ENV = {
    classify.R2_ENDPOINT: "https://r2-canary-endpoint.example.test",
    classify.R2_KEY_ID: "canary-key-id",
    classify.R2_SECRET: "canary-secret-value",
}


def session_id(prefix: str, fill: str) -> str:
    return f"quote-{prefix}" + fill * 22


def project_number(name: str) -> str:
    return f"CANARY-PN-{name}"


class FakeProviderError(Exception):
    def __init__(self, code: str, status: int) -> None:
        super().__init__("planted provider message https://r2-canary-endpoint.example.test")
        self.response = {"Error": {"Code": code}, "ResponseMetadata": {"HTTPStatusCode": status}}


class FakeS3:
    """A bucket in memory, shaped like boto3's S3 client. objects maps key -> (bytes, type, metadata)."""

    def __init__(self) -> None:
        self.objects: dict[str, tuple[bytes, str, dict[str, str]]] = {}
        self.calls: list[str] = []

    def head_object(self, Bucket: str, Key: str) -> dict:
        self.calls.append("head_object")
        if Key not in self.objects:
            raise FakeProviderError("404", 404)
        data, content_type, metadata = self.objects[Key]
        return {"ContentLength": len(data), "ContentType": content_type, "Metadata": dict(metadata)}

    def get_object(self, Bucket: str, Key: str) -> dict:
        self.calls.append("get_object")
        if Key not in self.objects:
            raise FakeProviderError("NoSuchKey", 404)
        data, content_type, metadata = self.objects[Key]
        return {"Body": io.BytesIO(data), "ContentLength": len(data), "ContentType": content_type,
                "Metadata": dict(metadata)}

    def put_object(self, Bucket: str, Key: str, Body: bytes, ContentType: str, Metadata: dict, **_: Any) -> dict:
        self.calls.append("put_object")
        self.objects[Key] = (bytes(Body), ContentType, dict(Metadata))
        return {}

    def delete_object(self, Bucket: str, Key: str, **_: Any) -> dict:
        self.calls.append("delete_object")
        self.objects.pop(Key, None)
        return {}

    def copy_object(self, **_: Any) -> dict:
        self.calls.append("copy_object")
        return {}


def write_targets(directory: str, payload: Any) -> Path:
    path = Path(directory) / "targets.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def targets_doc(targets: list[dict[str, str]], workspace: str = WORKSPACE) -> dict[str, Any]:
    return {"schema": classify.TARGETS_SCHEMA, "workspace_id": workspace, "utc_offset": "+00:00", "targets": targets}


class TargetsFileTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name

    def test_a_valid_file_loads_with_its_prefix_lowered(self) -> None:
        loaded = classify.load_targets(write_targets(self.dir, {
            "schema": classify.TARGETS_SCHEMA, "workspace_id": WORKSPACE, "utc_offset": "+08:00",
            "targets": [{"ref": "QUOTE-EA", "created_on": "2026-09-21", "project_number": "PN 670"}],
        }))
        self.assertEqual(loaded.workspace_id, WORKSPACE)
        self.assertEqual(loaded.utc_offset_minutes, 480)
        self.assertEqual([(t.prefix, t.created_on.isoformat(), t.project_number) for t in loaded.targets],
                         [("quote-ea", "2026-09-21", "PN 670")])

    def test_bad_files_are_refused(self) -> None:
        good = {"ref": "QUOTE-EA", "created_on": "2026-09-21", "project_number": "PN"}
        cases = {
            "not json": "{",
            "wrong schema": {**targets_doc([good]), "schema": "other/v1"},
            "no targets": targets_doc([]),
            "eleven targets": targets_doc([dict(good, ref=f"QUOTE-{n:02d}") for n in range(11)]),
            "repeated target": targets_doc([good, good]),
            "ref not a dashboard Ref": targets_doc([dict(good, ref="quote-eaff")]),
            "date not a date": targets_doc([dict(good, created_on="21 Sep 2026")]),
            "empty project number": targets_doc([dict(good, project_number=" ")]),
            "unknown key": targets_doc([dict(good, title="x")]),
            "bad workspace": targets_doc([good], workspace="../x"),
            "bad offset": {**targets_doc([good]), "utc_offset": "SGT"},
        }
        for name, payload in cases.items():
            with self.subTest(name):
                path = Path(self.dir) / "t.json"
                path.write_text(payload if isinstance(payload, str) else json.dumps(payload), encoding="utf-8")
                with self.assertRaises(classify.Refusal):
                    classify.load_targets(path)


class RefusalBeforeAnyCallTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.targets = write_targets(tmp.name, targets_doc(
            [{"ref": "QUOTE-EA", "created_on": "2026-09-21", "project_number": "PN"}]))

    def run_script(self, env: Mapping[str, str]) -> tuple[int, dict[str, Any], list[str]]:
        calls: list[str] = []
        code, report = classify.run(
            ["--targets", str(self.targets), "--bucket", BUCKET], env,
            connect=lambda _url: calls.append("connect"),
            object_client_factory=lambda _env: calls.append("object client"),
        )
        return code, report, calls

    def test_missing_or_unsafe_settings_refuse_before_any_call(self) -> None:
        base = {classify.DB_URL_ENV: "postgresql://sqag_runtime@db.example.test/sqag", **R2_ENV}
        cases = {
            "no database URL": {k: v for k, v in base.items() if k != classify.DB_URL_ENV},
            "not PostgreSQL": {**base, classify.DB_URL_ENV: "sqlite:///x.db"},
            "no storage key": {k: v for k, v in base.items() if k != classify.R2_SECRET},
            "plain http storage": {**base, classify.R2_ENDPOINT: "http://r2.example.test"},
            "short hash key": {**base, classify.HASH_KEY_ENV: "short"},
        }
        for name, env in cases.items():
            with self.subTest(name):
                code, report, calls = self.run_script(env)
                self.assertEqual((code, report["status"], calls), (2, "refused", []), report)
                self.assertNotIn("canary", json.dumps(report))


class ReadOnlyObjectClientTests(unittest.TestCase):
    def test_only_reads_reach_the_bucket(self) -> None:
        bucket = FakeS3()
        bucket.objects["k"] = (b"x", "image/png", {})
        client = classify.ReadOnlyObjectClient(bucket)
        client.head_object(Bucket=BUCKET, Key="k")
        client.get_object(Bucket=BUCKET, Key="k")
        for method in ("put_object", "delete_object", "copy_object", "delete_objects"):
            with self.subTest(method), self.assertRaises(classify.ReadOnlyObjectViolation):
                getattr(client, method)(Bucket=BUCKET, Key="k")
        self.assertEqual(bucket.calls, ["head_object", "get_object"])
        self.assertEqual(client.write_attempts_refused, 4)
        self.assertIn("k", bucket.objects)


class HoldBreakdownSourceTests(unittest.TestCase):
    def test_branches_come_from_the_live_functions_own_migration(self) -> None:
        breakdown = classify.HoldBreakdown.from_migrations(ROOT)
        self.assertEqual(
            breakdown.branch_names,
            ("input_invalid", "session_missing", "publication_version", "run_graph", "feedback",
             "session_audit", "standalone_audit", "telemetry", "workspace_hold_rows"),
        )
        self.assertIn("public.sqag_legal_holds", breakdown.sql(legal_holds_readable=True))
        self.assertNotIn("sqag_legal_holds", breakdown.sql(legal_holds_readable=False))

    def test_a_changed_final_answer_is_refused_not_guessed(self) -> None:
        body = classify.HoldBreakdown.from_migrations(ROOT).body
        changed = body.replace("or (select blocked from telemetry_state)\n", "")
        self.assertNotEqual(changed, body)
        with self.assertRaises(classify.Refusal):
            classify.HoldBreakdown(changed)


# --- PostgreSQL: one fixture per class, saved by the app's own writer ---------------------------

APP_ENV = {"SQAG_DISABLE_DOTENV": "1", "SQAG_STORAGE_MODE": "database", "SQAG_ARTIFACT_STORAGE_MODE": "object"}
APP_TIME = "2026-11-22T00:00:00Z"
CLEAN = session_id("c0", "a")
DECOY_SAME_PREFIX = session_id("c0", "b")
OTHER_WORKSPACE_SAME_PREFIX = session_id("c0", "c")
METADATA_MISMATCH = session_id("c1", "a")
NO_OWNER = session_id("c2", "a")
ORPHAN_VERSION = session_id("c3", "a")
LEGAL_HOLD = session_id("c4", "a")
FILE_MISSING = session_id("c5", "a")
FILE_DIFFERS = session_id("c6", "a")
FILE_BAD_ROW = session_id("c7", "a")
# A healthy published quote, the shape a quote saved at Output takes (PR 525 G2 L3): a generation run, its
# publication version and the workbook stored for that version, beside the quote's own reference file.
PUBLISHED = session_id("c8", "a")
RUN_PUBLISHED = "run-" + "c8" * 12
GONE_REF = "QUOTE-C9"
RUN_ORPHAN = "run-" + "c3" * 12
RUN_HELD = "run-" + "c4" * 12
# A workspace with an enabled legal hold whose target run does not exist (G2 probe P1):
# the hold function then blocks every quote there, not only one.
DANGLING_WORKSPACE = "ws-canary-dangling-hold"
DANGLING_TARGET = session_id("d0", "a")
DANGLING_OTHER = session_id("d1", "a")
RUN_MISSING = "run-" + "d9" * 12

# name -> (session id, blocked_by, deletable_by_owner, deletable_by_admin)
EXPECTED = {
    "clean": (CLEAN, [], True, True),
    "class 1 metadata id mismatch": (METADATA_MISMATCH, ["metadata_invalid"], False, False),
    "class 2 no owner": (NO_OWNER, [], False, True),
    "class 3 orphan publication version": (ORPHAN_VERSION, ["hold:publication_version"], False, False),
    "class 3 legal hold row": (LEGAL_HOLD, ["hold:legal_holds_table"], False, False),
    "class 4 stored file missing": (FILE_MISSING, ["file:missing"], False, False),
    "class 4 stored file differs": (FILE_DIFFERS, ["file:differs"], False, False),
    "class 4 file row invalid": (FILE_BAD_ROW, ["file:metadata_invalid"], False, False),
    "published quote": (PUBLISHED, [], True, True),
}


def ref(session: str) -> str:
    return session[:8].upper()


class AppQuotes:
    """Saves quotes, files and forensic rows the way the app does, on the disposable database."""

    def __init__(self, database: Any) -> None:
        import psycopg

        from tests import disposable_database_mode as disposable
        from webapp import server as webapp

        self.psycopg = psycopg
        self.webapp = webapp
        self.database = database
        self.superuser_url = disposable.role_url(database.settings, database.settings["user"], database.name)
        self.bucket = FakeS3()
        self.backend = object_storage.S3CompatibleObjectStorageBackend(bucket=BUCKET, client=self.bucket)
        self.keys: dict[str, str] = {}

    def storage(self, user_id: str, *, role: str = "member", workspace: str = WORKSPACE) -> Any:
        return self.webapp.DatabaseSqagStorage(
            self.database.runtime_url, workspace, role=role, user_id=user_id,
            expected_session_role=self.webapp.SQAG_RUNTIME_DATABASE_ROLE,
        )

    def quote(self, session: str, number: str, *, workspace: str = WORKSPACE) -> None:
        payload = {
            "session_id": session, "project_number": number, "client": {"name": CUSTOMER},
            "project": {"title": TITLE, "show_name": SHOW},
        }
        self.storage(OWNER, workspace=workspace).create_or_update_quote_session(payload, session_id=session, publish=False)

    def file(self, session: str) -> str:
        content = f"synthetic render for {session}".encode("utf-8")
        metadata = self.backend.store_artifact(
            workspace_id=WORKSPACE, owner_type="uploaded_reference", owner_id=session,
            artifact_kind="uploaded_reference_1", filename=FILENAME, content_type="image/png", content=content,
        )
        storage = self.storage(OWNER)
        with storage.connection() as connection:
            storage._execute_upsert_object_file_artifact(
                connection, "uploaded_reference", session, "uploaded_reference_1", FILENAME, "image/png", metadata)
            connection.commit()
        self.keys[session] = metadata.storage_key
        return metadata.storage_key

    def version_file(self, run_id: str) -> None:
        """The workbook stored for a publication version, owned by its run as the app's publisher stores it."""
        metadata = self.backend.store_artifact(
            workspace_id=WORKSPACE, owner_type="generated_quote_version", owner_id=run_id,
            artifact_kind="quotation_xlsx", filename="quotation.xlsx", content_type="application/octet-stream",
            content=f"synthetic workbook for {run_id}".encode("utf-8"),
        )
        storage = self.storage(OWNER)
        with storage.connection() as connection:
            storage._execute_upsert_object_file_artifact(
                connection, "generated_quote_version", run_id, "quotation_xlsx", "quotation.xlsx",
                "application/octet-stream", metadata)
            connection.commit()

    def runtime_sql(self, statement: str, params: tuple) -> None:
        with self.storage(OWNER).connection() as connection:
            connection.execute(statement, params)
            connection.commit()

    def superuser_sql(self, statement: str, params: tuple) -> None:
        with self.psycopg.connect(self.superuser_url, autocommit=True) as connection:
            connection.execute(statement, params)

    def edit_metadata(self, session: str, change: Any) -> None:
        storage = self.storage(OWNER)
        with storage.connection() as connection:
            row = connection.execute(
                "select metadata_json from sqag_quote_sessions where workspace_id = ? and session_id = ?",
                (WORKSPACE, session)).fetchone()
            metadata = json.loads(row["metadata_json"])
            change(metadata)
            connection.execute(
                "update sqag_quote_sessions set metadata_json = ? where workspace_id = ? and session_id = ?",
                (json.dumps(metadata), WORKSPACE, session))
            connection.commit()

    def run_row(self, run_id: str, session: str) -> None:
        self.runtime_sql(
            "insert into sqag_generation_runs (run_id, workspace_id, actor_tracking_id, actor_key_version, job_type, "
            "status, quote_session_id, started_at, evidence_schema_version, retention_expires_at, "
            "original_retention_expires_at) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (run_id, WORKSPACE, OWNER, "storage-v1", "quote_generation", "completed", session, APP_TIME, "v1",
             "2027-11-22T00:00:00Z", "2027-11-22T00:00:00Z"))

    def version_row(self, session: str, run_id: str) -> None:
        self.runtime_sql(
            "insert into sqag_quote_publication_versions (workspace_id, session_id, run_id, job_id, state, "
            "artifact_storage_mode, artifact_source, metadata_json, created_at, updated_at, retention_expires_at, "
            "original_retention_expires_at) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (WORKSPACE, session, run_id, "job-" + run_id[4:], "published", "object", "version", "{}", APP_TIME,
             APP_TIME, "2027-11-22T00:00:00Z", "2027-11-22T00:00:00Z"))

    def seed(self) -> None:
        for session in (CLEAN, DECOY_SAME_PREFIX, METADATA_MISMATCH, NO_OWNER, ORPHAN_VERSION, LEGAL_HOLD,
                        FILE_MISSING, FILE_DIFFERS, FILE_BAD_ROW, PUBLISHED):
            number = project_number("decoy" if session == DECOY_SAME_PREFIX else session[6:8])
            self.quote(session, number)
            self.file(session)
        self.quote(OTHER_WORKSPACE_SAME_PREFIX, project_number("c0"), workspace=OTHER_WORKSPACE)
        # Class 1: the stored metadata names another quote.
        self.edit_metadata(METADATA_MISMATCH, lambda m: m.update(session_id=session_id("c1", "f")))
        # Class 2: no owner recorded.
        self.edit_metadata(NO_OWNER, lambda m: m.pop("owner", None))
        # Class 3: a publication version whose generation run row is gone (never written here).
        self.version_row(ORPHAN_VERSION, RUN_ORPHAN)
        # Class 3: an enabled legal hold on the quote's generation run (only maintenance writes holds).
        self.run_row(RUN_HELD, LEGAL_HOLD)
        self.superuser_sql(
            "insert into sqag_legal_holds (hold_id, workspace_id, target_type, target_id, enabled, reason_code, "
            "actor_tracking_id, actor_key_version, created_at) values (%s, %s, %s, %s, 1, %s, %s, %s, %s)",
            ("hold-" + "c4" * 12, WORKSPACE, "generation_run", RUN_HELD, "case", ADMIN, "storage-v1", APP_TIME))
        # Class 4: the stored object is gone, or holds other bytes, or the file row names another key.
        del self.bucket.objects[self.keys[FILE_MISSING]]
        data, content_type, metadata = self.bucket.objects[self.keys[FILE_DIFFERS]]
        self.bucket.objects[self.keys[FILE_DIFFERS]] = (b"other bytes", content_type, metadata)
        self.runtime_sql(
            "update sqag_object_artifacts set object_key_ref = ? where workspace_id = ? and owner_id = ?",
            (self.keys[FILE_BAD_ROW] + "-moved", WORKSPACE, FILE_BAD_ROW))
        # Published: the run, its publication version and the version's stored workbook, all present.
        self.run_row(RUN_PUBLISHED, PUBLISHED)
        self.version_row(PUBLISHED, RUN_PUBLISHED)
        self.version_file(RUN_PUBLISHED)
        # Class 3, workspace-wide: a dangling hold row blocks both quotes of its workspace.
        for session in (DANGLING_TARGET, DANGLING_OTHER):
            self.quote(session, project_number(session[6:8]), workspace=DANGLING_WORKSPACE)
        self.superuser_sql(
            "insert into sqag_legal_holds (hold_id, workspace_id, target_type, target_id, enabled, reason_code, "
            "actor_tracking_id, actor_key_version, created_at) values (%s, %s, %s, %s, 1, %s, %s, %s, %s)",
            ("hold-" + "d9" * 12, DANGLING_WORKSPACE, "generation_run", RUN_MISSING, "case", ADMIN, "storage-v1",
             APP_TIME))

    def created_on(self, session: str, workspace: str = WORKSPACE) -> str:
        with self.storage(OWNER, workspace=workspace).connection() as connection:
            row = connection.execute(
                "select metadata_json from sqag_quote_sessions where workspace_id = ? and session_id = ?",
                (workspace, session)).fetchone()
        return json.loads(row["metadata_json"])["created_at"][:10]

    def targets(self) -> list[dict[str, str]]:
        today = self.created_on(CLEAN)
        items = [{"ref": ref(s), "created_on": today, "project_number": project_number(s[6:8])}
                 for s, *_ in EXPECTED.values()]
        items.append({"ref": GONE_REF, "created_on": today, "project_number": project_number("c9")})
        return items


def require_postgres_service() -> None:
    if not all(os.getenv(name, "").strip() for name in POSTGRES_SERVICE_NAMES):
        if os.getenv("CI", "").strip().lower() == "true":
            raise AssertionError("CI must provide the disposable PostgreSQL service for the delete-block classifier")
        raise unittest.SkipTest("the disposable PostgreSQL service is not configured here; CI runs this test")


class FixtureDatabase(unittest.TestCase):
    """Builds one disposable database with every fixture; subclasses read or change it."""

    @classmethod
    def setUpClass(cls) -> None:
        require_postgres_service()
        from tests import disposable_database_mode as disposable

        cls.env_patch = mock.patch.dict(os.environ, APP_ENV)
        cls.env_patch.start()
        cls.database = disposable.DisposableDatabase(disposable.bootstrap_settings()).create()
        try:
            cls.app = AppQuotes(cls.database)
            cls.app.seed()
            cls.tmp = tempfile.TemporaryDirectory()
            cls.targets_path = write_targets(cls.tmp.name, targets_doc(cls.app.targets()))
            dangling = Path(cls.tmp.name) / "dangling"
            dangling.mkdir()
            cls.dangling_targets_path = write_targets(str(dangling), targets_doc(
                [{"ref": ref(DANGLING_TARGET), "created_on": cls.app.created_on(DANGLING_TARGET, DANGLING_WORKSPACE),
                  "project_number": project_number("d0")}], workspace=DANGLING_WORKSPACE))
        except BaseException:
            cls.database.drop()
            cls.env_patch.stop()
            raise

    @classmethod
    def tearDownClass(cls) -> None:
        cls.database.drop()
        cls.tmp.cleanup()
        cls.env_patch.stop()

    @classmethod
    def classify_env(cls, **extra: str) -> dict[str, str]:
        return {classify.DB_URL_ENV: cls.database.runtime_url, **R2_ENV, **extra}

    @classmethod
    def run_classifier(cls, *, connect: Any = None, targets: Path | None = None,
                       **extra_env: str) -> tuple[int, dict[str, Any], str]:
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            code = classify.main(
                ["--targets", str(targets or cls.targets_path), "--bucket", BUCKET],
                env=cls.classify_env(**extra_env),
                connect=connect,
                object_client_factory=lambda _env: cls.app.bucket,
            )
        printed = stdout.getvalue()
        return code, json.loads(printed), printed


class ClassifierOnAppRowsTests(FixtureDatabase):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.code, cls.report, cls.printed = cls.run_classifier(**{classify.CALLER_ENV: ADMIN})

    def sessions_by_target(self) -> dict[str, list[dict[str, Any]]]:
        names = list(EXPECTED) + ["gone"]
        return {name: item["sessions"] for name, item in zip(names, self.report["targets"])}

    def test_the_run_is_read_only_as_the_runtime_role_and_reads_live_s_hold_function(self) -> None:
        self.assertEqual((self.code, self.report["status"]), (0, "ok"), self.report)
        self.assertEqual(self.report["database"], {
            "session_role_is_runtime": True, "transaction_read_only": True,
            "hold_function_matches_migration": True, "legal_holds_readable": False,
        })
        self.assertEqual(self.report["object_store"], {"write_attempts_refused": 0})
        self.assertEqual(set(self.app.bucket.calls) - {"put_object"}, {"head_object", "get_object"})

    def test_each_class_is_named_and_the_clean_quote_is_deletable(self) -> None:
        found = self.sessions_by_target()
        for name, (_session, blocked_by, by_owner, by_admin) in EXPECTED.items():
            with self.subTest(name):
                self.assertEqual(len(found[name]), 1, found[name])
                item = found[name][0]
                self.assertEqual(item["blocked_by"], blocked_by, item)
                self.assertEqual((item["deletable_by_owner"], item["deletable_by_admin"]), (by_owner, by_admin), item)
                self.assertTrue(item["hold"]["breakdown_agrees"], item)

    def test_a_quote_that_is_already_gone_has_no_match(self) -> None:
        gone = self.report["targets"][-1]
        self.assertEqual((gone["prefix_matches"], gone["matches"], gone["sessions"]), (0, 0, []))

    def test_same_prefix_quotes_are_counted_but_only_full_matches_are_classified(self) -> None:
        clean = self.report["targets"][0]
        self.assertEqual(
            {key: clean[key] for key in ("prefix_matches", "created_on_matches", "project_number_matches",
                                         "matches", "other_workspace_prefix_matches", "metadata_unreadable")},
            {"prefix_matches": 2, "created_on_matches": 2, "project_number_matches": 1, "matches": 1,
             "other_workspace_prefix_matches": 1, "metadata_unreadable": 0},
        )

    def test_class_details_show_which_branch_and_which_file(self) -> None:
        found = self.sessions_by_target()
        clean = found["clean"][0]
        self.assertEqual((clean["metadata_valid"], clean["owner_present"], clean["owner_is_caller"]), (True, True, False))
        self.assertEqual(clean["files"], [{"owner_type": "uploaded_reference", "metadata_valid": True,
                                           "object": "matches", "head_matches": True}])
        self.assertFalse(any(clean["hold"]["branches"].values()))
        orphan = found["class 3 orphan publication version"][0]["hold"]
        self.assertEqual((orphan["function_blocked"], orphan.get("blocked_only_by_legal_holds_table")), (True, False))
        self.assertEqual([k for k, v in orphan["branches"].items() if v], ["publication_version"])
        held = found["class 3 legal hold row"][0]
        self.assertEqual((held["hold"]["function_blocked"], held["hold"].get("blocked_only_by_legal_holds_table")),
                         (True, True))
        self.assertEqual(held["related_rows"]["runs"], 1)
        self.assertEqual(found["class 4 stored file missing"][0]["files"][0]["object"], "missing")
        self.assertEqual(found["class 4 stored file differs"][0]["files"][0]["object"], "differs")
        bad_row = found["class 4 file row invalid"][0]["files"][0]
        self.assertEqual((bad_row["metadata_valid"], bad_row["object"]), (False, "not_checked"))
        published = found["published quote"][0]
        self.assertEqual(sorted((f["owner_type"], f["object"], f["head_matches"]) for f in published["files"]),
                         [("generated_quote_version", "matches", True), ("uploaded_reference", "matches", True)])
        self.assertEqual((published["related_rows"]["runs"], published["related_rows"]["publication_versions"]), (1, 1))
        self.assertFalse(any(published["hold"]["branches"].values()), published["hold"])
        self.assertIsNone(found["class 2 no owner"][0]["owner_is_caller"])

    def test_legal_holds_unread_are_reported_as_not_checked_never_as_false(self) -> None:
        # The runtime role cannot read sqag_legal_holds: the branch that reads only that table is not
        # evaluated (null), and every quote says its legal holds were not checked (G2 M1).
        for name, sessions in self.sessions_by_target().items():
            for item in sessions:
                with self.subTest(name):
                    self.assertIsNone(item["hold"]["branches"]["workspace_hold_rows"], item["hold"])
                    self.assertIs(item["hold"].get("legal_holds_checked", "missing"), False, item["hold"])

    def test_the_workspace_count_shows_how_many_quotes_the_hold_function_blocks(self) -> None:
        # Ten quotes in the fixture workspace; the orphan version and the legal hold block two.
        self.assertEqual(self.report.get("workspace", "missing"),
                         {"quotes": 10, "hold_blocked": 2, "hold_unanswered": 0})

    def test_a_dangling_hold_elsewhere_in_the_workspace_blocks_every_quote_and_says_so(self) -> None:
        # G2 probe P1: an enabled hold whose target run does not exist, on no row of this quote.
        code, report, printed = self.run_classifier(targets=self.dangling_targets_path)
        self.assertEqual((code, report["status"]), (0, "ok"), report)
        item = report["targets"][0]["sessions"][0]
        self.assertEqual(item["blocked_by"], ["hold:legal_holds_table"], item)
        self.assertIsNone(item["hold"]["branches"]["workspace_hold_rows"])
        self.assertEqual(report.get("workspace", "missing"), {"quotes": 2, "hold_blocked": 2, "hold_unanswered": 0})
        self.assertNotIn(DANGLING_WORKSPACE.lower(), printed.lower())
        breakdown = classify.HoldBreakdown.from_migrations(ROOT)
        with self.app.psycopg.connect(self.app.superuser_url) as connection:
            connection.read_only = True
            answers = breakdown.evaluate(connection, DANGLING_WORKSPACE, DANGLING_TARGET, legal_holds_readable=True)
        self.assertEqual([k for k, v in answers["branches"].items() if v], ["workspace_hold_rows"])
        from webapp import server as webapp

        for session in (DANGLING_TARGET, DANGLING_OTHER):
            with self.subTest(session[:8]):
                storage = self.app.storage(OWNER, workspace=DANGLING_WORKSPACE)
                self.assertFalse(storage.delete_quote_session(session))

    def test_a_hold_answer_that_is_not_true_or_false_is_unexplained_not_deletable(self) -> None:
        # The app refuses a non-boolean hold answer with 503 (server.py), so the report must not call it
        # deletable (G2 L1). The function's answer is replaced with NULL on the run's own connection.
        class NullHoldAnswer:
            def __init__(self, url: str) -> None:
                self._connection = classify.open_read_only_connection(url)

            def __getattr__(self, name: str) -> Any:
                return getattr(self._connection, name)

            def execute(self, statement: str, params: Any = None) -> Any:
                if statement.startswith("select public.sqag_quote_session_deletion_hold_blocked_v2("):
                    statement, params = "select null::boolean as blocked", None
                return self._connection.execute(statement, params)

        code, report, _printed = self.run_classifier(connect=NullHoldAnswer)
        self.assertEqual(code, 0, report)
        clean = report["targets"][0]["sessions"][0]
        self.assertIsNone(clean["hold"]["function_blocked"])
        self.assertEqual(clean["blocked_by"], ["hold:unexplained"], clean)
        self.assertEqual((clean["deletable_by_owner"], clean["deletable_by_admin"]), (False, False))

    def test_with_the_hold_table_readable_the_legal_hold_shows_on_its_branch(self) -> None:
        breakdown = classify.HoldBreakdown.from_migrations(ROOT)
        with self.app.psycopg.connect(self.app.superuser_url) as connection:
            connection.read_only = True
            answers = breakdown.evaluate(connection, WORKSPACE, LEGAL_HOLD, legal_holds_readable=True)
        self.assertEqual([k for k, v in answers["branches"].items() if v], ["run_graph"])

    def test_output_holds_no_id_title_customer_text_or_url(self) -> None:
        printed = self.printed.lower()
        planted = [CUSTOMER, TITLE, SHOW, FILENAME, BUCKET, WORKSPACE, OTHER_WORKSPACE, OWNER, ADMIN,
                   "canary-pn", "quote-", "run-", "hold-", "workspaces/", "http", "@", "example.test", "canary"]
        for value in planted:
            with self.subTest(value):
                self.assertNotIn(value.lower(), printed)

    def test_hashes_repeat_only_under_a_given_key(self) -> None:
        key = {classify.HASH_KEY_ENV: "k" * 32}
        first = self.run_classifier(**key)[1]["targets"][0]["sessions"][0]["id_hash"]
        second = self.run_classifier(**key)[1]["targets"][0]["sessions"][0]["id_hash"]
        unkeyed = self.run_classifier()[1]
        self.assertEqual(first, second)
        self.assertEqual(unkeyed["id_hash_scope"], "this_run")
        self.assertNotEqual(unkeyed["targets"][0]["sessions"][0]["id_hash"], first)

    def test_a_write_inside_the_run_fails(self) -> None:
        attempts: list[str] = []

        class WriteBeforeRollback:
            """The run's own connection: before the run rolls back, try to write in its transaction."""

            def __init__(self, url: str) -> None:
                self._connection = classify.open_read_only_connection(url)

            def __getattr__(self, name: str) -> Any:
                return getattr(self._connection, name)

            def rollback(self) -> None:
                for statement in (
                    "update sqag_quote_sessions set updated_at = updated_at",
                    "delete from sqag_quote_publication_versions",
                ):
                    try:
                        self._connection.execute("savepoint probe")
                        self._connection.execute(statement)
                        attempts.append("written")
                    except Exception as exc:  # the read-only refusal, by its PostgreSQL error name
                        attempts.append(type(exc).__name__)
                        self._connection.execute("rollback to savepoint probe")
                self._connection.rollback()

        code, report, _printed = self.run_classifier(connect=WriteBeforeRollback)
        self.assertEqual((code, report["status"]), (0, "ok"), report)
        self.assertEqual(attempts, ["ReadOnlySqlTransaction", "ReadOnlySqlTransaction"])


class ClassifierAgreesWithTheAppDeleteTests(FixtureDatabase):
    """The classifier's answer for each fixture, then the app's real delete path on the same rows."""

    def test_each_verdict_matches_what_the_app_delete_does(self) -> None:
        code, report, _printed = self.run_classifier()
        self.assertEqual(code, 0, report)
        from webapp import server as webapp

        def outcome(session: str, user_id: str, *, admin: bool) -> str:
            storage = self.app.storage(user_id, role="admin" if admin else "member")
            with mock.patch.object(webapp, "configured_object_storage_backend", return_value=self.app.backend):
                try:
                    return "deleted" if storage.delete_quote_session(session, allow_workspace_admin=admin) else "refused"
                except webapp.SqagStorageAccessError:
                    return "storage error"

        for (name, (session, _blocked, by_owner, by_admin)), target in zip(EXPECTED.items(), report["targets"]):
            with self.subTest(name):
                verdict = target["sessions"][0]
                self.assertEqual((verdict["deletable_by_owner"], verdict["deletable_by_admin"]), (by_owner, by_admin))
                if by_owner or not by_admin:
                    result = outcome(session, OWNER, admin=False)
                    self.assertEqual(result == "deleted", by_owner, result)
                if not by_owner:
                    result = outcome(session, ADMIN, admin=True)
                    self.assertEqual(result == "deleted", by_admin, result)


if __name__ == "__main__":
    unittest.main()
