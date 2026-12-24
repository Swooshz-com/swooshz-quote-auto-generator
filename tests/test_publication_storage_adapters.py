"""Offline controls only; these do not qualify PostgreSQL publication."""
from contextlib import contextmanager
import http.client
import re
import sys
import tempfile
import threading
import unittest
from unittest import mock

from tests import test_webapp as existing
from tests.local_answer_times import SLOW_ANSWERS
from tests.publication_storage_support import PublicationStorageCases


class PublicationStorageAdapterTest(PublicationStorageCases, unittest.TestCase):
    database_url = None

    @contextmanager
    def stalled_download(self):
        """A saved file whose download waits, transaction open, until `released` is set.

        A download saves a usage row before it answers, so a disk that stalls holds the answer back. `report()` is what
        the leg's log got once the server was done with the request.
        """
        released = threading.Event()
        waiting = []
        store = existing.webapp.ForensicStore
        save_row = store._append_telemetry_event_impl
        def save_then_wait(*args, **kwargs):
            row = save_row(*args, **kwargs)
            waiting.append(threading.current_thread())
            released.wait(30)
            return row
        def report():
            for thread in waiting:
                thread.join(10)
            log.seek(0)
            return log.read()
        with self.case("memory"), tempfile.TemporaryFile("w+", encoding="utf-8") as log:
            _, result, content = self.attempt("stalled")
            url = result["result"]["quote_session"]["exports"]["xlsx"]["url"]
            with mock.patch.object(store, "_append_telemetry_event_impl", new=save_then_wait), \
                    mock.patch.object(sys, "__stderr__", log):
                try:
                    yield released, url, content["xlsx"], report
                finally:
                    released.set()
                    for thread in waiting:
                        thread.join(10)

    def test_a_download_held_back_by_a_slow_disk_still_arrives_and_is_reported(self):
        """CI answers took 4.7 s and 7.1 s on 18 Dec 2026 and failed the old 3 s limit (#575)."""
        with self.stalled_download() as (released, url, saved, report):
            release = threading.Timer(3.5, released.set)
            release.start()
            self.addCleanup(release.cancel)
            self.assertEqual(self.request(url), (200, saved))
            self.assertReported(report(), at_least=3)

    def assertReported(self, report, *, at_least):
        self.assertIn("save_then_wait", report)
        waited = re.findall(r"Waited (\d+\.\d) s for the local test server to answer GET /api/quote-sessions/[\w-]+/download/xlsx;", report)
        self.assertEqual(len(waited), 1, report)
        self.assertGreaterEqual(float(waited[0]), at_least)  # No upper bound: a stalled runner only adds to it.
        self.assertNotIn("publication=", report)

    def test_a_slow_answer_to_a_tests_own_request_is_reported_too(self):
        """Most tests open their own connection to the local server instead of using the shared helpers (#575)."""
        with mock.patch.object(SLOW_ANSWERS, "limit_seconds", 0.3), self.stalled_download() as (released, url, saved, report):
            release = threading.Timer(0.8, released.set)
            release.start()
            self.addCleanup(release.cancel)
            cookie = existing.webapp.signed_cookie_value(self.auth)
            connection = http.client.HTTPConnection(*self.runner.server.server_address[:2], timeout=existing.LOCAL_READ_LIMIT_SECONDS)
            self.addCleanup(connection.close)
            connection.request("GET", url, headers={"Cookie": f"{existing.webapp.SESSION_COOKIE_NAME}={cookie}"})
            response = connection.getresponse()
            self.assertEqual((response.status, response.read()), (200, saved))
            self.assertReported(report(), at_least=0.3)

    def test_an_answer_within_the_limit_is_not_reported(self):
        with mock.patch.object(SLOW_ANSWERS, "limit_seconds", 30), self.stalled_download() as (released, url, saved, report):
            released.set()
            self.assertEqual(self.request(url), (200, saved))
            self.assertEqual(report(), "")

    def test_test_servers_open_at_the_same_time_never_share_a_port(self):
        """Several test runs share one computer (#446 row 24): each request must reach its own run's server.

        Windows lets a second server take a port in use without an error; `allow_reuse_port` lets Linux do the same.
        """
        with mock.patch.object(existing.webapp.ThreadingHTTPServer, "allow_reuse_port", True), self.case("memory"):
            first = self.runner
            with self.case("memory"):
                second = self.runner
                self.assertNotEqual(first.base_url, second.base_url)
                for runner in (first, second):
                    with mock.patch.object(runner.server, "process_request", wraps=runner.server.process_request) as asked:
                        existing.local_http_get_bytes(runner, "/api/health")
                    self.assertEqual(asked.call_count, 1, "another run's server answered")

    def test_a_server_that_never_answers_fails_at_the_read_limit(self):
        self.assertLessEqual(existing.LOCAL_READ_LIMIT_SECONDS, 30)
        with self.stalled_download() as (_released, url, _saved, _report):
            self.runner.server.handle_error = mock.Mock()  # The client has left by the time the server writes.
            with mock.patch.object(existing, "LOCAL_READ_LIMIT_SECONDS", 0.5):
                with self.assertRaises(TimeoutError):
                    self.request(url)


if __name__ == "__main__":
    unittest.main()
