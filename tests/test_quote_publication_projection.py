"""Current publication projections use verified bytes and immutable comparisons."""
import copy
import hashlib
import http.client
import json
import os
import subprocess
import tempfile
import unittest
from contextlib import ExitStack, contextmanager
from pathlib import Path
from unittest import mock
from urllib.parse import urlsplit

from tests import test_webapp as existing

s = existing.webapp


class PublicationProjectionTest(unittest.TestCase):
    def setUp(self):
        self.fixture = existing.WebappServerTest()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def test_atomic_text_short_temp_names_survive_path_growth(self):
        # Retain the previous helper as the real-filesystem comparison control.
        QUOTE_SESSION_TRANSACTION_CONTEXT = s.QUOTE_SESSION_TRANSACTION_CONTEXT

        def retained_old_helper(path: Path, content: str) -> None:
            path.parent.mkdir(parents=True, exist_ok=True)
            descriptor, temporary_name = tempfile.mkstemp(
                prefix=f".{path.name}.",
                suffix=".tmp",
                dir=str(path.parent),
            )
            temporary_path = Path(temporary_name)
            transaction = QUOTE_SESSION_TRANSACTION_CONTEXT.get()
            if transaction is not None:
                transaction.track_temporary_file(temporary_path)
            try:
                with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
                    handle.write(content)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temporary_path, path)
            finally:
                if temporary_path.exists():
                    temporary_path.unlink()

        with tempfile.TemporaryDirectory(prefix="atomic-text-", dir=existing.test_temp_root()) as temporary:
            root = Path(temporary)
            if os.name == "nt":
                # Match the observed staging-directory geometry, without a path alias.
                padding = 230 - len(str(root)) - 1
                self.assertGreater(padding, 0)
                self.assertLessEqual(padding, 255)
                parent = root / ("p" * padding)
                parent.mkdir()
                target = parent / "draft-files.json"
            else:
                # Exercise the same basename growth against the actual component limit.
                component_limit = os.pathconf(root, "PC_NAME_MAX")
                self.assertGreaterEqual(component_limit, 64)
                parent = root
                target = parent / (("d" * (component_limit - 12)) + ".json")
            original = b"synthetic original bytes\n"
            replacement = "synthetic replacement \u03a9\n"
            target.write_bytes(original)
            created = []
            real_mkstemp = tempfile.mkstemp

            def observe_mkstemp(*args, **kwargs):
                descriptor, name = real_mkstemp(*args, **kwargs)
                created.append(Path(name))
                return descriptor, name

            old_failure = None
            with mock.patch.object(tempfile, "mkstemp", side_effect=observe_mkstemp):
                try:
                    retained_old_helper(target, replacement)
                except OSError as error:
                    old_failure = error
                    self.assertEqual(target.read_bytes(), original)
                    self.assertEqual(created, [])
                else:
                    # Long-path-capable hosts may legitimately support the old name.
                    self.assertEqual(target.read_bytes(), replacement.encode("utf-8"))
                    self.assertEqual(len(created), 1)
                    self.assertEqual(created[0].parent, parent)
                    self.assertFalse(created[0].exists())
                self.assertEqual(list(parent.iterdir()), [target])
                target.write_bytes(original)
                created.clear()
                s.atomic_write_text(target, replacement)
            self.assertEqual(target.read_bytes(), replacement.encode("utf-8"))
            self.assertEqual(len(created), 1)
            self.assertEqual(created[0].parent, parent)
            self.assertFalse(created[0].exists())
            self.assertLessEqual(len(created[0].name), 32)
            self.assertEqual(list(parent.iterdir()), [target])
            print(json.dumps({
                "event": "atomic_temp_name_comparison", "old_failed": old_failure is not None,
                "old_error_class": type(old_failure).__name__ if old_failure is not None else None,
                "old_errno": old_failure.errno if old_failure is not None else None,
                "old_filename_characters": len(old_failure.filename) if old_failure is not None and isinstance(old_failure.filename, str) else None,
                "new_succeeded": True, "same_parent": True,
                "new_filename_characters": len(str(created[0])),
                "destination_characters": len(str(target)),
            }))

    def test_atomic_text_replace_failure_preserves_target_and_cleans_temp(self):
        with tempfile.TemporaryDirectory(prefix="atomic-replace-", dir=existing.test_temp_root()) as temporary:
            root = Path(temporary)
            target = root / "state.json"
            original = b"synthetic existing state\n"
            replacement = "synthetic updated state \u03a9\n"
            target.write_bytes(original)
            transaction = s.LocalQuoteSessionTransaction(
                session_id="quote-atomic-replace", session_directory=root, initial_owner=True,
            )
            token = s.QUOTE_SESSION_TRANSACTION_CONTEXT.set(transaction)
            failure = OSError("synthetic replacement failure")
            temporary_paths = []

            def fail_replace(source, destination):
                source = Path(source)
                temporary_paths.append(source)
                self.assertEqual(source.parent, target.parent)
                self.assertEqual(Path(destination), target)
                self.assertEqual(source.read_bytes(), replacement.encode("utf-8"))
                if os.name == "posix":
                    self.assertEqual(source.stat().st_mode & 0o777, 0o600)
                raise failure

            try:
                with mock.patch.object(s.os, "replace", side_effect=fail_replace) as replace:
                    with self.assertRaises(OSError) as caught:
                        s.atomic_write_text(target, replacement)
                    replace.assert_called_once()
                self.assertIs(caught.exception, failure)
            finally:
                s.QUOTE_SESSION_TRANSACTION_CONTEXT.reset(token)
            self.assertEqual(target.read_bytes(), original)
            self.assertEqual(len(temporary_paths), 1)
            self.assertFalse(temporary_paths[0].exists())
            self.assertIn(transaction._path_key(temporary_paths[0]), transaction.owned_files)
            self.assertFalse(transaction.metadata_committed)
            self.assertEqual(list(root.iterdir()), [target])

    def test_local_staging_name_is_bounded_and_binds_exports_and_draft_files(self):
        with self.case("local"):
            metadata_before = copy.deepcopy(self.metadata())
            output = self.root / "staging-source"
            output.mkdir()
            contents = {"quotation.xlsx": b"PK synthetic staged workbook", "quotation.pdf": b"%PDF-1.4\n% synthetic staged PDF\n"}
            for filename, content in contents.items():
                (output / filename).write_bytes(content)
            result = {"status": "completed", "files": [{"name": name} for name in contents]}
            records = s.quote_session_draft_files({"draft_files": [{
                "session_file_key": "synthetic-render-key", "name": "synthetic-render.png", "type": "image/png", "data_url": existing.synthetic_image(),
            }]})
            self.assertEqual(len(records), 1)
            transaction = s.LocalQuoteSessionTransaction(
                session_id=self.session_id, session_directory=s.quote_session_dir(self.session_id), initial_owner=False,
            )
            created = []
            real_mkdir = Path.mkdir

            def observe_mkdir(path, *args, **kwargs):
                answer = real_mkdir(path, *args, **kwargs)
                if path.name.endswith(".staging") and not kwargs.get("exist_ok", False):
                    created.append((path, args, kwargs, path.stat().st_mode & 0o777))
                return answer

            token = s.QUOTE_SESSION_TRANSACTION_CONTEXT.set(transaction)
            try:
                with mock.patch.object(Path, "mkdir", new=observe_mkdir), mock.patch.object(
                    s.secrets, "token_urlsafe", wraps=s.secrets.token_urlsafe,
                ) as entropy:
                    staged = s.stage_local_quote_publication(
                        self.session_id, result, output, draft_file_records=records, transaction=transaction,
                    )
                entropy.assert_called_once_with(16)
            finally:
                s.QUOTE_SESSION_TRANSACTION_CONTEXT.reset(token)
            self.assertEqual(len(created), 1)
            staging, arguments, keywords, permissions = created[0]
            self.assertRegex(staging.name, r"^\.[A-Za-z0-9_-]{22}\.staging$")
            self.assertEqual(len(staging.name), 31)
            self.assertEqual(arguments, ())
            self.assertEqual(keywords, {"parents": False, "exist_ok": False})
            self.assertEqual(staging.parent, s.quote_session_publications_dir(self.session_id))
            final = staged["final_dir"]
            self.assertEqual(final.parent, staging.parent)
            self.assertEqual(final.name, staged["publication_id"])
            self.assertRegex(staged["publication_id"], r"^pub-[0-9a-f]{32}$")
            self.assertFalse(staging.exists())
            self.assertTrue(staged["draft_files_bound"])
            self.assertEqual(final.stat().st_mode & 0o777, permissions)
            self.assertIn(transaction._path_key(final), transaction.created_directories)
            self.assertNotIn(transaction._path_key(staging), transaction.created_directories)
            for kind, filename in s.QUOTE_SESSION_EXPORT_KINDS.items():
                self.assertEqual((final / filename).read_bytes(), contents[filename])
                self.assertEqual(staged["exports"][kind]["publication_id"], staged["publication_id"])
                self.assertEqual(staged["exports"][kind]["size_bytes"], len(contents[filename]))
                self.assertEqual(staged["exports"][kind]["sha256"], hashlib.sha256(contents[filename]).hexdigest())
                self.assertIn(transaction._path_key(final / filename), transaction.owned_files)
            draft_path = final / s.QUOTE_SESSION_DRAFT_FILES_FILENAME
            self.assertEqual(json.loads(draft_path.read_text(encoding="utf-8")), records)
            self.assertIn(transaction._path_key(draft_path), transaction.owned_files)
            self.assertFalse(any(path.name.endswith(".tmp") for path in final.iterdir()))
            self.assertEqual(self.metadata(), metadata_before)
            self.assertFalse(transaction.metadata_committed)

    def test_local_staging_collision_and_copy_failure_preserve_prior_publication(self):
        with self.case("local"):
            _job_id, prior, content = self.publish("prior-staging")
            metadata_before = copy.deepcopy(self.metadata())
            directory = s.quote_session_dir(self.session_id)
            publications = s.quote_session_publications_dir(self.session_id)
            output = self.root / "replacement-source"
            output.mkdir()
            for filename, value in {"quotation.xlsx": b"PK synthetic replacement", "quotation.pdf": b"%PDF-1.4 synthetic replacement"}.items():
                (output / filename).write_bytes(value)
            result = {"status": "completed", "files": [{"name": name} for name in s.QUOTE_SESSION_EXPORT_KINDS.values()]}
            collision = publications / ("." + "C" * 22 + ".staging")
            collision.mkdir()
            (collision / "sentinel.bin").write_bytes(b"synthetic existing staging bytes")
            real_copy = s.shutil.copy2
            for failure_mode, short_name in (("collision", "C" * 22), ("copy_failure", "F" * 22)):
                with self.subTest(failure_mode=failure_mode):
                    before = {path.relative_to(directory).as_posix(): path.read_bytes() for path in directory.rglob("*") if path.is_file()}
                    before_directories = {path.relative_to(directory).as_posix() for path in directory.rglob("*") if path.is_dir()}
                    transaction = s.LocalQuoteSessionTransaction(
                        session_id=self.session_id, session_directory=directory, initial_owner=False,
                    )
                    failure = OSError("synthetic copy failure")
                    copied = []

                    def fail_copy(source, destination, *args, **kwargs):
                        real_copy(source, destination, *args, **kwargs)
                        copied.append(Path(destination))
                        raise failure

                    token = s.QUOTE_SESSION_TRANSACTION_CONTEXT.set(transaction)
                    try:
                        with mock.patch.object(s.secrets, "token_urlsafe", return_value=short_name) as entropy:
                            if failure_mode == "collision":
                                with self.assertRaises(FileExistsError):
                                    s.stage_local_quote_publication(self.session_id, result, output, draft_file_records=[], transaction=transaction)
                            else:
                                with mock.patch.object(s.shutil, "copy2", side_effect=fail_copy) as copy_file:
                                    with self.assertRaises(OSError) as caught:
                                        s.stage_local_quote_publication(self.session_id, result, output, draft_file_records=[], transaction=transaction)
                                    self.assertIs(caught.exception, failure)
                                    copy_file.assert_called_once()
                            entropy.assert_called_once_with(16)
                    finally:
                        try:
                            s._remove_uncommitted_quote_session_transaction(transaction)
                        finally:
                            s.QUOTE_SESSION_TRANSACTION_CONTEXT.reset(token)
                    self.assertEqual({path.relative_to(directory).as_posix(): path.read_bytes() for path in directory.rglob("*") if path.is_file()}, before)
                    self.assertEqual({path.relative_to(directory).as_posix() for path in directory.rglob("*") if path.is_dir()}, before_directories)
                    self.assertEqual(self.metadata(), metadata_before)
                    self.assertFalse(transaction.metadata_committed)
                    if failure_mode == "copy_failure":
                        self.assertEqual(len(copied), 1)
                        self.assertFalse(copied[0].exists())
                        self.assertFalse((publications / ("." + short_name + ".staging")).exists())
            self.assertEqual((collision / "sentinel.bin").read_bytes(), b"synthetic existing staging bytes")
            for url, kind in zip(self.links(prior), ("xlsx", "pdf", "pdf")):
                self.assertEqual(self.request(url), (200, content[kind]))
    @contextmanager
    def case(self, mode):
        with tempfile.TemporaryDirectory(prefix="qp-", dir=existing.test_temp_root()) as temporary, ExitStack() as stack:
            root = Path(temporary)
            self.mode, self.root = mode, root
            self.session_id = "quote-projection-" + mode
            self.workspace = "workspace-projection-" + mode
            self.auth = self.fixture.platform_auth_session(self.workspace) if mode != "local" else None
            self.backend = s.InMemoryObjectStorageBackend()
            self.outputs = {}
            self.payload = self.fixture._run466_payload(self.session_id, "Synthetic original row", 0, quote_generated=False)
            env = existing.isolated_env(
                QUOTE_DATA_ROOT=str(root / "data"), QUOTE_OUTPUT_ROOT=str(root / "out"),
                QUOTE_TMP_ROOT=str(root / "tmp"),
                QUOTE_LOG_ROOT=str(existing.ROOT / "_logs" / "app" / "publication-projection" / root.name),
            )
            if self.auth:
                env.update(self.fixture.platform_launch_env())
                env.update(self.fixture.hosted_storage_env(
                    SQAG_DATABASE_URL="sqlite:///" + (root / "db.sqlite3").as_posix(),
                    SQAG_ARTIFACT_STORAGE_MODE=mode,
                ))
            stack.enter_context(mock.patch.dict(os.environ, env, clear=True))
            stack.enter_context(mock.patch.dict(s.JOBS, {}, clear=True))
            stack.enter_context(mock.patch.object(s, "read_dotenv_value", side_effect=existing.env_only_dotenv_value))
            stack.enter_context(mock.patch.object(s, "configured_object_storage_backend", return_value=self.backend))
            stack.enter_context(mock.patch.object(s, "validated_platform_auth_session", side_effect=lambda value: value))
            stack.enter_context(mock.patch.object(s.urllib.request, "urlopen", side_effect=AssertionError("EXTERNAL_NETWORK_DENIED")))
            self.generator = stack.enter_context(mock.patch.object(s.subprocess, "run", side_effect=self.fixture._run466_fake_generator(self.outputs)))
            if self.auth:
                s.apply_sqag_storage_migrations(env["SQAG_DATABASE_URL"])
                self.storage = s.app_storage_for_auth_session(self.auth)
                existing.bind_database_publication_authority(self.storage, self.payload, suffix="projection")
            else:
                self.storage = s.LocalSqagStorage()
            self.storage.create_or_update_quote_session(copy.deepcopy(self.payload))
            self.runner = stack.enter_context(existing.LocalRunnerServer())
            yield

    def headers(self, auth=None):
        auth = self.auth if auth is None else auth
        return {"Cookie": f"{s.SESSION_COOKIE_NAME}={s.signed_cookie_value(auth)}"} if auth else None

    def request(self, path, *, auth=None, unauthenticated=False):
        return existing.local_http_get_bytes(self.runner, path, headers=None if unauthenticated else self.headers(auth))

    def post_generate(self, job_id):
        headers = self.headers() or {}
        headers.update({"Content-Type": "application/json", "Idempotency-Key": job_id})
        headers[s.configured_csrf_header_name()] = s.csrf_token_for_cookie_header(headers.get("Cookie", ""))
        connection = http.client.HTTPConnection(*self.runner.server.server_address[:2], timeout=existing.LOCAL_READ_LIMIT_SECONDS)
        try:
            connection.request("POST", "/api/generate", body=json.dumps(self.payload), headers=headers)
            response = connection.getresponse()
            return response.status, response.read()
        finally:
            connection.close()

    def assert_public_privacy(self, body):
        for private in (b"_quote_publication_identity", b"_committed_quote_metadata", b"quote-publication-comparison-v1", b"commercial_state_digest", b"object_key_ref", b"content_blob"):
            self.assertNotIn(private, body)

    def metadata(self):
        return self.storage._read_quote_session_metadata(self.session_id)[0] if self.auth else s.read_quote_session_metadata(self.session_id)

    def publish(self, suffix="first", *, pdf=True):
        job_id = "job-projection-" + self.mode + "-" + suffix
        content = {"xlsx": ("PK-synthetic-xlsx-" + suffix).encode(), "pdf": ("%PDF-synthetic-" + suffix).encode()}
        self.outputs[job_id] = (content["xlsx"], content["pdf"] if pdf else None)
        with mock.patch.object(s.threading, "Thread") as thread:
            queued = s.create_job("generate_pdf", copy.deepcopy(self.payload), auth_session=self.auth, requested_job_id=job_id)
            self.assertEqual(queued["status"], "running", queued)
            thread.return_value.start.assert_called_once_with()
            call = thread.call_args.kwargs
        after_commit = False
        post_commit_pdf_reads = []
        original_finish = s.finish_generation_forensics
        storage_type = type(self.storage)
        original_resolve = storage_type.quote_session_export_artifact
        def finish(*args, **kwargs):
            nonlocal after_commit
            completed = original_finish(*args, **kwargs)
            if kwargs.get("publication_storage") is not None and completed.get("status") == "completed":
                after_commit = True
            return completed
        def resolve(storage, session_id, kind, **kwargs):
            if after_commit and kind == "pdf":
                post_commit_pdf_reads.append(kind)
            return original_resolve(storage, session_id, kind, **kwargs)
        with mock.patch.object(s, "finish_generation_forensics", side_effect=finish), mock.patch.object(storage_type, "quote_session_export_artifact", new=resolve):
            call["target"](*call["args"])
        if self.auth:
            self.assertTrue(after_commit)
            self.assertEqual(post_commit_pdf_reads, [])
        immediate = copy.deepcopy(s.JOBS[job_id]["result"])
        if pdf:
            exported = immediate["quote_session"]["exports"]["pdf"]
            self.assertEqual(exported["filename"], "quotation.pdf")
            self.assertTrue(exported["verified"])
            self.assertEqual(exported["view_url"], exported["url"].replace("/download/pdf?", "/view/pdf?"))
            self.assertEqual(next(item for item in immediate["files"] if item["name"] == "quotation.pdf")["view_url"], exported["view_url"])
        result = s.get_job(job_id, self.auth)
        self.assertEqual(result["status"], "completed", result)
        return job_id, result, content

    def links(self, result):
        exports = result["result"]["quote_session"]["exports"]
        return [exports["xlsx"]["url"], exports["pdf"]["url"], exports["pdf"]["view_url"]]

    def assert_no_pdf(self, result):
        self.assertEqual(result["status"], "completed")
        exported = result["result"]["quote_session"]["exports"]["pdf"]
        self.assertIsNone(exported["url"])
        self.assertIsNone(exported["view_url"])
        self.assertFalse(exported["verified"])
        self.assertNotIn("quotation.pdf", [item["name"] for item in result["result"].get("files", [])])

    def test_versioned_generation_preserves_winning_draft_and_publication(self):
        for mode in ("local", "database", "object"):
            with self.subTest(mode=mode), self.case(mode):
                def detail():
                    return self.storage.get_quote_session(self.session_id, include_draft_state=True)

                def save(title, key):
                    current = detail()
                    patch = copy.deepcopy(self.payload["quote_session"])
                    patch["customer_summary"] = {"project_name": title}
                    patch["draft_files"] = [{
                        "session_file_key": key, "name": key + ".png", "type": "image/png",
                        "data_url": existing.SANITIZED_LOGO_DATA_URL,
                    }]
                    s.save_quote_session_from_browser({
                        **self.payload, "quote_session": patch,
                        "expected_draft_version": current["draft_version"],
                    }, self.storage)
                    return self.metadata(), detail()["draft_files"]

                save("Synthetic initial", "initial")
                self.payload["expected_draft_version"] = detail()["draft_version"]
                _job_id, current, content = self.publish("versioned")
                receipt = current["result"]["quote_session"]
                self.assertNotEqual(receipt["draft_version"], self.payload["expected_draft_version"])
                self.assertEqual(receipt["draft_version"], detail()["draft_version"])
                self.assertEqual(receipt["pricing_ledger"], detail()["pricing_ledger"])
                self.assertEqual(detail()["draft_files"][0]["session_file_key"], "initial")
                for url, kind in zip(self.links(current), ("xlsx", "pdf", "pdf")):
                    self.assertEqual(self.request(url), (200, content[kind]))

                # The direct route reaches the same worker with its original version.
                calls = self.generator.call_count
                code, body = self.post_generate("job-projection-direct-stale")
                self.assertEqual(code, 409, body)
                self.assertEqual(json.loads(body)["reason_code"], "quote_draft_stale")
                self.assertEqual(self.generator.call_count, calls)

                phases = [("after-admission", "generate")]
                if mode == "database":
                    phases.append(("before-stage-cas", "generate"))
                if mode != "local":
                    phases.append(("before-promotion", "generate_pdf"))
                for phase, job_type in phases:
                    with self.subTest(phase=phase):
                        self.payload["expected_draft_version"] = detail()["draft_version"]
                        job_id = "job-projection-" + phase
                        self.outputs[job_id] = (b"PK-synthetic-stale-xlsx", b"%PDF-synthetic-stale")
                        with mock.patch.object(s.threading, "Thread") as thread:
                            accepted = s.create_job(job_type, copy.deepcopy(self.payload), auth_session=self.auth, requested_job_id=job_id)
                            self.assertEqual(accepted["status"], "running")
                            replayed = s.create_job(job_type, copy.deepcopy(self.payload), auth_session=self.auth, requested_job_id=job_id)
                            self.assertEqual(replayed["status"], "running")
                            incompatible = {**self.payload, "expected_draft_version": "1" * 64}
                            self.assertEqual(s.create_job(job_type, incompatible, auth_session=self.auth, requested_job_id=job_id)["status"], "blocked")
                            thread.assert_called_once()
                            worker = thread.call_args.kwargs
                        winner = []
                        before = self.metadata()
                        original_generator = self.generator.side_effect
                        original_finish = s.finish_generation_forensics

                        def win():
                            self.assertEqual(self.metadata(), before, "Staging changed the current draft or publication")
                            winner.append(save("Synthetic winning " + phase, phase))

                        def generate(*args, **kwargs):
                            win()
                            return original_generator(*args, **kwargs)

                        def finish(*args, **kwargs):
                            if kwargs.get("publication_storage") is not None:
                                win()
                            return original_finish(*args, **kwargs)

                        with ExitStack() as stack:
                            if phase == "after-admission":
                                self.generator.side_effect = generate
                                stack.callback(setattr, self.generator, "side_effect", original_generator)
                            elif phase == "before-stage-cas":
                                stage = self.storage._execute_stage_publication_version

                                def stage_after_save(_storage, *args, **kwargs):
                                    win()
                                    return stage(*args, **kwargs)

                                stack.enter_context(mock.patch.object(type(self.storage), "_execute_stage_publication_version", new=stage_after_save))
                            else:
                                stack.enter_context(mock.patch.object(s, "finish_generation_forensics", side_effect=finish))
                            worker["target"](*worker["args"])
                        result = s.get_job(job_id, self.auth)
                        self.assertEqual(result["status"], "failed", result)
                        self.assertEqual(result["result"].get("reason_code"), "quote_draft_stale", result)
                        self.assertNotIn("files", result["result"])
                        self.assertNotIn("quote_session", result["result"])
                        self.assertEqual(winner, [(self.metadata(), detail()["draft_files"])])
                        if phase == "before-promotion":
                            version = self.storage._publication_version_row(result["result"]["generation_run_id"])
                            self.assertEqual(version["state"], "failed")
                            self.assertEqual(version["error_code"], "quote_draft_stale")

    def test_real_replacement_closes_both_kind_links_and_old_job_surfaces(self):
        for mode in ("local", "database", "object"):
            with self.subTest(mode=mode), self.case(mode):
                first_id, first, old_bytes = self.publish()
                old_urls = self.links(first)
                for url, kind in zip(old_urls, ("xlsx", "pdf", "pdf")):
                    self.assertRegex(url, r"\?publication=[0-9a-f]{64}$")
                    self.assertEqual(self.request(url), (200, old_bytes[kind]))
                stored_first = copy.deepcopy(s.JOBS[first_id])
                self.payload["quote_session"]["draft_state"]["outputRows"][0]["description"] = "Synthetic replacement row"
                self.payload["quote_session"]["draft_state"]["outputRevision"] = 1
                _second_id, second, new_bytes = self.publish("second-longer")
                for old_url in old_urls:
                    self.assertEqual(self.request(old_url)[0], 404)
                for url, kind in zip(self.links(second), ("xlsx", "pdf", "pdf")):
                    self.assertEqual(self.request(url), (200, new_bytes[kind]))
                    self.assertEqual(self.request(urlsplit(url).path), (200, new_bytes[kind]))
                with mock.patch.object(s.threading, "Thread") as worker, mock.patch.object(s, "begin_generation_forensics", side_effect=AssertionError("READ_MUST_NOT_WRITE")):
                    self.assert_no_pdf(s.get_job(first_id, self.auth))
                    self.assert_no_pdf(s.create_job("generate_pdf", copy.deepcopy(self.payload), auth_session=self.auth, requested_job_id=first_id))
                worker.assert_not_called()
                status, body = self.request("/api/jobs/" + first_id)
                self.assertEqual(status, 200)
                self.assert_no_pdf(json.loads(body))
                self.assertEqual(s.JOBS[first_id], stored_first)
                self.assertEqual(self.generator.call_count, 2)

    def save_result_that_lists_no_files(self, files):
        """Save a completed result that does not say which files it made, with the folder that holds them.

        The app's own results always list their files, so this checks the save's own rule, not a saved record.
        """
        output = self.root / "output-with-no-list"
        output.mkdir()
        for kind, content in files.items():
            (output / s.QUOTE_SESSION_EXPORT_KINDS[kind]).write_bytes(content)
        self.storage.create_or_update_quote_session(
            copy.deepcopy(self.payload), result={"status": "completed"}, output_dir=output,
        )

    def test_saving_a_result_that_lists_no_files_keeps_the_excel_in_its_folder(self):
        excel = b"PK-synthetic-xlsx-no-file-list"
        for mode in ("database", "object"):
            with self.subTest(mode=mode), self.case(mode):
                self.save_result_that_lists_no_files({"xlsx": excel})
                status, body = self.request("/api/quote-sessions/" + self.session_id)
                self.assertEqual(status, 200)
                shown = json.loads(body)["quote_session"]
                self.assertEqual(shown["exports"]["xlsx"]["filename"], "quotation.xlsx")
                self.assertEqual(shown["exports"]["xlsx"]["sha256"], hashlib.sha256(excel).hexdigest())
                self.assertEqual(shown["exports"]["xlsx"]["size_bytes"], len(excel))
                self.assertIs(shown["status"]["xlsx_exported"], True)
                self.assertIsNone(shown["exports"]["pdf"]["filename"])
                self.assertIs(shown["status"]["pdf_exported"], False)
                self.assertEqual(self.storage.quote_session_export_artifact(self.session_id, "xlsx")["content"], excel)

    def test_republishing_a_quote_exported_before_version_records_keeps_its_old_files(self):
        # Earlier releases kept one set of files per quote and named its run on the quote, with no version record.
        # The next publication writes that record itself ("legacy_current") so the old run's files stay readable.
        older = {"xlsx": b"PK-synthetic-xlsx-before-versions", "pdf": b"%PDF-synthetic-before-versions"}
        older_run = "run-before-version-records"
        for mode in ("database", "object"):
            with self.subTest(mode=mode), self.case(mode):
                self.save_result_that_lists_no_files(older)
                metadata = self.metadata()
                metadata["publication"].update(run_id=older_run, job_id="job-before-version-records")
                for kind in older:
                    metadata["exports"][kind]["run_id"] = older_run
                with self.storage.connection() as connection:
                    connection.execute(
                        "update sqag_quote_sessions set metadata_json = ? where workspace_id = ? and session_id = ?",
                        (json.dumps(metadata), self.workspace, self.session_id),
                    )
                    connection.commit()
                self.assertIsNone(self.storage._publication_version_row(older_run))
                for kind, content in older.items():
                    self.assertEqual(self.storage.quote_session_export_artifact(self.session_id, kind)["content"], content)

                _job_id, result, new = self.publish("second", pdf=False)

                self.assertEqual(self.request(self.links(result)[0]), (200, new["xlsx"]))
                self.assert_no_pdf(result)
                version = self.storage._publication_version_row(older_run)
                self.assertEqual((version["state"], version["artifact_source"]), ("superseded", "legacy_current"))
                reader = s.SupportForensicArtifactReader(
                    self.storage, feedback_id="feedback-older-export", session_id=self.session_id, reason_code="older-export",
                )
                reader.bind_run(older_run)
                for kind, content in older.items():
                    with self.subTest(mode=mode, old_file=kind):
                        old_file = self.storage._support_forensic_export_artifact(self.session_id, older_run, kind)
                        self.assertIsNotNone(old_file)
                        self.assertEqual(old_file["content"], content)
                        self.assertTrue(reader.verify_artifact({
                            "name": s.QUOTE_SESSION_EXPORT_KINDS[kind],
                            "sha256": hashlib.sha256(content).hexdigest(), "size_bytes": len(content),
                        }))

    def test_saved_edit_and_missing_or_corrupt_body_clear_current_pdf_everywhere(self):
        for mode in ("local", "database", "object"):
            for failure in ("edit", "missing", "corrupt"):
                with self.subTest(mode=mode, failure=failure), self.case(mode):
                    job_id, first, content = self.publish()
                    before = copy.deepcopy(s.JOBS[job_id])
                    metadata = self.metadata()
                    if failure == "edit":
                        self.payload["quote_session"]["draft_state"]["outputRows"][0]["description"] = "Substantively edited row"
                        self.payload["quote_session"]["draft_state"]["outputRevision"] = 1
                        self.storage.create_or_update_quote_session(copy.deepcopy(self.payload))
                    elif mode == "local":
                        path = s.quote_session_recorded_export_path(self.session_id, "pdf", metadata)
                        path.unlink() if failure == "missing" else path.write_bytes(b"corrupt synthetic body")
                    elif mode == "database":
                        with self.storage.connection() as connection:
                            if failure == "missing":
                                connection.execute("delete from sqag_quote_publication_artifacts where run_id = ? and artifact_kind = 'pdf'", (first["generation_run_id"],))
                            else:
                                connection.execute("update sqag_quote_publication_artifacts set content_blob = ? where run_id = ? and artifact_kind = 'pdf'", (b"corrupt synthetic body", first["generation_run_id"]))
                            connection.commit()
                    else:
                        with self.storage.connection() as connection:
                            row = connection.execute("select * from sqag_object_artifacts where owner_type = 'generated_quote_version' and owner_id = ? and artifact_kind = 'pdf'", (first["generation_run_id"],)).fetchone()
                        artifact = self.storage._object_metadata_from_row(row)
                        if failure == "missing":
                            self.backend.delete_artifact(artifact, workspace_id=self.storage.workspace_id)
                        else:
                            # Existing backend contract rejects checksum disagreement on retrieval.
                            self.backend._objects[artifact.storage_key] = b"corrupt synthetic body"
                    saved = self.storage.get_quote_session(self.session_id)
                    self.assertIsNone(saved["exports"]["pdf"]["url"])
                    self.assertIsNone(saved["exports"]["pdf"]["view_url"])
                    self.assertEqual(saved["exports"]["pdf"]["availability"], "unverified")
                    self.assertIsNone(saved["exports"]["pdf"]["missing"])
                    if failure != "edit":
                        self.assertTrue(saved["exports"]["xlsx"]["exists"])
                    self.assert_no_pdf(s.get_job(job_id, self.auth))
                    self.assert_no_pdf(s.create_job("generate_pdf", copy.deepcopy(self.payload), auth_session=self.auth, requested_job_id=job_id))
                    for url in self.links(first)[1:]:
                        self.assertEqual(self.request(url)[0], 404)
                    self.assertEqual(s.JOBS[job_id], before)
                    self.generator.assert_called_once()

    @contextmanager
    def own_pricing_reference(self, mode):
        """A quote on a saved pricing reference: a local one too, so that it can be changed and deleted as an admin does."""
        with self.case(mode), tempfile.TemporaryDirectory(prefix="qp-prices-", dir=existing.test_temp_root()) as prices:
            if mode != "local":
                yield
                return
            with mock.patch.dict(os.environ, {s.LOCAL_PRICING_REFERENCES_ROOT_ENV_NAME: prices}):
                saved = self.storage.save_pricing_reference({**existing.workspace_pricing_reference("projection-prices"), "source": "local"})
                named = {"id": saved["id"], "source": "local"}
                self.payload.update(pricing_reference_id=saved["id"], pricing_reference_source="local",
                                    pricing_reference={**self.payload["pricing_reference"], **named, "digest_sha256": saved["digest_sha256"]})
                self.payload["quote_session"]["draft_state"]["quoteDetails"]["commercial_snapshot"]["pricing_basis"].update(
                    named, digest=saved["digest_sha256"], currency=saved["currency"])
                self.storage.create_or_update_quote_session(copy.deepcopy(self.payload))
                yield

    def saved_reference(self):
        detail, revision = self.storage.admin_pricing_reference_detail(self.payload["pricing_reference_id"], source=self.payload["pricing_reference_source"])
        return detail, revision

    def change_reference(self, change):
        detail, _revision = self.saved_reference()
        reference = {key: copy.deepcopy(value) for key, value in detail.items() if key not in ("digest_sha256", "source")}
        change(reference)
        self.storage.save_pricing_reference(reference)

    def change_an_item(self):
        before = self.saved_reference()[0]["digest_sha256"]
        self.change_reference(lambda reference: reference["items"][0].update(internal_cost=77, description="Synthetic changed item"))
        self.assertNotEqual(self.saved_reference()[0]["digest_sha256"], before)

    def delete_reference(self):
        self.assertTrue(self.storage.delete_pricing_reference(
            self.payload["pricing_reference_id"], source=self.payload["pricing_reference_source"], save_revision=self.saved_reference()[1]))
        self.assertIsNone(self.saved_reference()[0])

    def save_profile_again(self):
        profile_id = self.payload["profile_id"]
        body = {key: copy.deepcopy(value) for key, value in self.storage.profile_detail(profile_id).items() if key != "source"}
        body["defaults"]["company"]["name"] = "Synthetic Renamed Pte Ltd"
        self.storage.save_profile(body, operation="update", revision=self.storage._read_payload("sqag_profiles", "profile_id", profile_id)["_revision"])

    def assert_issued_files(self, links, content, why):
        """The Dashboard, the opened quote and each link give the files as they were issued."""
        for answer in (self.storage.get_quote_session(self.session_id), self.storage.list_quote_sessions()[0]):
            exports = answer["exports"]
            self.assertEqual([exports["xlsx"]["url"], exports["pdf"]["url"], exports["pdf"]["view_url"]], links, why)
            self.assertEqual([exports[kind]["availability"] for kind in content], ["available"] * 2, why)
            self.assertEqual((answer["status"]["quote_generated"], answer["status"]["draft_modified"]), (True, False), why)
        for url, kind in zip(links, ("xlsx", "pdf", "pdf")):
            self.assertEqual(self.request(url), (200, content[kind]), (why, url))

    def test_a_finished_quotes_files_stay_as_issued_when_its_pricing_reference_changes_or_goes(self):
        for mode in ("local", "database", "object"):
            with self.subTest(mode=mode), self.own_pricing_reference(mode):
                _job_id, first, content = self.publish()
                links = self.links(first)
                for why, change in (("nothing changed", lambda: None), ("an item changed", self.change_an_item),
                                    ("the pricing reference deleted", self.delete_reference)):
                    change()
                    self.assert_issued_files(links, content, why)
                # What staff change themselves still puts the files out of date.
                self.payload["quote_session"]["draft_state"]["outputRows"][0]["description"] = "Substantively edited row"
                self.payload["quote_session"]["draft_state"]["outputRevision"] = 1
                self.storage.create_or_update_quote_session(copy.deepcopy(self.payload))
                edited = self.storage.get_quote_session(self.session_id)
                self.assertEqual((edited["status"]["quote_generated"], edited["status"]["draft_modified"]), (False, True))
                for url in links:
                    self.assertEqual(self.request(url)[0], 404)

    def test_a_quote_that_names_another_pricing_reference_or_profile_loses_its_files(self):
        """Only the names count: the stored quote and a save that names another one are refused, also when nothing else changed."""
        for mode in ("local", "database"):
            with self.subTest(mode=mode), self.own_pricing_reference(mode):
                _job_id, first, content = self.publish()
                links, stored = self.links(first), self.metadata()
                self.payload["quote_session"]["status"] = {"quote_generated": True}
                reader = (s, "read_quote_session_metadata") if mode == "local" else (type(self.storage), "_read_quote_session_metadata")
                for part, other in (("pricing_reference", {"id": "another-reference"}), ("pricing_reference", {"source": "bundled"}),
                                    ("quote_company_profile", {"id": stored["quote_company_profile"]["id"] + "-other"})):
                    named = {**stored, part: {**stored[part], **other}}
                    with self.subTest(part=part, other=other), mock.patch.object(*reader, return_value=named if mode == "local" else (named, [])):
                        self.assertIsNone(self.storage.quote_session_export_artifact(self.session_id, "xlsx", require_current_proof=True))
                self.assert_issued_files(links, content, "the quote as it was")
                payload = {**copy.deepcopy(self.payload), "profile_id": "another-profile"}
                self.storage.create_or_update_quote_session(payload)
                self.assertTrue(self.metadata()["exports"]["xlsx"]["stale"])
                self.assertEqual(self.request(links[0])[0], 404)

    def change_version(self, change):
        """What the record of the quote's run holds, changed by hand: nothing in the app does this."""
        key = (self.workspace, self.metadata()["publication"]["run_id"])
        with self.storage.connection() as connection:
            row = connection.execute("select metadata_json from sqag_quote_publication_versions where workspace_id = ? and run_id = ?", key).fetchone()
            version = json.loads(row["metadata_json"])
            change(version["publication"])
            connection.execute("update sqag_quote_publication_versions set metadata_json = ? where workspace_id = ? and run_id = ?", (json.dumps(version), *key))
            connection.commit()

    def forget_the_runs_profile(self):
        """As a run from before runs kept a copy of their company profile."""
        guard = "sqag_generation_evidence_guard_delete"
        with self.storage.connection() as connection:
            guarded = connection.execute("select sql from sqlite_master where type = 'trigger' and name = ?", (guard,)).fetchone()["sql"]
            connection.execute(f"drop trigger {guard}")
            forgotten = connection.execute("delete from sqag_generation_evidence where workspace_id = ? and run_id = ?", (self.workspace, self.metadata()["publication"]["run_id"]))
            self.assertTrue(forgotten.rowcount)
            connection.execute(guarded)
            connection.commit()
        self.assertEqual(self.storage.historical_publication_profile(self.metadata()), {})

    def test_a_run_that_names_another_company_profile_or_pricing_reference_gives_no_file(self):
        """The quote and its own proof agree, and the record of its run says otherwise (#167 row 21)."""
        for mode in ("database", "object"):
            with self.subTest(mode=mode), self.own_pricing_reference(mode):
                _job_id, first, content = self.publish()
                links, proof = self.links(first), self.metadata()["publication"]["proof"]
                for part, key, other in (("profile", "id", "company:another-profile"), ("profile", "source", "profile"),
                                         ("pricing_reference", "id", "another-reference"), ("pricing_reference", "source", "bundled")):
                    with self.subTest(part=part, key=key):
                        self.change_version(lambda publication: publication["proof"][part].update({key: other}))
                        for answer in (self.storage.get_quote_session(self.session_id), self.storage.list_quote_sessions()[0]):
                            self.assertEqual([answer["exports"][kind][link] for kind, link in (("xlsx", "url"), ("pdf", "url"), ("pdf", "view_url"))], [None] * 3)
                        self.assertEqual([self.request(url)[0] for url in links], [404] * 3)
                    self.change_version(lambda publication: publication.update(proof=copy.deepcopy(proof)))
                    self.assert_issued_files(links, content, "the run's record as it was")

    def test_a_run_that_names_the_same_ones_gives_its_files_whatever_else_its_record_lacks(self):
        """Each older shape of a finished quote keeps its files, also after both were changed in Settings (#167 row 21)."""
        def older_proof(publication):
            for field in ("quote_template", "admitted_draft_version", "app_release", "other_inputs_digest", "rich_text_digest"):
                publication["proof"].pop(field, None)
        shapes = {
            "no profile kept by the run": self.forget_the_runs_profile,
            "a proof from before it named the template and the release": lambda: self.change_version(older_proof),
            "other digests": lambda: self.change_version(lambda publication: [publication["proof"][part].update(digest="0" * 64) for part in ("profile", "pricing_reference")]),
            "no proof in the run's record": lambda: self.change_version(lambda publication: publication.pop("proof")),
        }
        for mode in ("database", "object"):
            for shape, make in shapes.items():
                with self.subTest(mode=mode, shape=shape), self.own_pricing_reference(mode):
                    _job_id, first, content = self.publish()
                    make()
                    self.assert_issued_files(self.links(first), content, shape)
                    self.change_an_item()
                    self.save_profile_again()
                    self.assert_issued_files(self.links(first), content, f"{shape}, and both changed in Settings")
                    self.delete_reference()
                    self.assert_issued_files(self.links(first), content, f"{shape}, and the pricing reference deleted")

    def test_invalid_query_and_wrong_kind_deny_before_artifact_fetch(self):
        for mode in ("local", "database", "object"):
            with self.subTest(mode=mode), self.case(mode):
                _job_id, first, content = self.publish()
                xlsx, pdf, inline = self.links(first)
                correct = urlsplit(pdf).query.split("=", 1)[1]
                invalid = ("", "xyz", correct.upper(), "f" * 64)
                target = type(self.storage)
                with mock.patch.object(target, "quote_session_export_artifact", wraps=self.storage.quote_session_export_artifact) as resolver:
                    for query in ("publication=", "publication=xyz", "publication=" + correct + "&publication=" + correct):
                        self.assertEqual(self.request(urlsplit(inline).path + "?" + query)[0], 404)
                    resolver.assert_not_called()
                if mode == "local":
                    body_owner, method = Path, "read_bytes"
                    original = Path.read_bytes
                    def forbid_body(path):
                        if path.name in s.QUOTE_SESSION_EXPORT_KINDS.values():
                            raise AssertionError("ARTIFACT_BODY_READ_DENIED")
                        return original(path)
                else:
                    body_owner, method = s.DatabaseSqagStorage, "_publication_version_artifact"
                    def forbid_body(*args, **kwargs):
                        raise AssertionError("ARTIFACT_BODY_READ_DENIED")
                with mock.patch.object(body_owner, method, new=forbid_body):
                    for value in invalid:
                        self.assertEqual(self.request(urlsplit(inline).path + "?publication=" + value)[0], 404)
                    self.assertEqual(self.request(urlsplit(inline).path + "?" + urlsplit(xlsx).query)[0], 404)
                self.assertEqual(self.request(inline), (200, content["pdf"]))

    def test_read_counts_lock_order_snapshot_privacy_and_list_share_facts(self):
        for mode in ("local", "database", "object"):
            with self.subTest(mode=mode), self.case(mode):
                job_id, first, _content = self.publish()
                target = type(self.storage)
                original = target.quote_session_export_artifact
                counts = []
                def resolve(storage, session_id, kind, **kwargs):
                    self.assertFalse(s.JOBS_LOCK.locked(), "Storage read inside JOBS_LOCK")
                    counts.append(kind)
                    return original(storage, session_id, kind, **kwargs)
                before = copy.deepcopy(s.JOBS[job_id])
                with mock.patch.object(target, "quote_session_export_artifact", new=resolve):
                    for operation in (
                        lambda: self.storage.get_quote_session(self.session_id),
                        lambda: self.storage.list_quote_sessions(),
                        lambda: s.get_job(job_id, self.auth),
                        lambda: s.create_job("generate_pdf", copy.deepcopy(self.payload), auth_session=self.auth, requested_job_id=job_id),
                    ):
                        counts.clear()
                        operation()
                        self.assertEqual(counts.count("pdf"), 1)
                    counts.clear()
                    snapshot = copy.deepcopy(before)
                    snapshot["_quote_publication_identity"]["pdf"] = ("wrong identity",)
                    view = s.QuotePublicationReadView(self.storage, job_snapshot=snapshot)
                    self.assert_no_pdf(view.project_job())
                    self.assertEqual(counts.count("pdf"), 0)
                self.assertEqual(s.JOBS[job_id], before)
                self.session_id += "-second"
                self.payload["quote_session"]["session_id"] = self.session_id
                self.storage.create_or_update_quote_session(copy.deepcopy(self.payload))
                self.publish("list-second")
                with mock.patch.object(target, "quote_session_export_artifact", new=resolve):
                    counts.clear()
                    self.assertEqual(len(self.storage.list_quote_sessions()), 2)
                    self.assertEqual(counts.count("pdf"), 2)
                    self.assertEqual(counts.count("xlsx"), 0)
                serialised = json.dumps(s.get_job(job_id, self.auth))
                for private in ("_quote_publication_identity", "quote-publication-comparison-v1", "commercial_state_digest", "object_key_ref", "content_blob", "local-user"):
                    self.assertNotIn(private, serialised)

    def test_role_changes_and_admin_keep_binding_auth_remains_separate(self):
        with self.case("object"):
            job_id, first, content = self.publish()
            inline = self.links(first)[2]
            metadata = self.metadata()
            identity = s.quote_publication_projection_identity(metadata, self.storage, "pdf")
            for role, user, workspace, allowed in (
                ("viewer", "platform-user-123", self.workspace, True),
                ("admin", "synthetic-admin", self.workspace, True),
                ("viewer", "synthetic-viewer", self.workspace, False),
                ("admin", "synthetic-admin", "workspace-foreign", False),
            ):
                auth = self.fixture.platform_auth_session(workspace, role, user)
                with self.subTest(role=role, user=user, workspace=workspace):
                    reads = []
                    original = self.backend.retrieve_artifact
                    def retrieve(artifact, **kwargs):
                        if artifact.owner_type == "generated_quote_version":
                            reads.append(artifact.artifact_kind)
                        return original(artifact, **kwargs)
                    with mock.patch.object(self.backend, "retrieve_artifact", side_effect=retrieve):
                        status, body = self.request(inline, auth=auth)
                    if allowed:
                        self.assertEqual((status, body), (200, content["pdf"]))
                        self.assertEqual(reads, ["pdf"])
                        current = s.app_storage_for_auth_session(auth)
                        self.assertEqual(s.quote_publication_projection_identity(current._read_quote_session_metadata(self.session_id)[0], current, "pdf"), identity)
                        if user != "platform-user-123":
                            self.assertIsNone(s.get_job(job_id, auth))
                    else:
                        self.assertEqual(status, 404)
                        self.assertEqual(reads, [])
            with mock.patch.object(self.backend, "retrieve_artifact", side_effect=AssertionError("NO_UNAUTH_BODY")):
                self.assertIn(self.request(inline, unauthenticated=True)[0], (401, 403))

    def test_config_lookup_occurs_outside_job_lock_without_reading_real_dotenv(self):
        synthetic_job = {"job_id": "job-projection-config", "type": "generate_pdf", "status": "running", "result": None}
        config_reads = []
        original_exists = Path.exists
        original_read_text = Path.read_text
        def exists(path):
            if path.name == ".env":
                self.assertFalse(s.JOBS_LOCK.locked())
                config_reads.append("exists")
                return True
            return original_exists(path)
        def read_text(path, *args, **kwargs):
            if path.name == ".env":
                self.assertFalse(s.JOBS_LOCK.locked())
                config_reads.append("read_text")
                return "APP_MODE=local\nSQAG_STORAGE_MODE=local\nSQAG_ARTIFACT_STORAGE_MODE=local\nSQAG_PLATFORM_LAUNCH_MODE=disabled\n"
            return original_read_text(path, *args, **kwargs)
        with mock.patch.dict(os.environ, {}, clear=True), mock.patch.dict(s.JOBS, {synthetic_job["job_id"]: synthetic_job}, clear=True), mock.patch.object(Path, "exists", new=exists), mock.patch.object(Path, "read_text", new=read_text):
            self.assertEqual(s.get_job(synthetic_job["job_id"])["status"], "running")
            self.assertEqual(s.create_job("generate_pdf", {}, requested_job_id=synthetic_job["job_id"])["status"], "running")
        self.assertIn("read_text", config_reads)

    def test_direct_generate_handler_never_serialises_private_capture(self):
        for mode in ("local", "database", "object"):
            with self.subTest(mode=mode), self.case(mode):
                job_id = "job-projection-" + mode + "-direct"
                self.outputs[job_id] = (b"PK-synthetic-direct-xlsx", None)
                status, body = self.post_generate(job_id)
                self.assertEqual(status, 200, body)
                result = json.loads(body)
                self.assertEqual(result["status"], "completed", result)
                self.assertTrue(result["quote_session"]["exports"]["xlsx"]["url"])
                self.assert_public_privacy(body)

    def test_second_resume_branch_copies_outside_lock_and_preserves_admission_sequence(self):
        with self.case("object"):
            job_id, _result, _content = self.publish()
            stored = copy.deepcopy(s.JOBS[job_id])
            class RacingJobs(dict):
                checks = 0
                def get(mapping, key, default=None):
                    if key == job_id:
                        mapping.checks += 1
                        if mapping.checks == 1:
                            return None
                    return super().get(key, default)
            jobs = RacingJobs({job_id: copy.deepcopy(stored)})
            original_resolve = s.DatabaseSqagStorage.quote_session_export_artifact
            def resolve(storage, *args, **kwargs):
                self.assertFalse(s.JOBS_LOCK.locked())
                return original_resolve(storage, *args, **kwargs)
            with mock.patch.object(s, "JOBS", jobs), mock.patch.object(s.threading, "Thread") as worker, mock.patch.object(s, "begin_generation_forensics", return_value="") as admission, mock.patch.object(s.DatabaseSqagStorage, "quote_session_export_artifact", new=resolve):
                resumed = s.create_job("generate_pdf", copy.deepcopy(self.payload), auth_session=self.auth, requested_job_id=job_id)
            self.assertEqual(resumed["status"], "completed")
            self.assertTrue(resumed["result"]["quote_session"]["exports"]["pdf"]["url"])
            self.assertEqual(jobs[job_id], stored)
            self.assertEqual(jobs.checks, 2)
            worker.assert_not_called()
            # Existing second-check admission ordering is deliberately retained.
            admission.assert_called_once()

    def test_running_and_unbound_legacy_snapshots_have_no_artifact_projection_reads(self):
        env = existing.isolated_env(SQAG_DISABLE_DOTENV="true")
        snapshots = {
            "job-projection-running": {"job_id": "job-projection-running", "type": "generate_pdf", "status": "running", "result": None},
            "job-projection-legacy": {"job_id": "job-projection-legacy", "type": "generate", "status": "completed", "result": {"status": "completed", "files": [{"name": "quotation.xlsx", "url": "/api/jobs/job-projection-legacy/files/quotation.xlsx"}]}},
        }
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.dict(s.JOBS, snapshots, clear=True), mock.patch.object(s, "quote_session_storage_for_auth_session", side_effect=AssertionError("NO_ARTIFACT_VIEW_FOR_UNBOUND_JOB")):
            self.assertEqual(s.get_job("job-projection-running")["status"], "running")
            legacy = s.get_job("job-projection-legacy")
            self.assertEqual(legacy["result"]["files"], snapshots["job-projection-legacy"]["result"]["files"])

    def test_direct_failure_and_reachable_local_warning_have_no_private_capture(self):
        for mode in ("local", "database", "object"):
            with self.subTest(mode=mode, outcome="failure"), self.case(mode):
                with mock.patch.object(s.subprocess, "run", return_value=subprocess.CompletedProcess([], 1, stdout="", stderr="")):
                    status, body = self.post_generate("job-projection-" + mode + "-direct-failure")
                self.assertEqual(status, 500, body)
                self.assertEqual(json.loads(body)["status"], "failed")
                self.assert_public_privacy(body)
        with self.case("local"):
            job_id = "job-projection-local-direct-warning"
            self.outputs[job_id] = (b"PK-synthetic-warning-xlsx", None)
            committed = False
            original_commit, original_projection = s.commit_local_quote_publication, s.public_quote_session
            def commit(*args, **kwargs):
                nonlocal committed
                metadata = original_commit(*args, **kwargs)
                committed = True
                return metadata
            def project(*args, **kwargs):
                if committed:
                    raise OSError("synthetic post-commit projection failure")
                return original_projection(*args, **kwargs)
            with mock.patch.object(s, "commit_local_quote_publication", side_effect=commit), mock.patch.object(s, "public_quote_session", side_effect=project):
                status, body = self.post_generate(job_id)
            self.assertEqual(status, 200, body)
            result = json.loads(body)
            self.assertEqual(result["post_commit_projection"]["code"], "post_commit_projection_failed")
            self.assertTrue(result["committed_files"])
            self.assert_public_privacy(body)
            self.assertEqual(self.request(result["committed_files"][0]["url"]), (200, b"PK-synthetic-warning-xlsx"))

    def test_unexpected_projection_error_uses_shared_safe_reference_without_history_change(self):
        with self.case("object"):
            job_id, _first, _content = self.publish()
            before = copy.deepcopy(s.JOBS[job_id])
            with mock.patch.object(s.DatabaseSqagStorage, "quote_session_export_artifact", side_effect=RuntimeError("private-canary-never-return")), mock.patch.object(s, "write_local_log") as logged:
                status, body = self.request("/api/jobs/" + job_id)
            self.assertEqual(status, 500)
            payload = json.loads(body)
            reference = payload["error_reference"]
            self.assertTrue(reference)
            self.assertNotIn(b"private-canary-never-return", body)
            self.assertEqual(logged.call_args.args[1]["error_reference"], reference)
            self.assertNotIn("private-canary-never-return", repr(logged.call_args))
            self.assertEqual(s.JOBS[job_id], before)

    def test_empty_publication_source_logs_failure_site_only_on_server(self):
        with self.case("local"):
            job_id = "job-projection-local-empty-source"
            self.outputs[job_id] = (b"PK-synthetic-valid-before-staging", None)
            original_stage = s.stage_local_quote_publication

            def empty_source(session_id, result, output_dir, **kwargs):
                (output_dir / "quotation.xlsx").write_bytes(b"")
                return original_stage(session_id, result, output_dir, **kwargs)

            with mock.patch.object(s, "stage_local_quote_publication", side_effect=empty_source):
                status, body = self.post_generate(job_id)
            self.assertEqual(status, 500, body)
            result = json.loads(body)
            self.assertEqual(result["status"], "failed")
            self.assertEqual(result["errors"], s.generic_referenced_errors(result["error_reference"]))
            self.assertFalse(result.get("files"))
            log_root = Path(os.environ["QUOTE_LOG_ROOT"])
            records = [json.loads(line) for path in log_root.rglob("*.jsonl") for line in path.read_text(encoding="utf-8").splitlines()]
            event = next(record for record in records if record["event"] == "quote_session_update_failed")
            details = event["details"]
            self.assertEqual(details["error_reference"], result["error_reference"])
            self.assertEqual(details["error_type"], "ValueError")
            self.assertEqual(details["error_chain"], ["ValueError"])
            self.assertRegex(details["failure_site"][0], r"^webapp/server\.py:stage_local_quote_publication:\d+$")
            self.assertLessEqual(len(details["failure_site"]), 4)
            for field in ("failure_site", "failure_site_external", "error_chain"):
                self.assertNotIn(field.encode(), body)
            for text in (body.decode(), json.dumps(event)):
                self.assertNotIn("Generated quote publication source is empty", text)
                self.assertNotIn(str(self.root), text)
                self.assertNotIn(str(existing.ROOT), text)
            self.assert_public_privacy(body)

    def test_failed_attempt_keeps_prior_saved_pair_but_advertises_no_attempt_outputs(self):
        for mode in ("local", "database", "object"):
            with self.subTest(mode=mode), self.case(mode):
                _first_id, first, content = self.publish()
                job_id = "job-projection-" + mode + "-failed"
                self.payload["quote_session"]["status"]["quote_generated"] = True
                with mock.patch.object(s.threading, "Thread") as thread:
                    queued = s.create_job("generate_pdf", copy.deepcopy(self.payload), auth_session=self.auth, requested_job_id=job_id)
                    self.assertEqual(queued["status"], "running")
                    call = thread.call_args.kwargs
                with mock.patch.object(s.subprocess, "run", return_value=subprocess.CompletedProcess([], 1, stdout="", stderr="")):
                    call["target"](*call["args"])
                failed = s.get_job(job_id, self.auth)
                self.assertEqual(failed["status"], "failed")
                self.assertFalse(failed["result"].get("files"))
                exports = failed["result"].get("quote_session", {}).get("exports", {})
                for exported in exports.values():
                    self.assertIsNone(exported.get("url"))
                    self.assertIsNone(exported.get("view_url"))
                saved = self.storage.get_quote_session(self.session_id)
                self.assertEqual(saved["exports"]["pdf"]["url"], self.links(first)[1])
                self.assertEqual(self.request(saved["exports"]["pdf"]["view_url"]), (200, content["pdf"]))

    def test_xlsx_only_atomic_completion_has_no_pdf_link_or_file(self):
        for mode in ("local", "database", "object"):
            with self.subTest(mode=mode), self.case(mode):
                _job_id, result, _content = self.publish("xlsx-only", pdf=False)
                self.assert_no_pdf(result)
                self.assertTrue(result["result"]["quote_session"]["exports"]["xlsx"]["url"])

    def test_xlsx_metadata_reread_cannot_borrow_changed_publication_with_same_bytes(self):
        for mode in ("database", "object"):
            with self.subTest(mode=mode), self.case(mode):
                _job_id, _first, _content = self.publish()
                metadata = self.metadata()
                expected = s.quote_publication_projection_identity(metadata, self.storage, "xlsx")
                changed = copy.deepcopy(metadata)
                changed["publication"]["job_id"] = "job-projection-other-publication"
                with mock.patch.object(self.storage, "_read_quote_session_metadata_for_workspace", return_value=(changed, [])), mock.patch.object(self.storage, "_publication_version_artifact", side_effect=AssertionError("NO_NEW_PAIR_METADATA")):
                    self.assertIsNone(self.storage._quote_artifact_metadata(self.session_id, "xlsx", expected_projection_identity=expected))

    def test_identity_shape_and_raced_metadata_deny_without_body_or_retry(self):
        for mode in ("local", "database", "object"):
            with self.subTest(mode=mode), self.case(mode):
                _job_id, first, _content = self.publish()
                metadata = self.metadata()
                identity = s.quote_publication_projection_identity(metadata, self.storage, "pdf")
                paths = (
                    ("publication", "proof", "subject", "workspace_id"),
                    ("publication", "proof", "subject", "owner_id"), ("session_id",),
                    ("publication", "active_publication_id"), ("publication", "run_id"), ("publication", "job_id"),
                    ("publication", "proof", "output_revision"), ("publication", "proof", "commercial_state_schema"),
                    ("publication", "proof", "commercial_state_digest"), ("exports", "pdf", "filename"),
                    ("exports", "pdf", "publication_id"), ("exports", "pdf", "run_id"),
                    ("exports", "pdf", "sha256"), ("exports", "pdf", "size_bytes"),
                )
                for path in paths:
                    candidate = copy.deepcopy(metadata)
                    target = candidate
                    for key in path[:-1]:
                        target = target[key]
                    value = target.get(path[-1], "")
                    target[path[-1]] = value + 1 if type(value) is int else value + "-different"
                    self.assertIsNone(s.quote_publication_projection_identity(candidate, self.storage, "pdf"), path)
                    if mode == "local":
                        owner, reader, returned = s, "read_quote_session_metadata", candidate
                    else:
                        owner, reader, returned = self.storage, "_read_quote_session_metadata", (candidate, [])
                    with mock.patch.object(owner, reader, return_value=returned):
                        self.assertIsNone(self.storage.quote_session_export_artifact(
                            self.session_id, "pdf", require_current_proof=True,
                            expected_publication=s.quote_publication_binding(identity),
                        ), path)
                snapshot = {"type": "generate_pdf", "status": "completed", "result": first["result"], "_quote_publication_identity": {"pdf": identity}}
                changed = copy.deepcopy(metadata)
                changed["publication"]["proof"]["output_revision"] += 1
                if mode == "local":
                    owner, reader = s, "read_quote_session_metadata"
                    reads = [metadata, changed]
                    body_owner, body_method = Path, "read_bytes"
                    original_body = Path.read_bytes
                    def body(path):
                        if path.name in s.QUOTE_SESSION_EXPORT_KINDS.values():
                            raise AssertionError("RACED_BODY_READ")
                        return original_body(path)
                else:
                    owner, reader = self.storage, "_read_quote_session_metadata"
                    reads = [(metadata, []), (changed, [])]
                    body_owner, body_method = self.storage, "_publication_version_artifact"
                    def body(*args, **kwargs):
                        raise AssertionError("RACED_BODY_READ")
                with mock.patch.object(owner, reader, side_effect=reads) as reread, mock.patch.object(body_owner, body_method, new=body):
                    view = s.QuotePublicationReadView(self.storage, job_snapshot=snapshot)
                    self.assert_no_pdf(view.project_job())
                    self.assertEqual(reread.call_count, 2)


if __name__ == "__main__":
    unittest.main()
