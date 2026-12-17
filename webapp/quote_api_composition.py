"""The Quotation API's composition root: one assembly per process, built at startup (#306 E5-S3).

`server.main()` builds `QuoteApiAssembly` only when SQAG_QUOTE_API_SERVICE_ENABLED is exactly `true`
and the startup readiness check passed, and before the port opens; with the switch off nothing here
is imported. The assembly joins the quote service's owners to the app's own feature code, PostgreSQL
(session role sqag_runtime) and object storage, and owns the one runner thread. The HTTP server
starts that thread once its port is bound and stops it when it closes.

No staff authority and no staff fence are composed, so the service admits no staff caller and the
runner refuses staff jobs at claim (controller decision C2). The exact-version upload and result
cleanups are not composed either: they need the sqag_maintenance role, which the web process must
not hold, an operator's target and a hold decision. Nothing runs them yet.
"""
from __future__ import annotations

from contextlib import contextmanager, suppress
from dataclasses import dataclass
import hashlib
import sys
import threading
import time
from typing import Any, Callable

from webapp.quote_api_auth import QuoteApiAdmission
from webapp.quote_api_details import ServiceQuoteDetails
from webapp.quote_api_registry import PostgresCredentialRegistry
from webapp.quote_results import PrivateResults
from webapp.quote_service import (
    DEFAULT_MAX_RUNNING, LEASE_SECONDS, AuthorityByMode, PostgresDialect, QuoteJobRunner, QuoteService,
    RegistryAuthority, ServiceError, ServiceJobAuthority, StoredPriceLists,
)
from webapp.quote_service_spend import ServiceEvents, ServiceSpendLedger
from webapp.quote_steps import FeatureCores, FeatureSteps, StepFailed
from webapp.quote_uploads import PrivateUploads

MAX_RUNNING_ENV_NAME = "SQAG_QUOTE_API_MAX_RUNNING_JOBS"
MAX_RUNNING_LIMIT = 8
IDLE_SECONDS = 5
SWEEP_SECONDS = 300
MAX_BACKOFF_SECONDS = 60


class ConfigurationInvalid(RuntimeError):
    """A Quotation API setting the process cannot start with."""


def storage_backend_id(server) -> str:
    """Which storage the configured bucket is, as stored with every upload and result."""
    place = "\n".join(server.read_dotenv_value(name) for name in (
        server.OBJECT_STORAGE_ENDPOINT_URL_ENV_NAME, server.OBJECT_STORAGE_BUCKET_ENV_NAME))
    return "s3-" + hashlib.sha256(place.encode("utf-8")).hexdigest()[:32]


@dataclass(frozen=True)
class QuoteApiStores:
    """Where the composed service keeps its records and files.

    connections: a context manager per transaction, committed on success and rolled back on an error.
    backend_id: stored with every upload and result, so a later process on other storage never reads
    them as its own."""

    connections: Callable[[], Any]
    dialect: Any
    registry: Callable[[ServiceEvents], Any]
    backend: Any
    backend_id: str

    @classmethod
    def from_server(cls, server) -> "QuoteApiStores":
        url = server.configured_database_url()

        @contextmanager
        def connections():
            with server.postgres_storage_connection(
                    url, expected_role=server.SQAG_RUNTIME_DATABASE_ROLE) as connection:
                try:
                    yield connection
                    connection.commit()
                except BaseException:
                    connection.rollback()
                    raise

        return cls(
            connections=connections, dialect=PostgresDialect(),
            registry=lambda events: PostgresCredentialRegistry(connection_factory=connections, audit_sink=events),
            backend=server.configured_object_storage_backend(private_reads=True, private_writes=True),
            backend_id=storage_backend_id(server))


class _PrivateFilesOnly:
    """The design reader, artifact store and staff session of a service whose files are all private.

    A service request reads and writes its files through PrivateUploads and PrivateResults, so each of
    these refuses instead of reaching any other store or identity."""

    def read(self, workspace_id, request_id, sha256):
        return None  # DESIGN_REQUIRED

    def put(self, request, kind, content, sha256):
        raise StepFailed("the composed service keeps results in private storage only")

    def session(self, request):
        raise StepFailed("the composed service has no staff session")


def _never_raising(report: Callable[[str, Exception], None]) -> Callable[[str, Exception], None]:
    """report, with one plain line on stderr when it fails itself: losing a log entry must neither end
    the runner thread nor leave a job unsettled."""
    def tell(doing, error):
        try:
            report(doing, error)
        except Exception:
            with suppress(Exception):
                sys.stderr.write("The Quotation API runner could not log an error "
                                 f"({type(error).__name__} during {doing}).\n")
    return tell


