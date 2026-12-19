"""Offline controls only; these do not qualify PostgreSQL publication."""
from contextlib import contextmanager
import sys
import tempfile
import threading
import unittest
from unittest import mock

from tests import test_webapp as existing
from tests.publication_storage_support import PublicationStorageCases


class PublicationStorageAdapterTest(PublicationStorageCases, unittest.TestCase):
    database_url = None

    @contextmanager
    def stalled_download(self):
        """A saved file whose download waits, transaction open, until `released` is set.

        A download saves a usage row before it answers, so a disk that stalls holds the answer back.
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
        with self.case("memory"), tempfile.TemporaryFile("w+", encoding="utf-8") as log:
            _, result, content = self.attempt("stalled")
            url = result["result"]["quote_session"]["exports"]["xlsx"]["url"]
            with mock.patch.object(store, "_append_telemetry_event_impl", new=save_then_wait), \
                    mock.patch.object(sys, "__stderr__", log):
                try:
                    yield released, url, content["xlsx"], log
                finally:
                    released.set()
                    for thread in waiting:
                        thread.join(10)

    def test_a_download_held_back_by_a_slow_disk_still_arrives_and_is_reported(self):
        """CI answers took 4.7 s and 7.1 s on 18 Dec 2026 and failed the old 3 s limit (#575)."""
        with self.stalled_download() as (released, url, saved, log):
            release = threading.Timer(3.5, released.set)
            release.start()
            self.addCleanup(release.cancel)
            self.assertEqual(self.request(url), (200, saved))
            log.seek(0)
            report = log.read()
            self.assertIn("save_then_wait", report)
            self.assertRegex(report, r"Waited 3\.\d s for the local test server to answer /api/quote-sessions/[\w-]+/download/xlsx;")
            self.assertNotIn("publication=", report)

    def test_a_server_that_never_answers_fails_at_the_read_limit(self):
        self.assertLessEqual(existing.LOCAL_READ_LIMIT_SECONDS, 30)
        with self.stalled_download() as (_released, url, _saved, _log):
            self.runner.server.handle_error = mock.Mock()  # The client has left by the time the server writes.
            with mock.patch.object(existing, "LOCAL_READ_LIMIT_SECONDS", 0.5):
                with self.assertRaises(TimeoutError):
                    self.request(url)


if __name__ == "__main__":
    unittest.main()
