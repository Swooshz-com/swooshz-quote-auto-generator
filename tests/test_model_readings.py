"""What the app keeps of a read 3D file, and one conversion for many who ask at once (#447). No server, no network: the
converter's own checked client with a stand-in for the network. tests/test_staff_design_files.py runs the same through jobs."""
import contextlib
import hashlib
import threading
import unittest

from tests import test_design_converter as conversions
from tests.test_model_intake import booth_glb_document, full_package, glb
from webapp import model_readings
from webapp.model_intake import IntakeRefused
from webapp.model_readings import DesignFile, ModelReadings

WAIT = 20  # seconds; only a failing test waits so long


def blend(number=0):
    return conversions.BLEND + bytes([number])


class Network(conversions.Transport):
    """Answers for the kind it is asked; `during` runs while the converter has the file."""

    during = staticmethod(lambda: None)

    def __call__(self, url, key, kind, data, *, timeout):
        self.during()
        return super().__call__(url, key, kind, data, timeout=timeout)


class ModelReadingsTest(unittest.TestCase):
    def setUp(self):
        self.now, self.network = 0.0, Network()
        self.loads, self.signs = [], []

    def readings(self, **options):
        return ModelReadings(conversions.helper(self.network), clock=lambda: self.now, **options)

    @contextlib.contextmanager
    def sign(self):
        self.signs.append("on")
        try:
            yield
        finally:
            self.signs.append("off")

    def file(self, content=None, kind="blend", workspace="w1", quote="q1", load=None):
        content = blend() if content is None else content

        def loaded():
            self.loads.append(quote)
            return content
        return DesignFile(workspace, quote, kind, hashlib.sha256(content).hexdigest(), load or loaded)

    def read(self, readings, draw_glb=True, **file):
        return readings.read(self.file(**file), draw_glb=draw_glb, waiting=self.sign)

    def read_beside(self, readings, results, **file):
        """Another thread that reads; it adds what it got to `results`."""
        def work():
            try:
                results.append(self.read(readings, **file).how)
            except Exception as refused:
                results.append(getattr(refused, "code", type(refused).__name__))
        thread = threading.Thread(target=work, daemon=True)
        thread.start()
        return thread

    def test_one_file_is_converted_once_for_its_workspace(self):
        readings = self.readings()
        first = self.read(readings)
        self.assertEqual((first.how, self.signs), ("converted", ["on", "off"]))
        again = self.read(readings, quote="q2")
        self.assertEqual((again.how, self.signs, self.loads), ("kept", ["on", "off"], ["q1"]))
        self.assertIs(again.evidence, first.evidence)
        self.assertEqual(self.read(readings, workspace="w2").how, "converted", "never the answer of another workspace")
        self.assertEqual(self.read(readings, content=blend(1)).how, "converted")
        self.assertEqual(len(self.network.calls), 3)

    def test_a_package_and_a_glb_with_a_picture_beside_it_need_no_converter_and_are_not_kept(self):
        readings = self.readings()
        for kind, content, draw in (("zip", full_package(), True), ("glb", glb(booth_glb_document()), False)):
            self.assertEqual(self.read(readings, draw, kind=kind, content=content).how, "read")
        self.assertEqual((self.network.calls, self.signs, readings.size_bytes), ([], [], 0))
        self.assertEqual(self.read(readings, True, kind="glb", content=glb(booth_glb_document())).how, "converted")

    def test_it_goes_after_two_unused_hours(self):
        readings = self.readings()
        self.read(readings)
        self.now = 7000
        self.assertEqual(self.read(readings).how, "kept")
        self.now = 14_200
        readings.drop_unused()
        self.assertGreater(readings.size_bytes, 0, "used 7,200 s ago")
        self.now = 14_201
        readings.drop_unused()
        self.assertEqual(readings.size_bytes, 0)

    def test_the_longest_unused_makes_room(self):
        self.assertEqual(model_readings.MAX_KEPT_BYTES, 64 * 1024 * 1024)
        probe = self.readings()
        self.read(probe)
        readings = self.readings(max_bytes=2 * probe.size_bytes)
        for number in (0, 1, 0, 2):  # 1 is the longest unused when 2 comes
            self.read(readings, content=blend(number))
        self.assertEqual([self.read(readings, content=blend(number)).how for number in (0, 2, 1)], ["kept", "kept", "converted"])
        self.assertLessEqual(readings.size_bytes, 2 * probe.size_bytes)
        small = self.readings(max_bytes=probe.size_bytes - 1)
        self.read(small)
        self.assertEqual(small.size_bytes, 0)

    def test_a_refusal_is_not_kept(self):
        readings = self.readings()
        self.network.status, self.network.body = 422, {"error": "unreadable"}
        with self.assertRaises(IntakeRefused):
            self.read(readings)
        self.network.status, self.network.body = 200, None
        self.assertEqual(self.read(readings).how, "converted")
        self.assertEqual(self.signs, ["on", "off"] * 2)

    def test_a_deleted_quote_takes_it_along_and_a_quote_that_still_holds_it_does_not(self):
        readings, file = self.readings(), self.file()
        self.read(readings)
        self.read(readings, quote="q2")
        self.assertTrue(readings.uses("w1", "q2"))
        for workspace, quote, held in (("w1", "q3", frozenset()), ("w2", "q1", frozenset()), ("w1", "q1", frozenset({file.sha256}))):
            readings.forget(workspace, quote, held)
            self.assertGreater(readings.size_bytes, 0)
        readings.forget("w1", "q2")
        self.assertEqual((readings.size_bytes, readings.uses("w1", "q1")), (0, False))

    def test_the_same_file_twice_at_once_is_one_conversion_and_both_wait_under_the_sign(self):
        readings, results = self.readings(places=1), []
        working, go_on = threading.Event(), threading.Event()
        self.network.during = lambda: (working.set(), go_on.wait(WAIT))
        threads = [self.read_beside(readings, results)]
        self.assertTrue(working.wait(WAIT))
        threads.append(self.read_beside(readings, results, quote="q2"))
        self.wait_for(lambda: len(self.signs) == 2)
        self.assertEqual(self.signs, ["on", "on"])
        go_on.set()
        for thread in threads:
            thread.join(WAIT)
        self.assertEqual((sorted(results), len(self.network.calls), self.loads), (["converted", "kept"], 1, ["q1"]))
        readings.forget("w1", "q2")
        self.assertEqual(readings.size_bytes, 0, "the second quote used it too")

    def wait_for(self, condition):
        pause = threading.Event()
        for _ in range(WAIT * 100):
            if condition():
                return
            pause.wait(0.01)
        self.fail("It never happened.")

    def test_who_waits_gets_what_is_said_of_the_file_but_not_what_is_said_of_the_first_quote(self):
        """The first quote can lose its file, or its storage can fail: that is its own, whatever the code. What the converter says is
        of the file, which the others hold too."""
        cases = (("the first quote lost the file", IntakeRefused("staff_model_not_held"), ["converted", "staff_model_not_held"], ["q2"]),
                 ("its storage failed", OSError("synthetic"), ["OSError", "converted"], ["q2"]),
                 ("the file is broken", None, ["model_unreadable"] * 2, ["q1"]))
        for name, own, wanted, loads in cases:
            with self.subTest(name):
                self.signs.clear(), self.network.calls.clear(), self.loads.clear()
                readings, results = self.readings(), []
                working, go_on = threading.Event(), threading.Event()

                def broken():
                    working.set()
                    go_on.wait(WAIT)
                    raise own
                if own is None:
                    self.network.status, self.network.body = 422, {"error": "unreadable"}
                    self.network.during = lambda: (working.set(), go_on.wait(WAIT))
                first = self.read_beside(readings, results, load=broken if own else None)
                self.assertTrue(working.wait(WAIT))
                signs = len(self.signs)
                second = self.read_beside(readings, results, quote="q2")
                self.wait_for(lambda: len(self.signs) > signs)
                go_on.set()
                first.join(WAIT), second.join(WAIT)
                self.assertEqual((sorted(results), self.loads, len(self.network.calls)), (wanted, loads, 1))

    def test_each_of_many_who_wait_reads_its_own_file_once(self):
        """Every one of them lost it: each is told so, and none goes round for ever."""
        readings, results, loads = self.readings(), [], []
        go_on = threading.Event()

        def lost(quote):
            def load():
                loads.append(quote)
                go_on.wait(WAIT)
                raise IntakeRefused("staff_model_not_held")
            return load
        threads = [self.read_beside(readings, results, quote="q1", load=lost("q1"))]
        self.wait_for(lambda: loads)
        threads += [self.read_beside(readings, results, quote=quote, load=lost(quote)) for quote in ("q2", "q3", "q4")]
        self.wait_for(lambda: len(self.signs) == 3)
        go_on.set()
        for thread in threads:
            thread.join(WAIT)
        self.assertEqual((results, sorted(loads), self.network.calls), (["staff_model_not_held"] * 4, ["q1", "q2", "q3", "q4"], []))

    def test_a_file_over_the_converters_places_is_refused_unread_and_the_place_comes_back(self):
        readings, results = self.readings(), []
        self.assertEqual(model_readings.HELPER_PLACES, 3)
        inside, go_on = threading.Semaphore(0), threading.Event()
        self.network.during = lambda: (inside.release(), go_on.wait(WAIT))
        threads = [self.read_beside(readings, results, content=blend(number)) for number in range(3)]
        for _ in threads:
            self.assertTrue(inside.acquire(timeout=WAIT))
        self.loads.clear()
        for kind, content in (("blend", blend(9)), ("glb", glb(booth_glb_document()))):
            with self.assertRaises(IntakeRefused) as caught:
                self.read(readings, kind=kind, content=content)
            self.assertEqual(caught.exception.code, "converter_busy")
            self.assertEqual("add a picture or PDF" in caught.exception.message, kind == "glb")
        self.assertEqual(self.loads, [])
        go_on.set()
        for thread in threads:
            thread.join(WAIT)
        self.assertEqual(results, ["converted"] * 3)
        self.assertEqual(self.read(readings, content=blend(9)).how, "converted")

    def test_what_is_converted_for_a_quote_deleted_meanwhile_is_not_kept(self):
        readings = self.readings()
        self.network.during = lambda: readings.forget("w1", "q1")
        self.assertEqual(self.read(readings).how, "converted")
        self.assertEqual(readings.size_bytes, 0)


if __name__ == "__main__":
    unittest.main()
