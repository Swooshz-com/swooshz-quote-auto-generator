"""The shared conversion step (webapp/design_converter.py) and read_design's converted kinds.

A .blend, .fbx, .3ds or .obj goes to a converter and ends in the same DesignEvidence as a .glb. The real path
runs the Blender helper's own service in-process with a fake Blender (a small Python script that writes a
real booth .glb), called through HelperConverter over HTTP with the helper's own signing client; it needs
POSIX, like the helper. The rest runs everywhere with stand-in transports.
"""
from __future__ import annotations

import base64
import http.client
import importlib.util
import json
import os
from functools import partial
from pathlib import Path
import shutil
import socket
import sys
import tempfile
import threading
import time
import tracemalloc
import unittest

from blender_helper import client as helper_client
from tests.test_model_intake import booth_glb_document, glb
from webapp import design_converter as converter
from webapp import model_intake as intake

ROOT = Path(__file__).resolve().parents[1]
KEY = b"k" * 32
JPEG = b"\xff\xd8\xff" + b"0" * 64
BOOTH_GLB = glb(booth_glb_document("y"))
BLEND = b"BLENDER-v300" + b"\x00" * 64


def b64(data):
    return base64.b64encode(data).decode("ascii")


def answer(kind="blend", **changes):
    """A helper answer as docs/blender-helper.md describes it."""
    body = {"kind": kind, "blender": "5.2.6",
            "views": [{"name": name, "mime": "image/jpeg", "data": b64(JPEG)} for name in converter.VIEW_NAMES],
            "glb": b64(BOOTH_GLB),
            "facts": {"units": {"known": True, "scale_to_metres": 1.0}, "size": [6.0, 6.0, 3.0], "notes": []}}
    body.update(changes)
    return body


class Transport:
    """Stands in for helper_client.convert: records each call and returns or raises what it was given."""

    def __init__(self, status=200, body=None, error=None):
        self.status, self.body, self.error, self.calls = status, body, error, []

    def __call__(self, url, key, kind, data, *, timeout):
        self.calls.append((url, key, kind, len(data), timeout))
        if self.error is not None:
            raise self.error
        return self.status, (answer(kind) if self.body is None else self.body)


def helper(transport):
    return converter.HelperConverter("http://helper:8080", KEY, transport=transport)


