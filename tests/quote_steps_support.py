"""A quote service composed with the real feature steps on the publication fixture (#306 D2b-2).

The quote service's tables live beside the staff tables in the fixture's database: the SQLite file
(012 and 014 loaded here) or the disposable PostgreSQL 17 database, migrated to head, reached as
sqag_runtime. The provider is a fake that counts calls; the generator is the fixture's fake unless
a case runs the real one. Design files, artifacts and quote details are plain fakes for the
dependencies slice E supplies; service sends are reserved in the real spend ledger (018). All data
is synthetic.
"""
from __future__ import annotations

import base64
import contextlib
import copy
import hashlib
import io
import json
import os
import sqlite3
import subprocess
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

from tests.publication_storage_support import PublicationStorageCases, existing, s
from tests.test_staff_paths_unchanged import SYNTHETIC_PROVIDER_KEY, synthetic_ai_draft
from webapp import quote_service as qs
from webapp import quote_steps
from webapp.api_catalogue import CATALOGUE
from webapp.quote_service_spend import ServiceEvents, ServiceSpendLedger
from webapp.quote_context import QuoteContext

ROOT = Path(__file__).resolve().parents[1]
SERVICE_TABLES = tuple(ROOT / "migrations" / name for name in (
    "012_quote_api_admission.sql", "014_quote_service.sql", "016_quote_api_private_uploads.sql",
    "017_quote_api_staged_results.sql", "018_quote_api_service_custody.sql",
))
DETAIL_KEYS = ("client", "project", "company", "quote_text", "signature", "quote_date", "project_number")
START = 1_800_000_000
SERVICE_SUBJECT = "service:" + "F" * 21 + "A"
DESIGN = base64.b64decode(existing.synthetic_image("PNG").split(",", 1)[1])
SERVICE_XLSX = b"PK-synthetic-service-workbook"
SERVICE_PDF = b"%PDF-1.4\n% Synthetic service PDF\n%%EOF\n"


def publication_fixture(database_url):
    class Publication(PublicationStorageCases, unittest.TestCase):
        pass

    fixture = Publication("reopen")
    fixture.database_url = database_url
    return fixture


class StandInAuthority:
    """Captures the fixture workspace's pricing reference and profile; the fence always admits."""

    def __init__(self, pricing_reference_id, profile_id):
        self.pricing_reference_id, self.profile_id, self.tax = pricing_reference_id, profile_id, "0.09"

    def fence(self, connection, context, operation):
        return None

    def capture(self, connection, context):
        return qs.CapturedAuthority(self.pricing_reference_id, self.profile_id, self.tax, context.authority_revision)

    def charge(self, connection, context, operation, *, check_only=False):
        # No quotas in this composition fixture; the quota cases run on the real registry.
        return None


class StandInJobs:
    """Admits every job, service or staff, with no registry: this composition fixture has no
    registry rows. The worker authority fence and job events run on the real registry in
    test_quote_service and test_quote_upload_storage. Service sends still go through the real
    spend ledger."""

    def __init__(self, dialect):
        self.dialect = dialect
        self.spend = ServiceSpendLedger(dialect=dialect, events=ServiceEvents(dialect=dialect))

    def released(self, connection, job):
        record = qs._Store(self.dialect).request(connection, job.workspace_id, job.request_id)
        if record is not None and record.auth_mode == "service":
            self.spend.quarantine(connection, record=record, job_id=job.job_id, binding=None)

    def bind(self, connection, context, operation, job_id, now):
        return None

    def check(self, connection, record, job_id, *, lock):
        return qs.JobVerdict(None, False)

    def claimed(self, connection, record, job_id, binding):
        return None

    def refused(self, connection, record, job_id, binding):
        return None

    def ended(self, connection, job, state, error_code):
        return None


