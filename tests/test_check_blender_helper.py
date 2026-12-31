"""scripts/check_blender_helper.py: the app's own path to the helper, with a stand-in for the call and, on Linux, with the
helper's real service on 127.0.0.1 and a stand-in for Blender. Made-up files only.
"""

from __future__ import annotations

import io
import json
import os
import unittest
import zipfile

from blender_helper import client as helper_client
from scripts import check_blender_helper as check
from tests import test_design_converter as made_up
from webapp import design_converter

KEY = "planted-key-" + "k" * 48
SETTINGS = {"SQAG_BLENDER_HELPER_URL": "http://helper-planted:8080", "SQAG_BLENDER_HELPER_SIGNING_KEY": KEY}
STATS = {"seconds": 41.5, "cpu_seconds": 80.1, "peak_memory_bytes": 1_700_000_000}


class Asks(unittest.TestCase):
    def ask(self, name, data, settings=SETTINGS, transport=helper_client.convert):
        out = io.StringIO()
        code = check.main([name], settings, io.BytesIO(data), out, transport)
        self.assertNotIn(KEY, out.getvalue())
        self.assertNotIn("helper-planted", out.getvalue())
        return code, json.loads(out.getvalue())


class ProbeTests(Asks):
    def test_a_file_the_helper_reads_is_told_with_both_peaks(self):
        transport = made_up.Transport(body=made_up.answer(stats={**STATS, "words": "planted text"}))
        code, said = self.ask("booth.blend", made_up.BLEND, transport=transport)
        self.assertEqual((code, said["result"], said["kind"], said["size_metres"], said["pictures"]), (0, "read", "blend", [6.0, 6.0, 3.0], 4))
        self.assertEqual((said["helper_seconds"], said["helper_blender_peak_bytes"]), (41.5, 1_700_000_000))
        self.assertNotIn("planted text", json.dumps(said))
        if os.name == "posix":
            self.assertGreater(said["this_process_peak_bytes"], 1_000_000)
        # The call is the app's own: its address, key and deadline.
        self.assertEqual(transport.calls, [("http://helper-planted:8080", KEY.encode(), "blend", len(made_up.BLEND), design_converter.DEADLINE_SECONDS)])

    def test_words_in_place_of_the_helpers_numbers_are_not_shown(self):
        transport = made_up.Transport(body=made_up.answer(stats={"seconds": "planted text", "peak_memory_bytes": ["planted text"]}))
        code, said = self.ask("booth.blend", made_up.BLEND, transport=transport)
        self.assertEqual((code, said["helper_seconds"], said["helper_blender_peak_bytes"]), (0, None, None))
        self.assertNotIn("planted text", json.dumps(said))

    def test_a_glb_goes_to_the_helper_for_its_pictures(self):
        transport = made_up.Transport(body=made_up.answer("glb", stats=STATS))
        code, said = self.ask("booth.glb", made_up.BOOTH_GLB, transport=transport)
        self.assertEqual((code, said["kind"], said["pictures"], len(transport.calls)), (0, "glb", 4, 1))
        code, said = self.ask("booth.glb", made_up.BOOTH_GLB, transport=made_up.Transport(503, {"error": "busy"}))
        self.assertEqual((code, said["result"], said["cause"]), (1, "refused", "helper_busy"))

    def test_a_refusal_ends_with_the_apps_words_and_a_failure(self):
        for label, transport, code_told, cause in (
                ("unreadable", made_up.Transport(422, {"error": "unreadable"}), "model_unreadable", "helper_unreadable"),
                ("no answer in time", made_up.Transport(error=TimeoutError("planted")), "converter_failed", "transport_TimeoutError"),
                ("another service", made_up.Transport(body={"kind": "blend"}), "converter_failed", "answer_glb")):
            with self.subTest(label):
                code, said = self.ask("booth.blend", made_up.BLEND, transport=transport)
                self.assertEqual((code, said["result"], said["code"], said["cause"]), (1, "refused", code_told, cause))
                self.assertTrue(said["reason"])
                self.assertNotIn("planted", json.dumps(said))

    def test_an_app_without_a_helper_or_with_half_of_one_is_told(self):
        for label, settings, reason in (
                ("none", {}, "no helper is set up"),
                ("address alone", {"SQAG_BLENDER_HELPER_URL": SETTINGS["SQAG_BLENDER_HELPER_URL"]}, "Set both"),
                ("key alone", {"SQAG_BLENDER_HELPER_SIGNING_KEY": KEY}, "Set both"),
                ("short key", {**SETTINGS, "SQAG_BLENDER_HELPER_SIGNING_KEY": "k" * 31}, "at least 32")):
            with self.subTest(label):
                transport = made_up.Transport()
                code, said = self.ask("booth.blend", made_up.BLEND, settings, transport)
                self.assertEqual((code, said["result"], transport.calls), (1, "refused", []))
                self.assertIn(reason, said["reason"])

    def test_a_file_the_app_reads_alone_proves_nothing(self):
        package = io.BytesIO()
        with zipfile.ZipFile(package, "w") as archive:
            archive.writestr("booth.glb", made_up.BOOTH_GLB)
        transport = made_up.Transport()
        code, said = self.ask("booth.zip", package.getvalue(), transport=transport)
        self.assertEqual((code, said["result"], transport.calls), (1, "refused", []))
        self.assertIn("does not send", said["reason"])


@unittest.skipUnless(os.name == "posix", "The helper service runs only in its Linux container")
class RealServiceTests(Asks):
    """The same script against the helper's real service; only Blender is a stand-in."""

    def setUp(self):
        self.served = made_up.RealHelperTests()
        self.addCleanup(self.served.doCleanups)
        self.served.setUp()
        self.settings = {"SQAG_BLENDER_HELPER_URL": self.served.url, "SQAG_BLENDER_HELPER_SIGNING_KEY": made_up.KEY.decode()}

    def test_the_services_own_figures_are_kept(self):
        code, said = self.ask("booth.blend", made_up.BLEND, self.settings)
        self.assertEqual((code, said["result"]), (0, "read"), said)
        self.assertGreater(said["helper_blender_peak_bytes"], 0)
        self.assertIsNotNone(said["helper_seconds"])

    def test_a_wrong_key_is_refused(self):
        code, said = self.ask("booth.blend", made_up.BLEND, {**self.settings, "SQAG_BLENDER_HELPER_SIGNING_KEY": KEY})
        self.assertEqual((code, said["cause"]), (1, "helper_unauthorised"))

    def test_a_helper_that_is_too_slow_is_given_up(self):
        self.served.start(seconds=5.0)
        slow = {**self.settings, "SQAG_BLENDER_HELPER_URL": self.served.url}

        def hurried(*args, timeout):
            return helper_client.convert(*args, timeout=0.5)
        code, said = self.ask("booth.blend", made_up.BLEND, slow, hurried)
        self.assertEqual((code, said["cause"]), (1, "transport_TimeoutError"))


if __name__ == "__main__":
    unittest.main()
