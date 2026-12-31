"""Shared publication journeys; SQL always runs against a real database engine.

SQLite is the offline control only. The PostgreSQL suite supplies the migrated,
disposable CI database and authenticates as sqag_runtime, never a SQL recorder.
"""
import base64
import copy
import hashlib
import io
import os
import sqlite3
import struct
import subprocess
import sys
import tempfile
import zipfile
import zlib
from contextlib import ExitStack, contextmanager
from dataclasses import replace
from pathlib import Path
from unittest import mock

from tests import test_webapp as existing
from tests import test_object_storage_provider_config as provider
from webapp import object_storage

s = existing.webapp


class BoundedS3Client(provider.FakeS3Client):
    """The SDK boundary accepts only the adapter's known request shapes."""

    def put_object(self, **kwargs):
        if set(kwargs) != {"Bucket", "Key", "Body", "ContentType", "Metadata"}:
            raise AssertionError("Unexpected S3 upload request")
        if len(kwargs["Body"]) > 4 * 1024 * 1024:
            raise AssertionError("Synthetic object exceeds fixture bound")
        return super().put_object(**kwargs)

    def head_object(self, **kwargs):
        self._check_key_request(kwargs)
        return super().head_object(**kwargs)

    def get_object(self, **kwargs):
        self._check_key_request(kwargs)
        return super().get_object(**kwargs)

    def delete_object(self, **kwargs):
        self._check_key_request(kwargs)
        return super().delete_object(**kwargs)

    @staticmethod
    def _check_key_request(kwargs):
        if set(kwargs) != {"Bucket", "Key"}:
            raise AssertionError("Unexpected S3 object request")