class RunnerLoop:
    """One daemon thread that runs queued jobs one at a time and expires requests past their deadline.

    An error run_once or expire raises is reported, then the thread waits (longer after each error in a
    row) and carries on: a database outage never ends it. A step that fails inside a job is not raised
    here: the runner reports it and makes that job wait before its next try. close() lets the job in hand finish, up to the job
    lease, because stopping inside a paid call would lose its answer; a job cut short by the process
    ending is recovered by its lease."""

    def __init__(self, *, run_once: Callable[[], bool], expire: Callable[[], Any],
                 report: Callable[[str, Exception], None], clock: Callable[[], float] = time.monotonic,
                 idle_seconds: float = IDLE_SECONDS, sweep_seconds: float = SWEEP_SECONDS,
                 max_backoff_seconds: float = MAX_BACKOFF_SECONDS, stop_seconds: float = LEASE_SECONDS,
                 stop: threading.Event | None = None):
        self._run_once, self._expire, self._report = run_once, expire, _never_raising(report)
        self._clock = clock
        self._idle, self._sweep, self._max_backoff = idle_seconds, sweep_seconds, max_backoff_seconds
        self._stop_seconds = stop_seconds
        self._stop = stop if stop is not None else threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self._thread is not None:
            raise RuntimeError("The runner loop starts once")
        self._thread = threading.Thread(target=self._run, name="quote-api-runner", daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(self._stop_seconds)

    def _run(self) -> None:
        next_sweep, errors = self._clock(), 0
        while not self._stop.is_set():
            doing = "sweep" if self._clock() >= next_sweep else "run"
            try:
                if doing == "sweep":
                    # Set first, so a sweep that keeps failing never holds back the jobs.
                    next_sweep = self._clock() + self._sweep
                    self._expire()
                    doing = "run"
                    if self._stop.is_set():
                        return
                worked = self._run_once()
            except Exception as exc:
                errors += 1
                self._report(doing, exc)
                self._stop.wait(min(self._max_backoff, self._idle * 2 ** min(errors - 1, 16)))
            else:
                errors = 0
                if not worked:
                    self._stop.wait(self._idle)


def configured_max_running(server) -> int:
    """How many jobs may run at once across every process sharing the database. Each process runs one."""
    raw = server.read_dotenv_value(MAX_RUNNING_ENV_NAME).strip()
    if not raw:
        return DEFAULT_MAX_RUNNING
    if not (raw.isascii() and raw.isdecimal() and 1 <= int(raw) <= MAX_RUNNING_LIMIT):
        raise ConfigurationInvalid(f"{MAX_RUNNING_ENV_NAME} must be 1 to {MAX_RUNNING_LIMIT}")
    return int(raw)


class QuoteApiAssembly:
    """The composed Quotation API of one process: admission, the quote service and its runner."""

    def __init__(self, *, admission: QuoteApiAdmission, service: QuoteService, runner: QuoteJobRunner,
                 loop: RunnerLoop):
        self.admission, self.service, self.runner = admission, service, runner
        self._loop = loop

    @classmethod
    def from_server(cls, server, *, stores: QuoteApiStores | None = None, clock: Callable[[], float] = time.time,
                    loop_options: dict[str, Any] | None = None) -> "QuoteApiAssembly":
        """Compose over `server` (webapp/server.py). Raises when a part is not ready; starts nothing."""
        stores = stores if stores is not None else QuoteApiStores.from_server(server)
        shared = {"connections": stores.connections, "dialect": stores.dialect}
        events = ServiceEvents(dialect=stores.dialect, clock=clock)
        registry = stores.registry(events)
        authority = AuthorityByMode(service=RegistryAuthority(registry=registry, dialect=stores.dialect))
        jobs = ServiceJobAuthority(**shared, registry=registry, events=events,
                                   spend=ServiceSpendLedger(dialect=stores.dialect, events=events))
        files = {"backend": stores.backend, "backend_id": stores.backend_id, "clock": clock}
        owners = {"uploads": PrivateUploads(**shared, **files), "results": PrivateResults(**shared, **files),
                  "jobs": jobs, "clock": clock}
        service = QuoteService(**shared, **owners, authority=authority,
                               price_lists=StoredPriceLists(dialect=stores.dialect))
        private = _PrivateFilesOnly()
        steps = FeatureSteps(cores=FeatureCores.from_server(server), designs=private, artifacts=private,
                             session_view=private.session, quote_details=ServiceQuoteDetails.from_server(server))

        def report(doing, exc):
            server.write_local_log("quote_api_runner_error", server.unexpected_error_log_details(
                server.new_error_reference(), exc, doing=doing,
                code=exc.code if isinstance(exc, ServiceError) else ""))

        runner = QuoteJobRunner(**shared, **owners, steps=steps, max_running=configured_max_running(server),
                                on_error=_never_raising(report))
        loop = RunnerLoop(run_once=runner.run_once, expire=service.expire_due, report=report,
                          **(loop_options or {}))
        return cls(admission=QuoteApiAdmission(registry=registry), service=service, runner=runner, loop=loop)

    @property
    def running(self) -> bool:
        return self._loop.running

    def start(self) -> None:
        self._loop.start()

    def close(self) -> None:
        self._loop.close()
