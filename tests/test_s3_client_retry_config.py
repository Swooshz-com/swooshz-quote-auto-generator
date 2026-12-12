"""SQAG's ordinary storage clients pin the botocore retry policy.

botocore 1.44.0 changed the SDK default retry mode from "legacy" (5 attempts,
seconds-scale backoff) to "standard" (3 attempts). These tests build the real
boto3 clients (dummy credentials, loopback endpoint only) so a dependency bump
that changes the default cannot loosen live artifact-storage retries unseen.
"""

from __future__ import annotations

import os
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import scripts.clear_rehearsal_bucket as clear_script  # noqa: E402
import scripts.verify_live_db_object_backup_restore as backup_restore_script  # noqa: E402
import scripts.verify_live_object_storage_provider as provider_script  # noqa: E402
import scripts.verify_live_retention_delete as retention_script  # noqa: E402
from webapp import server as webapp  # noqa: E402
from webapp.object_storage import (  # noqa: E402
    ObjectStorageContractError,
    S3CompatibleObjectStorageBackend,
    S3_CLIENT_RETRIES,
    make_single_attempt_s3_delete_object,
    make_single_attempt_s3_get_object,
    make_single_attempt_s3_put_object,
    object_storage_provider_status,
    s3_client_config,
)

EXPECTED_RETRIES = {"mode": "legacy"}
LEGACY_TOTAL_ATTEMPTS = 5


def synthetic_env(endpoint_url: str = "http://127.0.0.1:9") -> dict[str, str]:
    return {
        "SQAG_OBJECT_STORAGE_PROVIDER": "s3_compatible",
        "SQAG_OBJECT_STORAGE_ENDPOINT_URL": endpoint_url,
        "SQAG_OBJECT_STORAGE_BUCKET": "sqag-synthetic-retry-test",
        "SQAG_OBJECT_STORAGE_REGION": "auto",
        "SQAG_OBJECT_STORAGE_ACCESS_KEY_ID": "synthetic-access-key",
        "SQAG_OBJECT_STORAGE_SECRET_ACCESS_KEY": "synthetic-secret-key",
    }


def isolated_aws_environment() -> mock._patch_dict:
    """Hide any local AWS config and set the env default the pin must override."""
    clean = {key: value for key, value in os.environ.items() if not key.startswith("AWS_")}
    clean.update(
        {
            "AWS_CONFIG_FILE": os.devnull,
            "AWS_SHARED_CREDENTIALS_FILE": os.devnull,
            "AWS_RETRY_MODE": "standard",
            "AWS_EC2_METADATA_DISABLED": "true",
        }
    )
    return mock.patch.dict(os.environ, clean, clear=True)


def server_backend(env: dict[str, str], *, private_reads: bool = False):
    with mock.patch.object(webapp, "read_dotenv_value", side_effect=lambda name, *args, **kwargs: env.get(name, "")):
        return webapp.configured_object_storage_backend(private_reads=private_reads)


class FlakyS3Handler(BaseHTTPRequestHandler):
    """Answers HEAD with 500 for the first `failures` requests, then 200."""

    failures = 0
    attempts = 0
    lock = threading.Lock()

    def do_HEAD(self) -> None:  # noqa: N802 - http.server API
        cls = type(self)
        with cls.lock:
            cls.attempts += 1
            fail = cls.attempts <= cls.failures
        self.send_response(500 if fail else 200)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *_args: object) -> None:
        return