class Designs:
    def __init__(self):
        self.files, self.reads = {}, 0

    def add(self, content):
        digest = hashlib.sha256(content).hexdigest()
        self.files[digest] = content
        pdf = content.startswith(b"%PDF-")
        return {"name": "render-1.pdf" if pdf else "render-1.png",
                "media_type": "application/pdf" if pdf else "image/png", "bytes": len(content), "sha256": digest}

    def read(self, workspace_id, request_id, sha256):
        self.reads += 1
        return self.files.get(sha256)


class Artifacts:
    def __init__(self):
        self.files = {}

    def put(self, request, kind, content, sha256):
        self.files[(request.request_id, kind)] = (content, sha256)


class World:
    """One composed service on the fixture; `steps`, `runner`, `service` and the fakes are public."""

    def __init__(self, fixture, connections, dialect, provider):
        self.fixture, self.connections, self.dialect, self.provider = fixture, connections, dialect, provider
        self.now, self.ids, self.keys = START, 0, 0
        self.id_lock = threading.Lock()
        payload = fixture.payload
        self.authority = StandInAuthority(payload["pricing_reference_id"], payload["profile_id"])
        self.details = {key: copy.deepcopy(payload[key]) for key in DETAIL_KEYS}
        self.designs, self.artifacts = Designs(), Artifacts()
        self.briefs, self.renders = [], 0
        self.cores = quote_steps.FeatureCores.from_server(s)
        self.steps = quote_steps.FeatureSteps(
            cores=self.cores, designs=self.designs, artifacts=self.artifacts,
            session_view=lambda request: fixture.auth, quote_details=lambda request: copy.deepcopy(self.details))
        authority = qs.AuthorityByMode(service=self.authority, staff=self.authority)
        self.jobs = StandInJobs(dialect)
        self.service = qs.QuoteService(connections=connections, dialect=dialect, authority=authority,
                                       clock=lambda: self.now, new_id=self.new_id, jobs=self.jobs,
                                       price_lists=qs.StoredPriceLists(dialect=dialect))
        # The stand-in also fences staff jobs: the composed service has no staff fence (#306 E5).
        self.runner = qs.QuoteJobRunner(connections=connections, dialect=dialect, steps=self.steps,
                                        clock=lambda: self.now, jobs=self.jobs, staff_fence=self.jobs)
        self.workspace_id = fixture.storage.workspace_id

    def new_id(self, prefix):
        with self.id_lock:
            self.ids += 1
            return f"{prefix}{self.ids:06d}"

    def key(self):
        self.keys += 1
        return f"key-{self.keys}"

    def staff(self):
        return QuoteContext("staff", "staff:synthetic", self.workspace_id, self.workspace_id, "staff:synthetic",
                            "r1", CATALOGUE.names(), "staff_internal", "r1", (("role", "admin"),), "test-reference")

    def straight(self):
        return QuoteContext("service", SERVICE_SUBJECT, "tenant.synthetic", self.workspace_id, "caller.straight",
                            "r1", CATALOGUE.names(), "CustomerEstimateView", "r1", (("registry_revision", "r1"),),
                            "test-reference", "straight_through")

    def create(self, context=None, design=DESIGN, notes=None):
        inputs = {"designs": [self.designs.add(design)]}
        owner = context or self.staff()
        if owner.auth_mode == "service":
            # This fixture still exercises the installed effect-free 014 feature composition.
            return self.service._create_with_stored_inputs(owner, self.key(), inputs, notes, None)
        return self.service.create(owner, idempotency_key=self.key(), inputs=inputs, notes=notes)

    def request(self, request_id):
        with self.connections() as connection:
            return qs._Store(self.dialect).request(connection, self.workspace_id, request_id)

    def job(self, job_id):
        with self.connections() as connection:
            return qs._Store(self.dialect).job(connection, self.workspace_id, job_id)

    def attempts(self, request_id):
        """(ordinal, state, outcome) of every spend attempt the request's jobs reserved."""
        with self.connections() as connection:
            rows = connection.execute(self.dialect.sql(
                "select ordinal, state, outcome from public.sqag_quote_api_spend_attempts where request_id=? "
                "order by job_id, ordinal"), (request_id,)).fetchall()
        return [tuple(qs._row(row, ("ordinal", "state", "outcome")).values()) for row in rows]

    def price(self, request_id):
        record = self.request(request_id)
        return self.service.price(self.staff(), idempotency_key=self.key(), quote_request_id=request_id,
                                  basis_revision=record.basis_revision, confirmed_basis_revision=record.basis_revision)

    def export(self, request_id, formats=("xlsx",)):
        record = self.request(request_id)
        return self.service.export(self.staff(), request_id, idempotency_key=self.key(),
                                   basis_revision=record.basis_revision,
                                   confirmed_basis_revision=record.basis_revision, formats=list(formats))

    def staff_rows(self):
        """Staff quote sessions, publication versions and generation runs: a service step adds none."""
        with self.fixture.reopen().connection() as connection:
            return tuple(connection.execute(f"select count(*) as n from {table}").fetchone()["n"] for table in
                         ("sqag_quote_sessions", "sqag_quote_publication_versions", "sqag_generation_runs"))

    def share_profile_with_workspace(self):
        # The service can read the captured shared profile without using a staff account.
        with self.connections() as connection:
            where = " where workspace_id=? and profile_id=?"
            keys = (self.workspace_id, self.authority.profile_id)
            row = connection.execute(self.dialect.sql("select payload_json from public.sqag_profiles" + where),
                                     keys).fetchone()
            profile = json.loads(row["payload_json"])
            profile["_access"]["visibility"] = "shared"
            connection.execute(self.dialect.sql("update public.sqag_profiles set payload_json=?" + where),
                               (json.dumps(profile), *keys))