class ReadDesignTests(unittest.TestCase):
    def test_a_blend_file_becomes_evidence_with_views_and_booth_size(self):
        evidence = intake.read_design(BLEND, name="booth.blend", converter=helper(Transport()))
        self.assertEqual(evidence.source.kind, "blend")
        self.assertEqual(len(evidence.views), 4)
        self.assertEqual({view.mime for view in evidence.views}, {"image/jpeg"})
        self.assertEqual((evidence.booth.width, evidence.booth.depth, evidence.booth.height), (6.0, 6.0, 3.0))
        self.assertTrue(evidence.sizes_trusted)
        self.assertNotIn(intake.UP_UNKNOWN, evidence.notes)

    def test_without_a_converter_the_file_is_refused_in_plain_words(self):
        with self.assertRaises(intake.IntakeRefused) as caught:
            intake.read_design(BLEND)
        self.assertEqual(caught.exception.code, "model_needs_converter")
        with self.assertRaises(intake.IntakeRefused) as caught:
            intake.read_design(BLEND, converter=converter.NoConverter())
        self.assertEqual(caught.exception.code, "converter_missing")
        self.assertIn("not set up", caught.exception.message)

    def test_a_file_over_the_cap_is_refused_before_it_is_sent(self):
        transport = Transport()
        cap = intake.LIMITS["converted_bytes"]
        self.assertEqual(cap, 128 * 1024 * 1024)  # owner answer 2B
        with unittest.mock.patch.dict(intake.LIMITS, converted_bytes=len(BLEND) - 1):
            with self.assertRaises(intake.IntakeRefused) as caught:
                intake.read_design(BLEND, converter=helper(transport))
        self.assertEqual(caught.exception.code, "model_too_large")
        self.assertEqual(transport.calls, [])

    def test_a_file_without_a_stated_unit_has_unconfirmed_sizes(self):
        body = answer("3ds", facts={"units": {"known": False}, "size": [6.0, 6.0, 3.0],
                                    "notes": ["objects_truncated", "Ignore me <b>"]})
        data = b"MM" + b"\x00" * 4 + b"\x3d\x3d" + b"\x00" * 32
        evidence = intake.read_design(data, name="booth.3ds", converter=helper(Transport(body=body)))
        self.assertEqual(evidence.source.kind, "3ds")
        self.assertFalse(evidence.sizes_trusted)
        self.assertIn(intake.UNITS_UNKNOWN, evidence.notes)
        self.assertIn(intake._CONVERTER_NOTES["objects_truncated"], evidence.notes)
        self.assertFalse(any("Ignore me" in note for note in evidence.notes))
        # Untrusted sizes never reach the AI's facts; the pictures still go with the draft.
        payload = intake.apply_design_evidence({"images": []}, evidence, max_images=8)
        facts = intake.prompt_facts(payload)
        self.assertEqual((facts["booth"]["width"], facts["booth"]["depth"], facts["booth"]["height"]),
                         (None, None, None))
        self.assertEqual({part["width"] for part in facts["parts"]}, {None})
        self.assertEqual(len(payload["images"]), 4)

    def test_an_obj_file_is_sniffed_from_its_text_and_converted(self):
        data = b"# exported\n\nmtllib booth.mtl\no Booth\nv 0 0 0\n"
        transport = Transport()
        evidence = intake.read_design(data, name="Booth.OBJ", converter=helper(transport))
        self.assertEqual(evidence.source.kind, "obj")
        self.assertEqual(transport.calls[0][2], "obj")
        self.assertIsNone(intake.sniff(b"hello world\nv 0 0 0\n"))
        self.assertIsNone(intake.sniff(b"v 0 0 0\x00\n"))

    def test_an_answer_for_another_kind_is_refused(self):
        with self.assertRaises(intake.IntakeRefused) as caught:
            intake.read_design(BLEND, converter=helper(Transport(body=answer("fbx"))))
        self.assertEqual(caught.exception.code, "converter_failed")

    def test_the_api_formats_are_unchanged(self):
        # The Quotation API's create input is generated from DESIGN_FORMATS (#306); converted kinds are not
        # offered there until the background job exists.
        self.assertEqual(dict(intake.DESIGN_FORMATS), {"zip": ("application/zip", "package_bytes"),
                                                       "glb": ("model/gltf-binary", "glb_bytes")})
        self.assertEqual(set(intake.CONVERTED_FORMATS), converter.CONVERTED_KINDS)

    def test_a_glb_named_like_a_converted_file_is_a_name_mismatch(self):
        # The one change the Quotation API sees (G2 PR 540 L4): .obj joined the names read_design checks, so
        # a .glb named booth.obj is refused like one named booth.blend, .fbx or .3ds.
        for name in ("booth.obj", "booth.OBJ", "booth.blend", "booth.fbx", "booth.3ds"):
            with self.subTest(name=name), self.assertRaises(intake.IntakeRefused) as caught:
                intake.read_design(BOOTH_GLB, name=name)
            self.assertEqual(caught.exception.code, "model_mismatch")
        self.assertEqual(intake.read_design(BOOTH_GLB, name="booth.glb").source.kind, "glb")


class OverallSizeTests(unittest.TestCase):
    """The app takes sizes from the .glb, so a .glb that disagrees with what the helper measured is refused."""

    def read(self, size, known=True):
        body = answer(facts={"units": {"known": known}, "size": size, "notes": []})
        return intake.read_design(BLEND, name="booth.blend", converter=helper(Transport(body=body)))

    def test_a_glb_of_another_size_than_was_measured_is_refused(self):
        # A part the pictures leave out but the .glb keeps made a 6 m booth 22 m, trusted (G2 PR 562 L3); a
        # part missing from the .glb shrinks it. Each side counts, and which side is which.
        for size in ([6.0, 6.0, 2.0], [2.0, 6.0, 3.0], [6.0, 2.0, 3.0], [22.0, 22.0, 3.0], [6.0, 3.0, 6.0],
                     [6.0, 6.0, 3.1], [0, 0, 0]):
            for known in (True, False):
                with self.subTest(size=size, known=known), self.assertRaises(intake.IntakeRefused) as caught:
                    self.read(size, known)
                self.assertEqual((caught.exception.code, caught.exception.cause), ("model_incomplete", "answer_size"))
                # The same file would fail again, so staff are told what to send, never to try again.
                self.assertIn("Send the design package or a .glb export instead.", caught.exception.message)
                self.assertNotIn("again", caught.exception.message)

    def test_rounding_is_not_a_disagreement(self):
        for size in ([6.0, 6.0, 3.0], [6, 6, 3], [6.004, 5.996, 3.004]):
            with self.subTest(size=size):
                self.assertEqual(self.read(size).booth.width, 6)

    def test_a_glb_with_nothing_in_it_is_refused(self):
        empty = glb({"asset": {"version": "2.0"}, "scenes": [{"nodes": [0]}], "nodes": [{"name": "comp__1__floor"}]})
        with self.assertRaises(intake.IntakeRefused) as caught:
            intake.read_design(BLEND, converter=helper(Transport(body=answer(glb=b64(empty)))))
        self.assertEqual((caught.exception.code, caught.exception.cause), ("model_incomplete", "answer_size"))

    def test_shapes_that_differ_between_pictures_parts_and_render_are_noted_in_plain_words(self):
        facts = dict(answer()["facts"], notes=["parts_missing"])
        evidence = intake.read_design(BLEND, converter=helper(Transport(body=answer(facts=facts))))
        self.assertTrue(evidence.sizes_trusted)
        note, = (note for note in evidence.notes if ".glb export" in note)
        # The code stands for each of these (docs/blender-helper.md): a shape that is in one of the three and not in another,
        # one of another size, and a hole that one of them shows.
        for words in ("may differ", "its pictures", "its measured parts", "the design's own render", "missing", "another size", "hole"):
            with self.subTest(words):
                self.assertIn(words, note)
        self.assertLessEqual(len(note), 230)