class S3ClientRetryConfigTests(unittest.TestCase):
    def setUp(self) -> None:
        patcher = isolated_aws_environment()
        patcher.start()
        self.addCleanup(patcher.stop)

    def assert_pinned(self, client: object) -> None:
        self.assertEqual(client.meta.config.retries, EXPECTED_RETRIES)

    def test_shared_policy_is_legacy(self) -> None:
        self.assertEqual(dict(S3_CLIENT_RETRIES), EXPECTED_RETRIES)
        self.assertEqual(s3_client_config().retries, EXPECTED_RETRIES)

    def test_live_app_client_is_pinned(self) -> None:
        for private_reads in (False, True):
            with self.subTest(private_reads=private_reads):
                self.assert_pinned(server_backend(synthetic_env(), private_reads=private_reads).client)

    def test_deadline_bound_read_cannot_fall_back_to_ordinary_retries(self) -> None:
        backend = server_backend(synthetic_env())
        with mock.patch.object(backend.client, "put_object", return_value={}):
            item = backend.store_artifact(workspace_id="ws_synthetic", owner_type="quote_api_upload",
                                          owner_id="version", artifact_kind="original", filename="input.bin",
                                          content_type="application/octet-stream", content=b"synthetic object")
        with (mock.patch.object(backend.client, "get_object") as ordinary_get,
              self.assertRaises(ObjectStorageContractError)):
            backend.retrieve_private_artifact(item, workspace_id=item.workspace_id)
        ordinary_get.assert_not_called()

    def test_private_result_operations_never_retry_or_redirect(self) -> None:
        import boto3

        seen = []
        status = 503

        class Reply(BaseHTTPRequestHandler):
            def _send(self):
                seen.append(self.command)
                self.send_response(status)
                self.send_header("Location", "/another-bucket")
                self.send_header("x-amz-bucket-region", "us-east-2")
                self.send_header("Content-Length", "0")
                self.end_headers()

            do_GET = do_PUT = do_DELETE = _send

            def log_message(self, *_):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Reply) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                endpoint = f"http://127.0.0.1:{server.server_address[1]}"
                options = {"endpoint_url": endpoint, "region_name": "us-east-1",
                           "aws_access_key_id": "synthetic-key", "aws_secret_access_key": "synthetic-secret"}
                for status in (503, 301, 307):
                    for method, factory in (("GET", make_single_attempt_s3_get_object),
                                            ("PUT", make_single_attempt_s3_put_object),
                                            ("DELETE", make_single_attempt_s3_delete_object)):
                        with self.subTest(status=status, method=method):
                            seen.clear()
                            call = factory(boto3.client, **options)
                            with self.assertRaises(Exception) as rejected:
                                extra = {"Body": b"synthetic"} if method == "PUT" else {}
                                call(Bucket="synthetic-result-bucket", Key="synthetic-object", **extra)
                            self.assertEqual(rejected.exception.response["ResponseMetadata"]["HTTPStatusCode"], status)
                            self.assertEqual(seen, [method])
            finally:
                server.shutdown()
                thread.join(5)

    def test_generic_storage_operations_cannot_handle_private_results(self):
        ordinary = mock.Mock()
        backend = S3CompatibleObjectStorageBackend(bucket="synthetic", client=ordinary,
                                                    private_put_object=lambda **_: None)
        item = backend.store_artifact(workspace_id="ws_synthetic", owner_type="quote_api_result",
                                      owner_id="a" * 32, artifact_kind="xlsx", filename="quotation.xlsx",
                                      content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                                      content=b"synthetic workbook")
        for action in (backend.retrieve_artifact, backend.retrieve_private_artifact, backend.delete_artifact,
                       backend.delete_private_result, backend.private_upload_exists):
            with self.subTest(action=action.__name__), self.assertRaises(ObjectStorageContractError):
                action(item, workspace_id=item.workspace_id)
        self.assertFalse(backend.verify_metadata(item, workspace_id=item.workspace_id))
        self.assertEqual(ordinary.mock_calls, [])

    def test_operator_script_clients_are_pinned(self) -> None:
        env = synthetic_env()
        self.assert_pinned(backup_restore_script._build_s3_backend(env).client)
        self.assert_pinned(retention_script._build_s3_backend(env).client)
        self.assert_pinned(
            provider_script._build_live_s3_backend(env, object_storage_provider_status(env)).client
        )

    def test_standalone_clear_script_matches_shared_policy(self) -> None:
        self.assertEqual(dict(clear_script.S3_CLIENT_RETRIES), EXPECTED_RETRIES)
        self.assert_pinned(clear_script.make_client(synthetic_env()))

    def run_against_flaky_endpoint(self, failures: int) -> tuple[bool, int]:
        FlakyS3Handler.failures = failures
        FlakyS3Handler.attempts = 0
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), FlakyS3Handler)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        backend = server_backend(synthetic_env(f"http://127.0.0.1:{httpd.server_address[1]}"), private_reads=True)
        with mock.patch("botocore.endpoint.time.sleep") as sleep:
            ok = backend.readiness_probe()
        self.assertEqual(sleep.call_count, max(0, min(failures, LEGACY_TOTAL_ATTEMPTS - 1)))
        return ok, FlakyS3Handler.attempts

    def test_live_client_rides_out_four_provider_errors(self) -> None:
        # botocore 1.44's "standard" default gives up after 3 attempts here.
        ok, attempts = self.run_against_flaky_endpoint(failures=4)
        self.assertTrue(ok)
        self.assertEqual(attempts, LEGACY_TOTAL_ATTEMPTS)

    def test_live_client_stops_after_legacy_attempt_limit(self) -> None:
        ok, attempts = self.run_against_flaky_endpoint(failures=100)
        self.assertFalse(ok)
        self.assertEqual(attempts, LEGACY_TOTAL_ATTEMPTS)


if __name__ == "__main__":
    unittest.main()