@contextlib.contextmanager
def composed_world(database_url=None, admin=None):
    """The publication fixture with the service composed on it. `admin`: a PostgreSQL admin opener."""
    fixture = publication_fixture(database_url)
    with fixture.case("memory"), contextlib.ExitStack() as stack:
        if database_url is None:
            path = fixture.root / "db.sqlite3"
            with contextlib.closing(sqlite3.connect(path)) as connection:
                for source in SERVICE_TABLES:
                    connection.executescript(source.read_text(encoding="utf-8"))
                connection.commit()
            connections, dialect = sqlite_transactions(path, stack), qs.SQLiteDialect()
        else:
            connections, dialect = postgres_transactions(database_url, stack), qs.PostgresDialect()
        stack.enter_context(mock.patch.dict(os.environ, {s.OPENROUTER_API_KEY_ENV_NAME: SYNTHETIC_PROVIDER_KEY}))
        provider = stack.enter_context(mock.patch.object(
            s, "request_openai_quote_basis", side_effect=lambda *a, **k: synthetic_ai_draft()))
        world = World(fixture, connections, dialect, provider)
        statement = "insert into public.sqag_quote_workspaces (workspace_id, state, sandbox, updated_at) values (?,?,?,?)"
        params = (world.workspace_id, "active", 1, 0)
        if admin is None:
            with connections() as connection:
                connection.execute(dialect.sql(statement), params)
        else:
            try:
                with admin() as connection:
                    connection.execute(statement.replace("?", "%s"), params)
            except unittest.SkipTest as error:  # a skip here would hide every PostgreSQL case
                raise AssertionError(f"the PostgreSQL admin connection was not available: {error}") from error
        original = fixture.generator.side_effect

        def generator(command, **kwargs):
            output = Path(command[command.index("--out") + 1])
            world.briefs.append(json.loads(Path(command[command.index("--brief") + 1]).read_text(encoding="utf-8")))
            if output.name.startswith("svc-"):
                world.renders += 1
                fixture.outputs[output.name] = (SERVICE_XLSX, SERVICE_PDF if "--pdf-mode" in command else None)
            return original(command, **kwargs)
        fixture.generator.side_effect = generator
        yield world