class PublicationStorageCases:
    """Same assertions for both object adapters and both database engines."""

    @contextmanager
    def case(self, adapter):
        fixture = existing.WebappServerTest()
        fixture.setUp()
        with ExitStack() as stack:
            stack.callback(fixture.doCleanups)
            self.root = Path(stack.enter_context(tempfile.TemporaryDirectory(
                prefix="pub-", dir=existing.test_temp_root())))
            self.fixture = fixture
            self.session_id = "quote-publication-" + adapter
            # Subcases share the CI database, so each gets a fresh workspace.
            self.auth = fixture.platform_auth_session("workspace-publication-" + self.root.name)
            self.client = BoundedS3Client() if adapter == "s3" else None
            self.backend = (object_storage.S3CompatibleObjectStorageBackend(
                bucket="synthetic-publication", client=self.client) if self.client
                else s.InMemoryObjectStorageBackend())
            database_url = self.database_url or "sqlite:///" + (self.root / "db.sqlite3").as_posix()
            env = existing.isolated_env(**{
                **fixture.platform_launch_env(),
                **fixture.hosted_storage_env(SQAG_DATABASE_URL=database_url),
                "QUOTE_DATA_ROOT": str(self.root / "data"),
                "QUOTE_OUTPUT_ROOT": str(self.root / "out"),
                "QUOTE_TMP_ROOT": str(self.root / "scratch"),
                "QUOTE_LOG_ROOT": str(existing.ROOT / "_logs" / "app" / "publication-storage" / self.root.name),
            })
            stack.enter_context(mock.patch.dict(os.environ, env, clear=True))
            stack.enter_context(mock.patch.dict(s.JOBS, {}, clear=True))
            stack.enter_context(mock.patch.object(s, "read_dotenv_value", side_effect=existing.env_only_dotenv_value))
            stack.enter_context(mock.patch.object(s, "configured_object_storage_backend", return_value=self.backend))
            stack.enter_context(mock.patch.object(s, "validated_platform_auth_session", side_effect=lambda value: value))
            stack.enter_context(mock.patch.object(s.urllib.request, "urlopen", side_effect=AssertionError("External transport denied")))
            if self.database_url is None:
                s.apply_sqag_storage_migrations(database_url)
            self.storage = s.app_storage_for_auth_session(self.auth)
            if self.database_url:
                self.assertEqual(self.storage.database_family, "postgres_compatible")
                with self.storage.connection() as connection:
                    row = connection.execute("select session_user, current_user, current_setting('server_version_num') as version").fetchone()
                self.assertEqual((row["session_user"], row["current_user"]), ("sqag_runtime", "sqag_runtime"))
                self.assertEqual(int(row["version"]) // 10000, 17)
            self.payload = fixture._run466_payload(self.session_id, "Synthetic publication row", 0, quote_generated=False)
            existing.bind_database_publication_authority(self.storage, self.payload, suffix=adapter)
            self.storage.create_or_update_quote_session(copy.deepcopy(self.payload))
            self.outputs = {}
            self.generator = stack.enter_context(mock.patch.object(s.subprocess, "run", side_effect=fixture._run466_fake_generator(self.outputs)))
            self.runner = stack.enter_context(existing.LocalRunnerServer())
            yield

    def reopen(self):
        return s.app_storage_for_auth_session(self.auth)

    def metadata(self):
        return self.reopen()._read_quote_session_metadata(self.session_id)[0]

    def request(self, url, auth=True):
        headers = {"Cookie": f"{s.SESSION_COOKIE_NAME}={s.signed_cookie_value(self.auth)}"} if auth is True else None
        if isinstance(auth, dict):
            headers = {"Cookie": f"{s.SESSION_COOKIE_NAME}={s.signed_cookie_value(auth)}"}
        return existing.local_http_get_bytes(self.runner, url, headers=headers)

    def attempt(self, suffix, *, pdf=True, real_generator=False):
        job_id = "job-publication-" + suffix
        content = {"xlsx": ("PK-synthetic-workbook-" + suffix).encode(),
                   "pdf": b"%PDF-1.4\n% Synthetic publication PDF\n%%EOF\n"}
        self.outputs[job_id] = (content["xlsx"], content["pdf"] if pdf else None)
        with mock.patch.object(s.threading, "Thread") as thread:
            queued = s.create_job("generate_pdf" if pdf else "generate", copy.deepcopy(self.payload),
                auth_session=self.auth, requested_job_id=job_id)
            self.assertEqual(queued["status"], "running", queued)
            thread.return_value.start.assert_called_once_with()
            dispatch = thread.call_args.kwargs
        with ExitStack() as stack:
            if real_generator:
                from scripts import generate_quote
                def generate(command, **kwargs):
                    captured = io.StringIO()
                    with mock.patch.object(sys, "argv", ["generate_quote.py", *command[2:]]), mock.patch("sys.stdout", captured):
                        code = generate_quote.main()
                    path = self.root / "out" / job_id / "quotation.xlsx"
                    if path.exists():
                        content["xlsx"] = path.read_bytes()
                    return subprocess.CompletedProcess(command, code, stdout=captured.getvalue(), stderr="")
                stack.enter_context(mock.patch.object(s.subprocess, "run", side_effect=generate))
            dispatch["target"](*dispatch["args"])
        return job_id, s.get_job(job_id, self.auth), content

    def assert_downloads(self, result, content, *, pdf=True, projection_warning=False):
        self.assertEqual(result["status"], "completed", result)
        metadata = self.metadata()
        reopened = self.reopen().get_quote_session(self.session_id)
        self.assertEqual(metadata["publication"]["run_id"], result["generation_run_id"])
        for kind in (("xlsx", "pdf") if pdf else ("xlsx",)):
            exported = reopened["exports"][kind]
            expected_url = existing.expected_publication_url(metadata, kind, session_id=self.session_id,
                workspace_id=self.storage.workspace_id, owner_id=self.storage.user_id)
            self.assertEqual(exported["url"], expected_url)
            if projection_warning:
                self.assertIsNone(result["result"]["quote_session"]["exports"][kind]["url"])
                committed_file = next(item for item in result["result"]["committed_files"] if item["name"] == "quotation." + kind)
                self.assertEqual(committed_file["url"], expected_url)
            else:
                self.assertEqual(result["result"]["quote_session"]["exports"][kind]["url"], expected_url)
            self.assertEqual(self.request(expected_url), (200, content[kind]))
            self.assertIn(self.request(expected_url, auth=False)[0], {401, 403})
            outsider = self.fixture.platform_auth_session("workspace-publication-other")
            self.assertEqual(self.request(expected_url, auth=outsider)[0], 404)
            artifact = self.reopen().quote_session_export_artifact(self.session_id, kind)
            self.assertEqual(artifact["content"], content[kind])
            self.assertEqual(exported["sha256"], hashlib.sha256(content[kind]).hexdigest())
            self.assertEqual(exported["size_bytes"], len(content[kind]))
        if pdf:
            self.assertEqual(self.request(reopened["exports"]["pdf"]["view_url"]), (200, content["pdf"]))
        self.assertFalse((self.root / "out" / result["job_id"]).exists())
        self.assertFalse((self.root / "scratch" / result["job_id"]).exists())

    def test_first_pdf_after_real_generated_xlsx_survives_reopen(self):
        for adapter in ("memory", "s3"):
            with self.subTest(adapter=adapter), self.case(adapter):
                row = self.payload["line_items"][0]
                row.update(source_basis_line_id="operator-row", pricing_keyword="", price_mode="Priced", unit_price_override=25)
                row["pricing_authority"] = s.build_pricing_authority("manual", row, price=25,
                    reference_authority=s.exact_pricing_reference_authority(self.payload, auth_session=self.auth))
                self.payload["quote_session"]["draft_state"]["outputRows"] = [copy.deepcopy(row)]
                self.storage.create_or_update_quote_session(copy.deepcopy(self.payload))
                first_id, first, first_bytes = self.attempt("xlsx", pdf=False, real_generator=True)
                self.assert_downloads(first, first_bytes, pdf=False)
                with zipfile.ZipFile(io.BytesIO(first_bytes["xlsx"])) as workbook:
                    self.assertIsNone(workbook.testzip())
                    self.assertIn("xl/workbook.xml", workbook.namelist())
                self.assertIsNone(self.reopen().get_quote_session(self.session_id)["exports"]["pdf"]["url"])
                self.assertIsNone(self.reopen().quote_session_export_artifact(self.session_id, "pdf"))
                old_url = first["result"]["quote_session"]["exports"]["xlsx"]["url"]
                self.outputs.clear()
                second_id, second, second_bytes = self.attempt("first-pdf")
                self.assertNotEqual(first_id, second_id)
                self.assert_downloads(second, second_bytes)
                self.assertEqual(self.request(old_url)[0], 404)

    def test_precommit_failures_keep_previous_publication(self):
        for adapter in ("memory", "s3"):
            for failure in ("missing_staging", "invalid_metadata", "upload", "commit", "publication_commit"):
                with self.subTest(adapter=adapter, failure=failure), self.case(adapter):
                    _, prior, content = self.attempt("prior")
                    self.assert_downloads(prior, content)
                    prior_publication = copy.deepcopy(self.metadata()["publication"])
                    injected = []
                    with ExitStack() as stack:
                        if failure == "missing_staging":
                            original = s.DatabaseSqagStorage._stage_versioned_quote_publication
                            def missing(storage, payload, result, output_dir, *args, **kwargs):
                                injected.append(True)
                                (output_dir / "quotation.xlsx").unlink()
                                return original(storage, payload, result, output_dir, *args, **kwargs)
                            stack.enter_context(mock.patch.object(s.DatabaseSqagStorage, "_stage_versioned_quote_publication", new=missing))
                        elif failure in {"upload", "invalid_metadata"}:
                            original = self.backend.store_artifact
                            def upload(**kwargs):
                                if kwargs["owner_type"] == "generated_quote_version" and kwargs["artifact_kind"] == "pdf":
                                    injected.append(True)
                                    if failure == "upload":
                                        raise s.ObjectStorageContractError("Synthetic upload failure")
                                    return replace(original(**kwargs), size_bytes=1)
                                return original(**kwargs)
                            stack.enter_context(mock.patch.object(self.backend, "store_artifact", side_effect=upload))
                        else:
                            method = ("publish_quote_session_forensic_transaction" if failure == "publication_commit"
                                      else "_execute_stage_publication_version")
                            original = getattr(s.DatabaseSqagStorage, method)
                            def persist(storage, connection, *args, **kwargs):
                                result = original(storage, connection, *args, **kwargs)
                                injected.append(True)
                                # Actual SQL has executed; fail the following commit before
                                # it reaches the engine, keeping rollback/savepoints real.
                                original_commit = connection.commit
                                def fail_commit():
                                    connection.commit = original_commit
                                    raise s.ObjectStorageContractError("Synthetic commit failure")
                                connection.commit = fail_commit
                                return result
                            stack.enter_context(mock.patch.object(s.DatabaseSqagStorage, method, new=persist))
                        _, failed, _ = self.attempt("failed-" + failure)
                    self.assertTrue(injected)
                    self.assertEqual(failed["status"], "failed", failed)
                    self.assertFalse(failed["result"].get("files"))
                    for exported in failed["result"].get("quote_session", {}).get("exports", {}).values():
                        self.assertIsNone(exported.get("url"))
                        self.assertIsNone(exported.get("view_url"))
                    self.assertEqual(self.metadata()["publication"]["run_id"], prior_publication["run_id"])
                    with self.reopen().connection() as connection:
                        row = connection.execute("select count(*) as n from sqag_quote_publication_versions where workspace_id = ? and run_id = ? and state = ?",
                            (self.storage.workspace_id, failed["generation_run_id"], "published")).fetchone()
                    self.assertEqual(row["n"], 0)
                    self.assert_downloads(prior, content)

    def test_corrupt_object_body_and_remote_metadata_deny_download(self):
        for adapter in ("memory", "s3"):
            for damage in (("body", "remote_metadata") if adapter == "s3" else ("body",)):
                with self.subTest(adapter=adapter, damage=damage), self.case(adapter):
                    job_id, result, content = self.attempt("corrupt")
                    url = result["result"]["quote_session"]["exports"]["pdf"]["url"]
                    with self.storage.connection() as connection:
                        row = connection.execute("select * from sqag_object_artifacts where workspace_id = ? and owner_type = ? and owner_id = ? and artifact_kind = ?",
                            (self.storage.workspace_id, "generated_quote_version", result["generation_run_id"], "pdf")).fetchone()
                    key = row["object_key_ref"]
                    if self.client:
                        remote = self.client.objects[(self.backend.bucket, key)]
                        if damage == "body":
                            remote["body"] = b"!" * len(content["pdf"])
                        else:
                            remote["metadata"]["sqag-checksum-sha256"] = "0" * 64
                    else:
                        self.backend._objects[key] = b"!" * len(content["pdf"])
                    self.assertEqual(self.request(url)[0], 404)
                    self.assertIsNone(self.reopen().get_quote_session(self.session_id)["exports"]["pdf"]["url"])
                    projected = s.get_job(job_id, self.auth)
                    self.assertIsNone(projected["result"]["quote_session"]["exports"]["pdf"]["url"])

    def test_a_saved_edit_takes_the_files_away_and_a_catalogue_change_does_not(self):
        for adapter in ("memory", "s3"):
            for change in ("draft", "catalogue"):
                with self.subTest(adapter=adapter, change=change), self.case(adapter):
                    _, first, content = self.attempt("stale")
                    if change == "draft":
                        draft = self.payload["quote_session"]["draft_state"]
                        draft["outputRevision"] += 1
                        draft["outputRows"][0]["description"] = "Synthetic changed row"
                        self.storage.create_or_update_quote_session(copy.deepcopy(self.payload))
                    else:
                        reference = self.storage.pricing_reference_detail(self.payload["pricing_reference_id"], source="company")
                        reference["items"][0]["internal_cost"] += 1
                        self.storage.save_pricing_reference(reference)
                    if change == "catalogue":  # issued files stay (#167 row 12)
                        self.assert_downloads(first, content)
                        continue
                    url = first["result"]["quote_session"]["exports"]["pdf"]["url"]
                    self.assertEqual(self.request(url)[0], 404)
                    self.assertIsNone(self.reopen().get_quote_session(self.session_id)["exports"]["pdf"]["url"])

    def test_postcommit_projection_failure_keeps_committed_bytes(self):
        for adapter in ("memory", "s3"):
            with self.subTest(adapter=adapter), self.case(adapter):
                committed = []
                publish = s.DatabaseSqagStorage.publish_quote_session_forensic_transaction
                project = s.DatabaseSqagStorage.get_quote_session
                stage = s.DatabaseSqagStorage._stage_versioned_quote_publication
                def publish_during_save(storage, *args, **kwargs):
                    # Exercise the public storage API's publish=True branch.
                    # The worker normally defers publication to forensic finish.
                    kwargs["publish"] = True
                    return stage(storage, *args, **kwargs)
                def publish_then_break(storage, *args, **kwargs):
                    result = publish(storage, *args, **kwargs)
                    committed.append(True)
                    return result
                def projection(storage, *args, **kwargs):
                    if committed:
                        raise OSError("Synthetic projection failure")
                    return project(storage, *args, **kwargs)
                with mock.patch.object(s.DatabaseSqagStorage, "_stage_versioned_quote_publication", new=publish_during_save), mock.patch.object(s.DatabaseSqagStorage, "publish_quote_session_forensic_transaction", new=publish_then_break), mock.patch.object(s.DatabaseSqagStorage, "get_quote_session", new=projection):
                    _, result, content = self.attempt("projection")
                self.assertTrue(committed)
                self.assertEqual(result["status"], "completed", result)
                self.assertEqual(result["result"]["post_commit_projection"]["code"], "post_commit_projection_failed")
                self.assert_downloads(result, content, projection_warning=True)

    def test_database_engine_rejects_unknown_sql(self):
        with self.case("memory"):
            if self.database_url:
                import psycopg
                database_error = psycopg.Error
            else:
                database_error = sqlite3.DatabaseError
            with self.assertRaises(database_error):
                self.storage._run_storage_transaction(lambda connection: connection.execute(
                    "select fixture_value from sqag_unknown_publication_fixture"))
            # A fresh independent connection still reads the saved draft after rollback.
            self.assertEqual(self.reopen().get_quote_session(self.session_id)["session_id"], self.session_id)

    # --- #433: a quote made with a large record keeps its saved profile copy ---

    @staticmethod
    def synthetic_png_data_url(size_bytes):
        """A valid, uncompressed PNG of about size_bytes (deterministic pixels)."""
        width = 256
        height = max(1, (max(64, size_bytes - 120)) // (width * 3 + 1))
        raw = b"".join(b"\0" + bytes((row + column) % 251 for column in range(width * 3)) for row in range(height))
        def chunk(kind, data):
            return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
        png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
               + chunk(b"IDAT", zlib.compress(raw, 0)) + chunk(b"IEND", b""))
        return "data:image/png;base64," + base64.b64encode(png).decode("ascii")

    @contextmanager
    def large_record_case(self, adapter, *, profile_logo=0, quote_logo=0, rows=0, row_text=700):
        """A publication case whose generation record is too big to keep the profile copy inline."""
        profile_logo_url = self.synthetic_png_data_url(profile_logo) if profile_logo else ""
        original_profile = existing.workspace_profile_with_layout
        def profile_with_logo(profile_id="workspace-profile"):
            profile = original_profile(profile_id)
            if profile_logo_url:
                profile["defaults"]["company"]["logo_data_url"] = profile_logo_url
            return profile
        with mock.patch.object(existing, "workspace_profile_with_layout", side_effect=profile_with_logo), self.case(adapter):
            draft = self.payload["quote_session"]["draft_state"]
            if profile_logo_url:
                self.payload["company"]["logo_data_url"] = profile_logo_url
            if quote_logo:
                quote_logo_url = self.synthetic_png_data_url(quote_logo)
                self.payload["company"]["logo_data_url"] = quote_logo_url
                draft["quoteDetails"]["company"]["logo_data_url"] = quote_logo_url
                draft["quoteDetails"]["commercial_snapshot"]["presence"]["logo"] = "captured"
            if rows:
                draft["outputRows"] = [{**copy.deepcopy(draft["outputRows"][0]), "description": f"Synthetic row {n} " + "x" * row_text}
                                       for n in range(rows)]
                self.payload["line_items"] = [{**copy.deepcopy(self.payload["line_items"][0]),
                                               "description": f"Synthetic row {n} " + "x" * row_text} for n in range(rows)]
            self.storage.create_or_update_quote_session(copy.deepcopy(self.payload))
            yield

    def run_evidence(self, run_id):
        with self.reopen().connection() as connection:
            rows = connection.execute(
                "select evidence_type, evidence_json from sqag_generation_evidence where workspace_id = ? and run_id = ?",
                (self.storage.workspace_id, run_id)).fetchall()
        evidence = {}
        for row in rows:
            evidence.setdefault(row["evidence_type"], []).append(str(row["evidence_json"]))
        return evidence

    def assert_saved_profile_copy(self, result, *, kept):
        evidence = self.run_evidence(result["generation_run_id"])
        self.assertEqual(len(evidence["generation_manifest"]), 1)
        manifest_body = evidence["generation_manifest"][0]
        self.assertLessEqual(len(manifest_body.encode("utf-8")), s.MAX_GENERATION_MANIFEST_BYTES)
        copies = evidence.get(s.PUBLICATION_AUTHORITY_EVIDENCE_TYPE, [])
        self.assertEqual(len(copies), 1 if kept else 0)
        for body in copies:
            self.assertLessEqual(len(body.encode("utf-8")), s.MAX_PUBLICATION_AUTHORITY_BYTES)
        if kept:
            self.assertTrue(s.json.loads(manifest_body)["profile"]["snapshot"]["snapshot_compacted"])

    @contextmanager
    def compaction_logs(self):
        logged = []
        write_log = s.write_local_log
        def capture(event, details, *args, **kwargs):
            if event == "forensic_manifest_compacted":
                logged.append(copy.deepcopy(details))
            return write_log(event, details, *args, **kwargs)
        with mock.patch.object(s, "write_local_log", side_effect=capture):
            yield logged

    def assert_copy_logged(self, logs, *, kept):
        """The compaction log reports a copy only when the run stored one."""
        self.assertEqual([details.get("profile_copy_kept") for details in logs], [kept])
        self.assertNotIn("data:image", s.json.dumps(logs))

    def assert_files_available(self, content, step):
        """Owner and a second admin keep both files; everyone else is refused as before."""
        metadata = self.metadata()
        storage = self.reopen()
        proof = metadata["publication"]["proof"]["profile"]
        self.assertEqual(storage.historical_publication_profile(metadata), proof, step)
        admin = self.fixture.platform_auth_session(self.storage.workspace_id, "admin", "platform-user-other")
        member = self.fixture.platform_auth_session(self.storage.workspace_id, "member", "platform-user-third")
        outsider = self.fixture.platform_auth_session("workspace-publication-other")
        for who, auth in (("owner", True), ("admin", admin)):
            code, body = self.request("/api/quote-sessions/" + self.session_id, auth=auth)
            self.assertEqual(code, 200, (step, who))
            reopened = s.json.loads(body)["quote_session"]
            self.assertTrue(reopened["status"]["quote_generated"], (step, who))
            _, listed = self.request("/api/quote-sessions", auth=auth)
            entry = next(item for item in s.json.loads(listed)["quote_sessions"] if item["session_id"] == self.session_id)
            for kind in ("xlsx", "pdf"):
                expected_url = existing.expected_publication_url(metadata, kind, session_id=self.session_id,
                    workspace_id=self.storage.workspace_id, owner_id=self.storage.user_id)
                self.assertEqual(reopened["exports"][kind]["url"], expected_url, (step, who, kind))
                self.assertEqual(entry["exports"][kind]["availability"], "available", (step, who, kind))
                self.assertEqual(self.request(expected_url, auth=auth), (200, content[kind]), (step, who, kind))
        expected_url = existing.expected_publication_url(metadata, "xlsx", session_id=self.session_id,
            workspace_id=self.storage.workspace_id, owner_id=self.storage.user_id)
        self.assertEqual(self.request("/api/quote-sessions/" + self.session_id, auth=member)[0], 404, step)
        self.assertEqual(self.request(expected_url, auth=member)[0], 404, step)
        self.assertEqual(self.request(expected_url, auth=outsider)[0], 404, step)
        self.assertIn(self.request(expected_url, auth=False)[0], {401, 403}, step)

    def change_saved_profile(self, change):
        profile_id = self.payload["profile_id"]
        current = self.storage._read_payload("sqag_profiles", "profile_id", profile_id)
        detail = self.storage.profile_detail(profile_id)
        body = {key: copy.deepcopy(value) for key, value in detail.items() if key != "source"}
        change(body)
        self.storage.save_profile(body, operation="update", revision=current["_revision"])

    def set_profile_access(self, access):
        """Only the offline access mapping sets this; no screen does."""
        profile_id = self.payload["profile_id"]
        with self.storage.connection() as connection:
            row = connection.execute("select payload_json from sqag_profiles where workspace_id = ? and profile_id = ?",
                                     (self.storage.workspace_id, profile_id)).fetchone()
            profile = s.json.loads(row["payload_json"])
            if access is None:
                profile.pop("_access", None)
            else:
                profile["_access"] = access
            connection.execute("update sqag_profiles set payload_json = ? where workspace_id = ? and profile_id = ?",
                               (s.json.dumps(profile), self.storage.workspace_id, profile_id))
            connection.commit()

    def replace_layout_workbook(self, body):
        buffer = io.BytesIO()
        with zipfile.ZipFile(existing.KONCEPT_LAYOUT) as source, zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as target:
            for item in source.infolist():
                target.writestr(item.filename, source.read(item.filename))
            target.comment = b"synthetic layout change"
        body["_pack_assets"] = s.normalize_profile_pack_assets({"pack": {"quotation_layout": {
            "filename": "quotation-layout.xlsx",
            "data_url": "data:application/vnd.openxmlformats-officedocument.spreadsheetml.sheet;base64,"
                        + base64.b64encode(buffer.getvalue()).decode("ascii")}}}, {})

    def test_large_logo_quote_keeps_files_after_profile_changes(self):
        """Closure matrix rows list/reopen/download/view x every profile change, for the 950 KB logo."""
        steps = (
            ("profile renamed", lambda: self.change_saved_profile(lambda body: body.update(label="Synthetic renamed profile"))),
            ("company name edited", lambda: self.change_saved_profile(
                lambda body: body["defaults"]["company"].update(name="Synthetic Other Pte"))),
            ("logo replaced", lambda: self.change_saved_profile(
                lambda body: body["defaults"]["company"].update(logo_data_url=self.synthetic_png_data_url(2000)))),
            ("saved with the same content", lambda: self.change_saved_profile(lambda body: None)),
            ("layout workbook replaced", lambda: self.change_saved_profile(self.replace_layout_workbook)),
            ("profile hidden by the access mapping", lambda: self.set_profile_access(
                {"version": 1, "owner_user_id": "platform-user-elsewhere", "visibility": "user"})),
            ("profile deleted", lambda: (self.set_profile_access(None), self.storage.delete_profile(
                self.payload["profile_id"],
                revision=self.storage._read_payload("sqag_profiles", "profile_id", self.payload["profile_id"])["_revision"]))),
        )
        for adapter in ("memory", "s3"):
            with self.subTest(adapter=adapter), self.large_record_case(adapter, profile_logo=950_000):
                _, result, content = self.attempt("large-logo")
                self.assertEqual(result["status"], "completed", result)
                self.assert_saved_profile_copy(result, kept=True)
                self.assert_files_available(content, "generated")
                for step, change in steps:
                    change()
                    self.assert_files_available(content, step)

    def test_large_record_states_keep_a_provable_profile_copy(self):
        """Regression guard: every way a record gets too big keeps a copy that still proves the files."""
        table = (
            # (state, large_record_case kwargs, copy kept)
            ("small logo", {"profile_logo": 19_000}, False),
            ("profile logo at the 2 MiB limit", {"profile_logo": s.MAX_PROFILE_LOGO_BYTES - 4096}, True),
            ("quote's own large logo, profile has none", {"quote_logo": 790_000}, True),
            ("long quote rows", {"rows": 400}, True),
        )
        for state, kwargs, kept in table:
            with self.subTest(state=state), self.large_record_case("memory", **kwargs):
                with self.compaction_logs() as logs:
                    _, result, content = self.attempt("state")
                self.assertEqual(result["status"], "completed", result)
                self.assert_saved_profile_copy(result, kept=kept)
                if kept:
                    self.assert_copy_logged(logs, kept=True)
                self.storage.delete_profile(self.payload["profile_id"], revision=self.storage._read_payload(
                    "sqag_profiles", "profile_id", self.payload["profile_id"])["_revision"])
                self.assert_files_available(content, state + ", profile deleted")

    def inject_commit_failure(self, stack, method):
        original = getattr(s.DatabaseSqagStorage, method)
        def persist(storage, connection, *args, **kwargs):
            result = original(storage, connection, *args, **kwargs)
            original_commit = connection.commit
            def fail_commit():
                connection.commit = original_commit
                raise s.ObjectStorageContractError("Synthetic commit failure")
            connection.commit = fail_commit
            return result
        stack.enter_context(mock.patch.object(s.DatabaseSqagStorage, method, new=persist))

    def test_large_logo_failed_publication_keeps_no_copy(self):
        """Closure matrix publish rows: no copy without a publication; the previous one still proves."""
        def generation_failed(stack):
            stack.enter_context(mock.patch.object(s.subprocess, "run", side_effect=lambda command, **_kwargs:
                subprocess.CompletedProcess(command, 1, stdout="", stderr="Synthetic generator failure")))
        def upload_failed(stack):
            original_store = self.backend.store_artifact
            def upload(**kwargs):
                if kwargs["owner_type"] == "generated_quote_version" and kwargs["artifact_kind"] == "pdf":
                    raise s.ObjectStorageContractError("Synthetic upload failure")
                return original_store(**kwargs)
            stack.enter_context(mock.patch.object(self.backend, "store_artifact", side_effect=upload))
        def draft_conflict(stack):
            # The copy row is written in the publication transaction, then rolled back.
            original = s.DatabaseSqagStorage.publish_quote_session_forensic_transaction
            def conflict(storage, connection, *args, **kwargs):
                original(storage, connection, *args, **kwargs)
                raise s.PricingSelectionConflict([], {})
            stack.enter_context(mock.patch.object(s.DatabaseSqagStorage, "publish_quote_session_forensic_transaction", new=conflict))
        table = (
            # (failure, injector, earlier files still offered)
            ("generation failed", generation_failed, False),
            ("stage commit failed", lambda stack: self.inject_commit_failure(stack, "_execute_stage_publication_version"), True),
            ("upload failed", upload_failed, True),
            ("publication commit failed", lambda stack: self.inject_commit_failure(
                stack, "publish_quote_session_forensic_transaction"), True),
            ("draft changed during publication", draft_conflict, True),
        )
        for failure, inject, files_offered in table:
            with self.subTest(failure=failure), self.large_record_case("memory", profile_logo=950_000):
                with self.compaction_logs() as logs:
                    _, prior, content = self.attempt("prior")
                self.assert_saved_profile_copy(prior, kept=True)
                self.assert_copy_logged(logs, kept=True)
                with ExitStack() as stack, self.compaction_logs() as logs:
                    inject(stack)
                    _, failed, _ = self.attempt("failed")
                self.assertEqual(failed["status"], "failed", failed)
                self.assertEqual(self.run_evidence(failed["generation_run_id"]).get(s.PUBLICATION_AUTHORITY_EVIDENCE_TYPE, []), [])
                self.assert_copy_logged(logs, kept=False)
                self.assertEqual(self.metadata()["publication"]["run_id"], prior["generation_run_id"])
                self.storage.delete_profile(self.payload["profile_id"], revision=self.storage._read_payload(
                    "sqag_profiles", "profile_id", self.payload["profile_id"])["_revision"])
                if files_offered:
                    self.assert_files_available(content, failure + ", profile deleted")
                else:
                    # A failed generation already withdraws the earlier files (unchanged
                    # here); the earlier run's own copy still proves its profile.
                    metadata = self.metadata()
                    self.assertEqual(self.reopen().historical_publication_profile(metadata),
                                     metadata["publication"]["proof"]["profile"])
                # Deleting the quote leaves the run's evidence, copy included, to retention.
                self.assertTrue(self.reopen().delete_quote_session(self.session_id))
                self.assert_saved_profile_copy(prior, kept=True)

    def test_large_logo_committed_publication_keeps_copy_after_projection_failure(self):
        """Closure matrix publish row: projection failure after commit still keeps the copy."""
        with self.large_record_case("memory", profile_logo=950_000):
            committed = []
            publish = s.DatabaseSqagStorage.publish_quote_session_forensic_transaction
            project = s.DatabaseSqagStorage.get_quote_session
            stage = s.DatabaseSqagStorage._stage_versioned_quote_publication
            def publish_during_save(storage, *args, **kwargs):
                kwargs["publish"] = True
                return stage(storage, *args, **kwargs)
            def publish_then_break(storage, *args, **kwargs):
                result = publish(storage, *args, **kwargs)
                committed.append(True)
                return result
            def projection(storage, *args, **kwargs):
                if committed:
                    raise OSError("Synthetic projection failure")
                return project(storage, *args, **kwargs)
            with mock.patch.object(s.DatabaseSqagStorage, "_stage_versioned_quote_publication", new=publish_during_save), \
                    mock.patch.object(s.DatabaseSqagStorage, "publish_quote_session_forensic_transaction", new=publish_then_break), \
                    mock.patch.object(s.DatabaseSqagStorage, "get_quote_session", new=projection):
                _, result, content = self.attempt("projection")
            self.assertTrue(committed)
            self.assertEqual(result["result"]["post_commit_projection"]["code"], "post_commit_projection_failed")
            self.assert_saved_profile_copy(result, kept=True)
            self.storage.delete_profile(self.payload["profile_id"], revision=self.storage._read_payload(
                "sqag_profiles", "profile_id", self.payload["profile_id"])["_revision"])
            self.assert_files_available(content, "projection failure, profile deleted")

    def test_files_whose_run_kept_no_profile_copy_stay_when_that_profile_is_saved_again(self):
        """Invariant 7: no row over the bound, and the log says so. Then the profile that the quote and its proof name
        decides, and never what that profile holds now (#167 row 12)."""
        with self.large_record_case("memory", profile_logo=950_000), \
                mock.patch.object(s, "MAX_PUBLICATION_AUTHORITY_BYTES", 1024 * 1024):
            with self.compaction_logs() as logs:
                _, result, content = self.attempt("over-bound")
            self.assertEqual(result["status"], "completed", result)
            self.assert_saved_profile_copy(result, kept=False)
            self.assert_copy_logged(logs, kept=False)
            metadata = self.metadata()
            self.assertEqual(self.reopen().historical_publication_profile(metadata), {})
            urls = {kind: existing.expected_publication_url(metadata, kind, session_id=self.session_id,
                workspace_id=self.storage.workspace_id, owner_id=self.storage.user_id) for kind in ("xlsx", "pdf")}

            def offered():
                exports = self.reopen().get_quote_session(self.session_id)["exports"]
                self.assertEqual({kind: exports[kind]["url"] for kind in urls}, urls)
                for kind, url in urls.items():
                    self.assertEqual(self.request(url), (200, content[kind]))
            offered()
            self.change_saved_profile(lambda body: body.update(label="Synthetic renamed profile"))
            offered()
            finished = copy.deepcopy(self.payload)
            finished["quote_session"]["status"] = {"quote_generated": True}
            self.storage.create_or_update_quote_session(finished)
            offered()
