"""Times every answer of the local test servers and reports the slow ones with what every thread was doing (#575)."""
import faulthandler
import sys
import threading
import time


class SlowAnswers:
    """The requests being answered now, over every local test server of this process.

    A CI runner can stall one that saves something, and the app can be slow: the stacks in the leg's log tell them apart.
    faulthandler has one timer for the whole process, and it fires even while a thread holds the interpreter, so it is
    always set for the request that reaches the limit next.
    """

    def __init__(self, limit_seconds):
        self.limit_seconds = limit_seconds
        self._lock = threading.Lock()
        self._started = {}

    def started(self):
        request = object()
        with self._lock:
            self._started[request] = time.perf_counter()
            self._set_timer()
        return request

    def finished(self, request, method, path):
        with self._lock:
            seconds = time.perf_counter() - self._started.pop(request)
            self._set_timer()
        if seconds > self.limit_seconds:
            print(f"Waited {seconds:.1f} s for the local test server to answer {method} {path.partition('?')[0]}; "
                  "the stacks above show what it was doing.", file=sys.__stderr__, flush=True)

    def _set_timer(self):
        now = time.perf_counter()
        left = [started + self.limit_seconds - now for started in self._started.values()]
        left = [seconds for seconds in left if seconds > 0]
        if left:
            faulthandler.dump_traceback_later(max(min(left), 0.001), file=sys.__stderr__)
        else:
            faulthandler.cancel_dump_traceback_later()

    def timed(self, handler_class):
        """The same request handler, timed from its request line to the end of its answer."""
        answers = self

        class TimedHandler(handler_class):
            timed_request = None

            def parse_request(self):
                self.timed_request = answers.started()
                return super().parse_request()

            def handle_one_request(self):
                try:
                    super().handle_one_request()
                finally:
                    request, self.timed_request = self.timed_request, None
                    if request is not None:
                        answers.finished(request, getattr(self, "command", None), getattr(self, "path", ""))

        return TimedHandler


SLOW_ANSWERS = SlowAnswers(limit_seconds=3)