def synthetic_pdf(pages):
    """A render PDF of blank pages; past MAX_RENDERED_PDF_PAGES the draft batches its pages."""
    import pypdfium2 as pdfium
    stream = io.BytesIO()
    document = pdfium.PdfDocument.new()
    try:
        for _ in range(pages):
            document.new_page(72, 72).close()
        document.save(stream)
    finally:
        document.close()
    return stream.getvalue()


REAL_ANALYSIS = s.request_openai_quote_basis  # the real analysis call, captured before any test patches it


class ProviderOpener:
    """The HTTPS opener under the real gateway and transport: the one fake on the paid call's path.

    `reply` is called with the request and returns a response or raises what the network would.
    Each send records how many database connections the draft step's RequestWork held at that moment,
    read from the send's context: batch sends run in pool threads, where it is not `current()`.
    """

    def __init__(self, reply):
        self.reply, self.sends, self.open_at_send = reply, 0, []
        self._lock = threading.Lock()

    def open(self, request, timeout=None):
        work = s.REQUEST_WORK_CONTEXT.get()
        with self._lock:
            self.sends += 1
            self.open_at_send.append(None if work is None else work.open_connections)
        return self.reply(request)


@contextlib.contextmanager
def real_provider_path(world, reply):
    """Run the draft's real analysis: request_openai_quote_basis, gateway_request, AiGateway and
    BoundedHttpsTransport, with only the HTTPS opener replaced. Yields the opener."""
    from webapp.ai_gateway import BoundedHttpsTransport
    fake = ProviderOpener(reply)

    def initialize(subject, *, opener=None):
        subject._opener = fake
    with mock.patch.object(BoundedHttpsTransport, "__init__", initialize):
        previous = world.provider.side_effect
        world.provider.side_effect = REAL_ANALYSIS
        try:
            yield fake
        finally:
            world.provider.side_effect = previous


def postgres_admin_opener(url):
    """An admin opener for `composed_world` on an admin URL resolved before the world opens.

    The publication fixture clears the environment, so an opener that reads the test database
    settings when called (the runtime case's `_admin_connection`) would skip the case instead."""
    def connect():
        import psycopg
        from psycopg.rows import dict_row
        return psycopg.connect(url, row_factory=dict_row, options="-c search_path=public,pg_catalog", autocommit=True)
    return connect


def real_generator(command, **kwargs):
    """scripts/generate_quote.py run in this process, as the deploy image runs it."""
    from scripts import generate_quote
    captured = io.StringIO()
    with mock.patch.object(sys, "argv", ["generate_quote.py", *command[2:]]), mock.patch("sys.stdout", captured):
        code = generate_quote.main()
    return subprocess.CompletedProcess(command, code, stdout=captured.getvalue(), stderr="")


def sqlite_transactions(path, stack):
    local, opened, lock = threading.local(), [], threading.Lock()
    stack.callback(lambda: [connection.close() for connection in opened])

    @contextlib.contextmanager
    def transaction():
        connection = getattr(local, "connection", None)
        if connection is None:
            connection = sqlite3.connect(path, timeout=10, check_same_thread=False, isolation_level=None)
            connection.row_factory = sqlite3.Row
            connection.execute("pragma foreign_keys=on")
            local.connection = connection
            with lock:
                opened.append(connection)
        connection.execute("begin immediate")
        try:
            yield connection
            connection.execute("commit")
        except BaseException:
            connection.execute("rollback")
            raise
    return transaction


def postgres_transactions(database_url, stack):
    import psycopg
    from psycopg.rows import dict_row

    local, opened, lock = threading.local(), [], threading.Lock()
    stack.callback(lambda: [connection.close() for connection in opened])

    @contextlib.contextmanager
    def transaction():
        connection = getattr(local, "connection", None)
        if connection is None:
            connection = s.PostgresConnectionAdapter(psycopg.connect(database_url, row_factory=dict_row))
            local.connection = connection
            with lock:
                opened.append(connection)
        try:
            yield connection
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
    return transaction
