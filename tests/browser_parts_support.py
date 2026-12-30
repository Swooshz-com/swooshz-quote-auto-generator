"""The parts of a browser script as tests of one class, two at a time: each part has a server and a browser of its own."""
from concurrent.futures import ThreadPoolExecutor

from tests.test_duplicate_quote_browser import run_part


def part(name):
    def test(self):
        self.runs[name].result()
    test.part = name
    return test


class BrowserParts:
    """Mixed into a TestCase that names its `script` and has a `part(...)` for each test."""
    script = ""

    @classmethod
    def setUpClass(cls):
        pool = ThreadPoolExecutor(2)
        cls.addClassCleanup(pool.shutdown, cancel_futures=True)
        tests = {name: test.part for name, test in vars(cls).items() if hasattr(test, "part")}
        cls.runs = {name: pool.submit(run_part, cls(test), name, cls.script) for test, name in tests.items()}
