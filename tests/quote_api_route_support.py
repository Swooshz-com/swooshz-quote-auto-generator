"""Runs quote service calls behind the real v1 route, for tests.

Each call is a real HTTP request through the server's dispatch, its per-address count and the real
admission over the test's registry. The v1 adapter does not exist yet, so the admission here stands in for
it: once the call is admitted, it runs the test's service call with the context the route produced.
"""
from __future__ import annotations

import contextlib
import http.client
import os
import threading
from unittest import mock

from tests.test_quote_api_auth import SECRET, encoded
from webapp import quote_api_auth as auth
from webapp import quote_service as qs
from webapp import server

ADMISSION = "/api/v1/admission"
ROUTES = {"create": ("POST", "/api/v1/quote-requests"), "draft": ("POST", "/api/v1/quote-requests/qr-test/drafts"),
          "price": ("POST", "/api/v1/quote-steps/price"), "export": ("POST", "/api/v1/quote-requests/qr-test/exports"),
          "poll": ("GET", "/api/v1/jobs/job-test"), "basis": ("GET", "/api/v1/quote-requests/qr-test")}


class RouteCalls:
    def __init__(self, test, *, limit: int):
        self._work = self._outcome = None
        self._admission = auth.QuoteApiAdmission(registry=test.registry, clock=lambda: test.now)
        stack = contextlib.ExitStack()
        test.addCleanup(stack.close)
        stack.enter_context(mock.patch.dict(os.environ, {
            "SQAG_DISABLE_DOTENV": "1", "APP_MODE": "local", auth.SERVICE_FLAG: "true"}))
        stack.enter_context(mock.patch.dict(server.POST_RATE_LIMITS, {ADMISSION: limit}))
        stack.enter_context(mock.patch.object(server, "write_local_log"))
        stack.enter_context(mock.patch.object(server, "safe_stderr"))
        for buckets in (server.RATE_LIMIT_BUCKETS, server.RATE_LIMIT_OVERFLOW_BUCKETS):
            buckets.clear()
            stack.callback(buckets.clear)
        self._httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.QuoteRunnerHandler, quote_api_admission=self)
        thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        thread.start()
        stack.callback(thread.join, 10)
        stack.callback(self._httpd.server_close)
        stack.callback(self._httpd.shutdown)

    def admit(self, **options):
        context = self._admission.admit(**options)
        try:
            answer = self._work(context)
            self._outcome = "replayed" if isinstance(answer, qs.Accepted) and answer.replayed else "ok"
        except qs.ServiceError as error:
            self._outcome = error.code
        return context

    def call(self, credential, operation, work) -> str:
        """work(context) behind the route: "ok", "replayed", the service's refusal, or "admission <status>"
        when the route refused the call before the service saw it."""
        self._work, self._outcome = work, None
        method, path = ROUTES[operation]
        connection = http.client.HTTPConnection("127.0.0.1", self._httpd.server_port, timeout=60)
        try:
            connection.request(method, path, headers={
                auth.SERVICE_HEADER: "sqagq1." + credential + "." + encoded(SECRET)})
            response = connection.getresponse()
            response.read()
        finally:
            connection.close()
        return self._outcome or f"admission {response.status}"

    @staticmethod
    def counted() -> int:
        """Calls counted against this address now."""
        return sum(len(times) for (_, path), times in server.RATE_LIMIT_BUCKETS.items() if path == ADMISSION)