class RefusalMappingTests(unittest.TestCase):
    def refusal(self, transport):
        with self.assertRaises(intake.IntakeRefused) as caught:
            helper(transport).convert("blend", BLEND)
        return caught.exception

    def test_each_helper_refusal_has_a_plain_message(self):
        expected = {"busy": "converter_busy", "too_large": "model_too_large", "too_slow": "model_too_complex",
                    "out_of_memory": "model_too_complex", "output_too_large": "model_too_complex",
                    "unreadable": "model_unreadable", "nothing_to_show": "model_unreadable",
                    "wrong_kind": "model_unreadable", "unauthorised": "converter_failed",
                    "bad_request": "converter_failed", "failed": "converter_failed"}
        for code, refusal in expected.items():
            with self.subTest(code=code):
                caught = self.refusal(Transport(status=422, body={"error": code}))
                self.assertEqual(caught.code, refusal)
                self.assertEqual(caught.cause, f"helper_{code}")
                self.assertTrue(caught.message.endswith("."))
                self.assertNotIn("_", caught.message)  # never the helper's code

    def test_an_odd_refusal_is_a_converter_failure_without_echoing_it(self):
        caught = self.refusal(Transport(status=500, body={"error": "<script>"}))
        self.assertEqual((caught.code, caught.cause), ("converter_failed", "helper_status_500"))
        caught = self.refusal(Transport(status=502, body=["not", "an", "object"]))
        self.assertEqual((caught.code, caught.cause), ("converter_failed", "helper_status_502"))

    def test_transport_failures_are_converter_failures(self):
        for error, cause in ((ConnectionRefusedError(), "transport_ConnectionRefusedError"),
                             (TimeoutError(), "transport_TimeoutError"),
                             (socket.timeout(), "transport_TimeoutError"),
                             (http.client.RemoteDisconnected(), "transport_RemoteDisconnected"),
                             (ValueError("too large"), "transport_ValueError"),
                             (json.JSONDecodeError("x", "", 0), "transport_JSONDecodeError")):
            with self.subTest(error=type(error).__name__):
                caught = self.refusal(Transport(error=error))
                self.assertEqual((caught.code, caught.cause), ("converter_failed", cause))

    def test_the_call_has_one_deadline_and_never_shows_the_key(self):
        transport = Transport()
        helper(transport).convert("blend", BLEND)
        self.assertEqual(transport.calls, [("http://helper:8080", KEY, "blend", len(BLEND), converter.DEADLINE_SECONDS)])
        self.assertNotIn(KEY.decode("ascii"), repr(helper(transport)))
        with self.assertRaises(intake.IntakeRefused) as caught:
            helper(transport).convert("stl", b"solid made-up")
        self.assertEqual((caught.exception.code, len(transport.calls)), ("model_unsupported", 1))


class HostileAnswerTests(unittest.TestCase):
    def refused(self, body):
        with self.assertRaises(intake.IntakeRefused) as caught:
            helper(Transport(body=body)).convert("blend", BLEND)
        self.assertEqual(caught.exception.code, "converter_failed")
        return caught.exception.cause

    def test_each_field_is_checked_again(self):
        view = {"name": "front", "mime": "image/jpeg", "data": b64(JPEG)}
        good = answer()["views"]
        cases = {
            "not an object": ([], "answer_shape"),
            "wrong kind": (answer(kind="fbx"), "answer_shape"),
            "glb not base64": (answer(glb="glTF!!!"), "answer_glb"),
            "glb not a str": (answer(glb=123), "answer_glb"),
            "glb not glTF": (answer(glb=b64(b"PK\x03\x04" + b"0" * 16)), "answer_glb"),
            "glb too large": (answer(glb="A" * (4 * ((intake.LIMITS["glb_bytes"] + 2) // 3) + 4)), "answer_glb"),
            "three views": (answer(views=good[:3]), "answer_views"),
            "five views": (answer(views=good + [view]), "answer_views"),
            "repeated view": (answer(views=good[:3] + [view]), "answer_views"),
            "unknown view": (answer(views=good[:3] + [dict(view, name="../top")]), "answer_views"),
            "png view": (answer(views=good[:3] + [dict(view, name="top", mime="image/png")]), "answer_views"),
            "view not jpeg": (answer(views=good[:3] + [dict(view, name="top", data=b64(b"GIF89a"))]), "answer_views"),
            "view too large": (answer(views=good[:3] + [dict(view, name="top", data=b64(
                b"\xff\xd8\xff" + b"0" * converter.VIEW_BYTES))]), "answer_views"),
            "no facts": (answer(facts=None), "answer_facts"),
            "units not an object": (answer(facts={"units": True, "size": [6, 6, 3], "notes": []}), "answer_facts"),
            "notes not a list": (answer(facts={"units": {"known": True}, "size": [6, 6, 3], "notes": "x"}),
                                 "answer_facts"),
        }
        for size in (None, "6 x 6 x 3", [6, 6], [6, 6, 3, 1], [6, 6, None], [6, 6, True], [6, 6, "3"],
                     [6, 6, float("nan")], [6, 6, float("inf")], [6, 6, -3],
                     [6, 6, 10 ** 400]):
            cases[f"size {str(size)[:20]}"] = (answer(facts={"units": {"known": True}, "size": size, "notes": []}), "answer_facts")
        for label, (body, cause) in cases.items():
            with self.subTest(label):
                self.assertEqual(self.refused(body), cause)

    def test_base64_is_read_strictly(self):
        # A lenient decoder skips characters outside the alphabet, so each of these would still decode to the
        # right bytes and pass the glTF and JPEG signature checks.
        good = answer()["views"]
        for stray in ("!", "!!!!", "\n", " "):
            def spoilt(data, stray=stray):
                text = b64(data)
                return text[:8] + stray + text[8:]
            self.assertEqual(base64.b64decode(spoilt(BOOTH_GLB)), BOOTH_GLB)  # control: lenient decoding accepts it
            with self.subTest(stray=stray):
                self.assertEqual(self.refused(answer(glb=spoilt(BOOTH_GLB))), "answer_glb")
                self.assertEqual(self.refused(answer(views=good[:3] + [dict(good[3], data=spoilt(JPEG))])),
                                 "answer_views")

    def test_a_view_may_be_exactly_its_limit_and_not_one_byte_more(self):
        good = answer()["views"]

        def views(size):
            picture = b"\xff\xd8\xff" + b"0" * (size - 3)
            return answer(views=good[:3] + [dict(good[3], data=b64(picture))])

        result = helper(Transport(body=views(converter.VIEW_BYTES))).convert("blend", BLEND)
        self.assertEqual(len(result.views[3].data), converter.VIEW_BYTES)
        # One byte more has the same base64 length, so only the decoded size can refuse it.
        self.assertEqual(len(b64(b"0" * converter.VIEW_BYTES)), len(b64(b"0" * (converter.VIEW_BYTES + 1))))
        self.assertEqual(self.refused(views(converter.VIEW_BYTES + 1)), "answer_views")

    def test_only_a_true_known_counts_and_odd_notes_are_dropped(self):
        result = helper(Transport(body=answer(
            facts={"units": {"known": "yes"}, "size": [6, 6, 3], "notes": ["linked_file_missing", 7, "x" * 41, "Bad Code", "a/b"]},
            extra="ignored"))).convert("blend", BLEND)
        self.assertFalse(result.units_known)
        self.assertEqual(result.notes, ("linked_file_missing",))
        self.assertEqual(result.glb, BOOTH_GLB)


class SettingsTests(unittest.TestCase):
    def test_both_settings_make_a_helper_and_neither_means_none(self):
        made = converter.converter_from_environ({converter.URL_SETTING: "http://helper:8080",
                                                 converter.KEY_SETTING: "s" * 32})
        self.assertIsInstance(made, converter.HelperConverter)
        self.assertNotIn("s" * 32, repr(made))
        self.assertIsInstance(converter.converter_from_environ({}), converter.NoConverter)

    def test_half_set_or_weak_settings_stop_start_up(self):
        for environ in ({converter.URL_SETTING: "http://helper:8080"},
                        {converter.KEY_SETTING: "s" * 32},
                        {converter.URL_SETTING: "http://helper:8080", converter.KEY_SETTING: "short"},
                        {converter.URL_SETTING: "https://helper.example.com", converter.KEY_SETTING: "s" * 32},
                        {converter.URL_SETTING: "http://helper:8080/?q=1", converter.KEY_SETTING: "s" * 32},
                        {converter.URL_SETTING: "helper:8080", converter.KEY_SETTING: "s" * 32}):
            with self.subTest(environ=sorted(environ)):
                with self.assertRaises(ValueError) as caught:
                    converter.converter_from_environ(environ)
                self.assertNotIn("s" * 32, str(caught.exception))


class _SlowAnswer:
    """A server that answers with headers, then sends its body one byte every half second."""

    def __init__(self, test, length=b"10", body=b"{}"):
        self.listener = socket.socket()
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen(1)
        self.port = self.listener.getsockname()[1]
        self.length, self.body = length, body
        test.addCleanup(self.listener.close)
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        connection, _ = self.listener.accept()
        with connection:
            connection.settimeout(10)
            seen = b""
            while b"\r\n\r\n" not in seen:
                seen += connection.recv(65536)
            connection.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: " + self.length + b"\r\n\r\n")
            try:
                for byte in self.body:
                    connection.sendall(bytes([byte]))
                    time.sleep(0.5)
            except OSError:
                pass


class _Server:
    """A one-connection server: reads the request headers, then runs script(connection)."""

    def __init__(self, test, script):
        self.listener = socket.socket()
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen(1)
        self.url = f"http://127.0.0.1:{self.listener.getsockname()[1]}"
        self.script = script
        test.addCleanup(self.listener.close)
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        connection, _ = self.listener.accept()
        with connection:
            connection.settimeout(60)
            seen = b""
            while b"\r\n\r\n" not in seen:
                seen += connection.recv(65536)
            try:
                self.script(connection)
            except OSError:
                pass


def _full_answer(body):
    return lambda connection: connection.sendall(
        b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n" % len(body) + body)


def _drip(prefix):
    """Sends prefix, then one more header byte every half second for 30 s: the header never ends."""
    def script(connection):
        connection.sendall(prefix)
        end = time.monotonic() + 30
        while time.monotonic() < end:
            connection.sendall(b"a")
            time.sleep(0.5)
    return script


class ClientLimitTests(unittest.TestCase):
    def test_the_whole_call_stops_at_its_deadline(self):
        server = _SlowAnswer(self, length=b"40", body=b" " * 40)
        started = time.monotonic()
        with self.assertRaises(TimeoutError):
            helper_client.convert(f"http://127.0.0.1:{server.port}", KEY, "blend", BLEND, timeout=2.0)
        self.assertLess(time.monotonic() - started, 5.0)

    def test_header_bytes_sent_slowly_still_stop_at_the_deadline(self):
        # G2 PR 540 L1: the interim "100 Continue" header and the final status line and headers.
        for prefix in (b"HTTP/1.1 100 Continue\r\nX-Slow: ", b"HTTP/1.1 200 OK\r\nX-Slow: "):
            with self.subTest(prefix=prefix):
                server = _Server(self, _drip(prefix))
                outcome = {}

                def call():
                    started = time.monotonic()
                    try:
                        helper_client.convert(server.url, KEY, "blend", BLEND, timeout=2.0)
                        outcome["result"] = "returned"
                    except BaseException as error:  # noqa: BLE001 - the test reports whatever leaves
                        outcome["result"] = type(error).__name__
                    outcome["seconds"] = time.monotonic() - started

                worker = threading.Thread(target=call, daemon=True)
                worker.start()
                worker.join(8.0)
                self.assertEqual(outcome.get("result"), "TimeoutError", "still running after 8 s with timeout=2")
                self.assertLess(outcome["seconds"], 5.0)

    def test_a_late_byte_then_silence_stops_at_the_deadline(self):
        # G2 PR 540 L10: the read that is waiting when the deadline comes started late, after a late byte.
        def script(connection):
            connection.sendall(b"HTTP/1.1 200 OK\r\nX-Slow: ")
            time.sleep(1.7)
            connection.sendall(b"a")
            time.sleep(10)

        server = _Server(self, script)
        started = time.monotonic()
        with self.assertRaises(TimeoutError):
            helper_client.convert(server.url, KEY, "blend", BLEND, timeout=2.0)
        self.assertLess(time.monotonic() - started, 3.0)

    def test_sending_gets_only_the_time_left(self):
        # A helper that neither answers nor reads: the file goes out after the wait for "100 Continue", so
        # sending it may take what that wait left, not the whole time limit again.
        server = _Server(self, lambda connection: time.sleep(10))
        started = time.monotonic()
        with unittest.mock.patch.object(helper_client, "CONTINUE_WAIT", 1.5):
            with self.assertRaises(TimeoutError):
                helper_client.convert(server.url, KEY, "blend", BLEND + b"0" * (32 * 1024 * 1024), timeout=2.0)
        self.assertLess(time.monotonic() - started, 3.0)

    def test_headers_then_silence_is_a_timeout_not_an_empty_answer(self):
        # G2 PR 540 L6: nothing of the body has arrived when the deadline comes.
        def script(connection):
            connection.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\n")
            time.sleep(10)

        server = _Server(self, script)
        with self.assertRaises(TimeoutError):
            helper_client.convert(server.url, KEY, "blend", BLEND, timeout=1.0)

    def test_an_answer_that_ends_early_is_refused(self):
        # The same gap without a deadline: what did arrive is valid JSON, or nothing at all.
        for body in (b"", b'{"kind":"blend"}'):
            with self.subTest(body=body):
                server = _Server(self, lambda connection, body=body: connection.sendall(
                    b"HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\n" + body))
                with self.assertRaisesRegex(ValueError, "ended early"):
                    helper_client.convert(server.url, KEY, "blend", BLEND, timeout=5.0)

    def test_an_answer_that_closes_the_connection_is_a_plain_refusal(self):
        # G2 PR 540 L9: the helper answers HTTP/1.1 and never sends Connection: close; a proxy or another
        # server in its place might.
        body = json.dumps(answer()).encode("ascii")
        for head in (b"HTTP/1.1 200 OK\r\nConnection: close\r\n", b"HTTP/1.0 200 OK\r\n",
                     b"HTTP/1.1 503 Unavailable\r\nConnection: close\r\n"):
            with self.subTest(head=head):
                server = _Server(self, lambda connection, head=head: connection.sendall(
                    head + b"Content-Length: %d\r\n\r\n" % len(body) + body))
                with self.assertRaises(intake.IntakeRefused) as caught:
                    converter.HelperConverter(server.url, KEY, deadline=30.0).convert("blend", BLEND)
                self.assertEqual((caught.exception.code, caught.exception.cause),
                                 ("converter_failed", "transport_ValueError"))

    def test_each_counted_mark_bounds_its_own_shape(self):
        # G2 PR 540 L8: each body is over the limit only because of one mark; without that mark in the count
        # it would be parsed, to 45 (lists), 38 (objects) and 5 (items) times its size.
        cap, deep = helper_client.MAX_ANSWER_ITEMS, 100
        chains = cap // deep + 1
        bodies = {
            b"[": b"[" + b",".join([b"[" * deep + b"]" * deep] * chains) + b"]",
            b"{": b"[" + b",".join([b'{"":' * deep + b"0" + b"}" * deep] * chains) + b"]",
            b",": b"[" + b"0," * (cap + 1) + b"0]",
        }
        for mark, body in bodies.items():
            with self.subTest(mark=mark):
                others = sum(body.count(other) for other in bodies if other != mark)
                self.assertGreater(body.count(mark), cap)
                self.assertLess(others, cap // 10)  # control: the other two marks alone would let it through
                server = _Server(self, _full_answer(body))
                with self.assertRaisesRegex(ValueError, "too many parts"):
                    helper_client.convert(server.url, KEY, "blend", BLEND, timeout=30.0)

    def test_an_answer_of_many_small_containers_is_refused_before_it_is_parsed(self):
        # G2 PR 540 L2: about 10 MiB of empty lists, well under the 100 MiB answer cap, parsed to over 200 MiB.
        body = b"[" + b"[]," * 3_500_000 + b"[]]"
        server = _Server(self, _full_answer(body))
        tracemalloc.start()
        try:
            with self.assertRaises(ValueError):
                helper_client.convert(server.url, KEY, "blend", BLEND, timeout=30.0)
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        self.assertLess(peak, 3 * len(body))

    def test_a_deeply_nested_answer_is_a_plain_refusal(self):
        # G2 PR 540 L2: RecursionError must not leave the converter.
        server = _Server(self, _full_answer(b"[" * 200_000 + b"]" * 200_000))
        with self.assertRaises(intake.IntakeRefused) as caught:
            converter.HelperConverter(server.url, KEY, deadline=30.0).convert("blend", BLEND)
        self.assertEqual(caught.exception.code, "converter_failed")

    def test_a_real_answer_still_goes_through_the_client(self):
        # Positive control for the answer bounds: a full, valid answer over HTTP.
        server = _Server(self, _full_answer(json.dumps(answer()).encode("ascii")))
        evidence = intake.read_design(BLEND, name="booth.blend",
                                      converter=converter.HelperConverter(server.url, KEY, deadline=30.0))
        self.assertEqual(evidence.source.kind, "blend")
        self.assertEqual(sorted(view.name for view in evidence.views), sorted(converter.VIEW_NAMES))

    def test_an_answer_without_a_length_or_over_the_cap_is_not_read(self):
        for length in (b"", b"101", b"1e3", b"\xd9\xa1\xd9\xa2"):
            with self.subTest(length=length):
                server = _SlowAnswer(self, length=length)
                with self.assertRaisesRegex(ValueError, "no length or is too large"):
                    helper_client.convert(f"http://127.0.0.1:{server.port}", KEY, "blend", BLEND, timeout=5.0,
                                          max_answer_bytes=100)


def _load_service():
    spec = importlib.util.spec_from_file_location("sqag_helper_service_s2", ROOT / "blender_helper" / "service.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


# Stands in for Blender: writes four JPEG views, the booth .glb and facts, as convert.py does. Takes the
# kind, input, output folder and threads, plus the facts limit when the service passes one.
FAKE_BLENDER = r'''
import json, os, sys
kind, source, out = sys.argv[sys.argv.index("--") + 1:][:3]
for name in ("front", "left", "right", "top"):
    with open(os.path.join(out, "view-%s.jpg" % name), "wb") as handle:
        handle.write(JPEG)
with open(os.path.join(out, "model.glb"), "wb") as handle:
    handle.write(GLB)
facts = {"schema": "sqag.helper-facts/1", "blender": "5.2.6 LTS", "kind": kind,
         "units": {"known": True, "scale_to_metres": 1.0}, "size": [6.0, 6.0, 3.0],
         "counts": {"objects": 1, "triangles": 12}, "objects": [], "views": ["front", "left", "right", "top"],
         "notes": []}
with open(os.path.join(out, "facts.json"), "w") as handle:
    json.dump(facts, handle)
'''


@unittest.skipUnless(os.name == "posix", "The helper service runs only in its Linux container")
class RealHelperTests(unittest.TestCase):
    """The real service and the real signing client over HTTP; only Blender is a stand-in."""

    def setUp(self):
        self.start()

    def start(self, seconds=0.0, **limits):
        """A helper whose Blender takes this many seconds a file."""
        service = _load_service()
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        fake = root / "blender"
        fake.write_text(f"#!{sys.executable}\nimport time\ntime.sleep({seconds})\nJPEG = {JPEG!r}\n"
                        f"GLB = {BOOTH_GLB!r}\n" + FAKE_BLENDER, encoding="ascii")
        fake.chmod(0o755)
        (root / "scratch").mkdir()
        settings = service.Settings(key=KEY, blender=str(fake), blender_version="5.2.6", convert_script="/dev/null",
                                    addons="/addons", scratch=str(root / "scratch"), sweep_strays=False, **limits)
        server = service.http.server.ThreadingHTTPServer(("127.0.0.1", 0), service.Handler)
        server.daemon_threads = True
        server.service = service.HelperService(settings)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.url = f"http://127.0.0.1:{server.server_address[1]}"
        self.service = server.service

    def in_parallel(self, files, made):
        """Each file through its own converter at the same moment; the outcome per file, in order."""
        outcomes = [None] * len(files)

        def job(index, data):
            try:
                outcomes[index] = intake.read_design(data, name="booth.blend", converter=made).source.kind
            except intake.IntakeRefused as refusal:
                outcomes[index] = (refusal.code, refusal.cause)

        threads = [threading.Thread(target=job, args=item, daemon=True) for item in enumerate(files)]
        for thread in threads:
            thread.start()
        return threads, outcomes

    def test_files_waiting_in_the_helper_are_not_given_up(self):
        # G2 PR 540 L3: one file runs and two wait, so the last needs three conversions' time. Shipped times
        # scaled by 1/100: the helper's limit 600 s -> 6 s, and the converter's own deadline alike.
        limit = 6.0
        self.start(seconds=2.5, time_limit=limit)
        scale = limit / type(self.service.settings).time_limit
        made = converter.HelperConverter(self.url, KEY, deadline=converter.DEADLINE_SECONDS * scale)
        threads, outcomes = self.in_parallel([BLEND + mark for mark in (b"A", b"B", b"C")], made)
        until = time.monotonic() + 2.0
        while self.service._admitted < 3 and time.monotonic() < until:
            time.sleep(0.02)
        with self.assertRaises(intake.IntakeRefused) as caught:  # control: a fourth is told at once
            made.convert("blend", BLEND + b"D")
        self.assertEqual(caught.exception.code, "converter_busy")
        for thread in threads:
            thread.join(30)
        self.assertEqual(outcomes, ["blend", "blend", "blend"])

    def test_the_deadline_covers_the_helper_queue(self):
        settings = type(self.service.settings)
        self.assertEqual(converter.HELPER_SECONDS, settings.time_limit)
        self.assertEqual(converter.HELPER_PLACES, 1 + settings.max_waiting)
        # Sending may take the whole signature window; the answer still has to be read after the last conversion.
        self.assertGreaterEqual(converter.DEADLINE_SECONDS,
                                (1 + settings.max_waiting) * settings.time_limit + settings.clock_skew + 60)

    def test_the_same_file_twice_in_one_second_is_converted_twice(self):
        # G2 PR 540 L3: two staff may send the same design at the same moment; only a copied request is a replay.
        moment = time.time()
        made = converter.HelperConverter(self.url, KEY, deadline=30.0,
                                         transport=partial(helper_client.convert, now=lambda: moment))
        threads, outcomes = self.in_parallel([BLEND, BLEND], made)
        for thread in threads:
            thread.join(30)
        self.assertEqual(outcomes, ["blend", "blend"])

    def test_a_blend_file_goes_through_the_helper_to_evidence(self):
        evidence = intake.read_design(BLEND, name="booth.blend",
                                      converter=converter.HelperConverter(self.url, KEY, deadline=30.0))
        self.assertEqual(evidence.source.kind, "blend")
        self.assertEqual(sorted(view.name for view in evidence.views), sorted(converter.VIEW_NAMES))
        self.assertEqual((evidence.booth.width, evidence.booth.depth, evidence.booth.height), (6.0, 6.0, 3.0))
        self.assertTrue(evidence.sizes_trusted)

    def test_a_wrong_key_is_a_converter_failure(self):
        with self.assertRaises(intake.IntakeRefused) as caught:
            intake.read_design(BLEND, converter=converter.HelperConverter(self.url, b"w" * 32, deadline=30.0))
        self.assertEqual((caught.exception.code, caught.exception.cause), ("converter_failed", "helper_unauthorised"))

    def test_the_obj_rule_matches_the_helper(self):
        service = _load_service()
        samples = [b"v 0 0 0\n", b"# c\n\n  o Booth\n", b"hello\nv 0 0 0\n", b"v 0 0 0\x00", b"", b"\n\n",
                   b"#only a comment", b"mtllib a.mtl", b"vt 0 0\r\nf 1 2 3\r\n", b"V 0 0 0\n", b"{\"asset\": 1}"]
        for sample in samples:
            with self.subTest(sample=sample):
                self.assertEqual(intake._looks_like_obj(sample), service.kind_matches("obj", sample))
        self.assertEqual(intake._OBJ_KEYWORDS, service._OBJ_KEYWORDS)


import unittest.mock  # noqa: E402  (used by the cap test)

if __name__ == "__main__":
    unittest.main()
