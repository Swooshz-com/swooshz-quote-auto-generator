"""Closure matrix for private input custody, on SQLite and disposable PostgreSQL 17."""
import base64
from contextlib import closing, contextmanager, nullcontext
from dataclasses import replace
import io
import json
import sqlite3
import threading
from types import SimpleNamespace
import unittest
from unittest import mock
from urllib.parse import unquote, urlsplit

from botocore.awsrequest import AWSResponse
from botocore.exceptions import ReadTimeoutError
from urllib3.response import HTTPResponse

from tests import quote_steps_support as support, test_quote_service as fixture
from tests.quote_api_route_support import RouteCalls
from tests.test_model_intake import booth_glb_document, full_package, glb, package, png
from tests.test_pdf_reference_limits import more_request_time, padded_pdf
from tests.test_s3_client_retry_config import isolated_aws_environment, server_backend, synthetic_env
from webapp import postgres_migrations as migrations, quote_api_readiness, quote_service as qs, server
from webapp.object_storage import S3CompatibleObjectStorageBackend
from webapp.quote_steps import FeatureCores, FeatureSteps
from webapp.quote_uploads import PrivateUploadCleanup, PrivateUploads, STAGING_SECONDS, UploadEnvelope


def wire(data):
    return base64.b64encode(data).decode("ascii")


def create_body(renders=None, model=None, **fields):
    if renders is None:
        renders = [("front.png", "image/png", png())]
    body = dict(fields)
    if renders:
        body["design_files"] = [{"name": name, "data_url": f"data:{media};base64,{wire(content)}"}
                                for name, media, content in renders]
    if model is not None:
        name, media, content = model
        body["design_model"] = {"name": name, "media_type": media, "data_base64": wire(content)}
    return json.dumps(body).encode()


class MissingObject(Exception):
    response = {"Error": {"Code": "NoSuchKey"}, "ResponseMetadata": {"HTTPStatusCode": 404}}


class UnavailableNamespace(Exception):
    response = {"Error": {"Code": "NoSuchBucket"}, "ResponseMetadata": {"HTTPStatusCode": 404}}


class RecordingBody(io.BytesIO):
    def __init__(self, data, reads):
        super().__init__(data)
        self.reads = reads

    def read(self, size=-1):
        self.reads.append(size)
        return super().read(size)


class RecordingProvider:
    """Synthetic S3 only. The real object adapter makes and verifies every request."""

    def __init__(self, assert_no_tx):
        self.assert_no_tx = assert_no_tx
        self.objects = {}
        self.calls, self.read_sizes, self.streams = [], [], []
        self.hooks = {}

    def event(self, operation, key):
        self.assert_no_tx()
        self.calls.append((operation, key))
        if operation in self.hooks:
            self.hooks[operation](key)

    def put_object(self, *, Bucket, Key, Body, Metadata, ContentType, IfNoneMatch):
        self.event("PUT", Key)
        if IfNoneMatch != "*" or Key in self.objects:
            raise ValueError("Immutable object already exists")
        self.objects[Key] = (Body, {"Metadata": Metadata, "ContentType": ContentType, "ContentLength": len(Body)})

    def _object(self, key):
        if key not in self.objects:
            raise MissingObject()
        return self.objects[key]

    def get_object(self, *, Bucket, Key):
        self.event("GET", Key)
        content, headers = self._object(Key)
        stream = RecordingBody(content, self.read_sizes)
        self.streams.append(stream)
        return {**headers, "Body": stream}

    def head_object(self, *, Bucket, Key):
        self.event("HEAD", Key)
        return self._object(Key)[1]

    def delete_object(self, *, Bucket, Key):
        self.event("DELETE", Key)
        self.objects.pop(Key, None)


class UploadCases:
    new_id = fixture.ServiceCases.new_id
    ctx = fixture.ServiceCases.ctx
    ctx_for = fixture.ServiceCases.ctx_for
    fill = fixture.ServiceCases.fill
    reset_quotas = fixture.ServiceCases.reset_quotas
    set_workspace = fixture.ServiceCases.set_workspace
    admin_sql = fixture.ServiceCases.admin_sql
    request = fixture.ServiceCases.request
    job = fixture.ServiceCases.job

    def build(self):
        if self.dialect.__class__ is qs.SQLiteDialect:
            with closing(sqlite3.connect(self.path)) as connection:
                connection.executescript((fixture.ROOT / "migrations/016_quote_api_private_uploads.sql")
                                         .read_text(encoding="utf-8"))
        self.now, self.ids = fixture.START, 0
        self.scope = threading.local()
        self.provider = RecordingProvider(lambda: self.assertFalse(getattr(self.scope, "inside", False)))
        self.backend = S3CompatibleObjectStorageBackend(
            bucket="synthetic-uploads", client=self.provider, private_get_object=self.provider.get_object,
        )
        self.authority = qs.RegistryAuthority(registry=self.registry, dialect=self.dialect)
        self.jobs = qs.ServiceJobAuthority(connections=self.transaction, registry=self.registry,
                                           dialect=self.dialect, events=self.events)
        self.provider_calls, self.step_payloads = [], []

        def analysis(payload, _session, *, before_analysis, raise_provider_unavailable, for_api_quote):
            # One provider send through the job's bound spend operation, as the real gateway makes it.
            self.step_payloads.append(payload)
            before_analysis()
            spend = server.QUOTE_SPEND_CONTEXT.get()
            ordinal = spend.reserve(operation="draft", model="synthetic/draft-model")
            self.provider_calls.append(len(self.spend_marks))
            spend.settle(ordinal, 0, outcome="answered", usage=None)
            return SimpleNamespace(refusal=None, result={"status": "drafted"})

        self.steps = FeatureSteps(cores=replace(FeatureCores.from_server(server), draft=analysis),
                                  designs=support.Designs(), artifacts=support.Artifacts(),
                                  session_view=lambda record: {}, quote_details=lambda record: {})
        self.reopen()

    @property
    def spend_marks(self):
        """The request id of every reserved send, in reservation order (the spend ledger's rows)."""
        with self.transaction() as connection:
            rows = connection.execute(self.dialect.sql(
                "select request_id from public.sqag_quote_api_spend_attempts order by reserved_at, request_id, "
                "ordinal")).fetchall()
        return [qs._row(row, ("request_id",))["request_id"] for row in rows]

    @contextmanager
    def tracked(self, factory):
        self.assertFalse(getattr(self.scope, "inside", False))
        self.scope.inside = True
        try:
            with factory() as connection:
                yield connection
        finally:
            self.scope.inside = False

    def runtime(self):
        return self.tracked(self.transaction)

    def maintenance(self):
        return self.tracked(self.maintenance_transaction)

    def reopen(self, *, service_connections=None, backend_id="synthetic-storage-v1"):
        config = {"connections": self.runtime, "dialect": self.dialect, "clock": lambda: self.now}
        storage = {"backend": self.backend, "backend_id": backend_id}
        self.uploads = PrivateUploads(**config, **storage)
        self.cleanup = PrivateUploadCleanup(**{**config, "connections": self.maintenance}, **storage)
        self.service = qs.QuoteService(**{**config, "connections": service_connections or self.runtime},
                                       authority=self.authority, new_id=self.new_id, uploads=self.uploads,
                                       jobs=self.jobs)
        self.runner = qs.QuoteJobRunner(**config, steps=self.steps, uploads=self.uploads, jobs=self.jobs)

    def create(self, raw=None, key="upload", owner="confirm"):
        return self.service.create_from_uploads(self.ctx(owner), idempotency_key=key,
                                                raw_body=create_body() if raw is None else raw)

    def assert_error(self, code, function, *args, **kwargs):
        with self.assertRaises(qs.ServiceError) as caught:
            function(*args, **kwargs)
        self.assertEqual(str(caught.exception), code)

    def stored_files(self):
        with self.admin() as connection:
            return connection.execute(
                "select f.workspace_id, f.attempt_id, f.slot, f.version_id, f.storage_key, f.write_state, "
                "a.attached_request_id, a.abandoned_at, a.lease_until from sqag_quote_upload_files f "
                "join sqag_quote_upload_attempts a on a.workspace_id=f.workspace_id and a.attempt_id=f.attempt_id "
                "order by a.staged_at, f.attempt_id, f.slot").fetchall()

    @staticmethod
    def target(row):
        return tuple(row[key] for key in ("workspace_id", "attempt_id", "version_id"))

    def counts(self):
        with self.admin() as connection:
            return tuple(connection.execute(f"select count(*) as n from {table}").fetchone()["n"] for table in
                         ("sqag_quote_requests", "sqag_quote_jobs", "sqag_quote_receipts"))

    def test_completion_isolation_and_exact_bytes_survive_reopen(self):
        renders = [("front.png", "image/png", png()), ("plans.pdf", "application/pdf", support.synthetic_pdf(2))]
        for number, model in enumerate((("design.zip", "application/zip", full_package()),
                                        ("design.glb", "model/gltf-binary", glb(booth_glb_document())))):
            with self.subTest(media=model[1]):
                accepted = self.create(create_body(renders, model), key=f"media-{number}")
                self.reopen()
                claim = self.runner.claim()
                record = self.request(accepted.request_id)
                original = list(self.provider.calls)
                for bad_record, bad_claim in (
                    (replace(record, workspace_id="ws_b"), claim),
                    (replace(record, owner_subject="service:foreign"), claim),
                    (replace(record, tenant_id="tenant.b"), claim),
                    (replace(record, caller_id="caller.foreign"), claim),
                    (replace(record, auth_mode="staff"), claim),
                    (replace(record, request_id="qr_foreign"), replace(claim, request_id="qr_foreign")),
                    (record, replace(claim, lease_token="0" * 32)),
                ):
                    self.assert_error("STATE_CONFLICT", self.uploads.load, bad_record, bad_claim)
                self.assertEqual(self.provider.calls, original)
                inputs = record.json("inputs_json")
                inputs["designs"].reverse()
                with self.admin() as connection:
                    connection.execute("update sqag_quote_requests set inputs_json=? where request_id=?",
                                       (json.dumps(inputs), record.request_id))
                self.assert_error("DESIGN_REQUIRED", self.uploads.load, self.request(record.request_id), claim)
                self.assertEqual(self.provider.calls, original)
                with self.admin() as connection:
                    connection.execute("update sqag_quote_requests set inputs_json=? where request_id=?",
                                       (record.inputs_json, record.request_id))
                metadata, content = self.uploads.load(record, claim)
                self.assertEqual(content, tuple(entry[2] for entry in [*renders, model]))
                self.assertEqual(self.provider.read_sizes[-3:], [entry.size_bytes + 1 for entry in metadata])
                self.assertTrue(all(stream.closed for stream in self.provider.streams))
                self.assertTrue(all(item.storage_key.endswith("-input.bin") for item in metadata))
                self.runner.run(claim)
                self.assertEqual(self.request(record.request_id).state, "awaiting_confirmation")
                self.assertEqual(self.provider_calls, list(range(1, number + 2)))
                self.assertIn("_design_evidence", self.step_payloads[-1])

    def test_invalid_inputs_are_refused_before_any_put_or_custody_row(self):
        unsafe_zip = package({"../escape.png": png()})
        cases = (
            (b'{"design_files":[{"name":"render.png","data_url":"https://example.test/render.png"}]}',
             "DESIGN_REQUIRED", {}),
            (b'{"design_files":[{"name":"render.png","data_url":"data:image/png;base64,@@@@"}]}',
             "DESIGN_REQUIRED", {}),
            (b'{"design_files":[],"notes":"a","notes":"b"}', "INVALID_REQUEST", {}),
            (create_body([("front.png", "image/jpeg", png())]), "DESIGN_REQUIRED", {}),
            (create_body([("cut.png", "image/png", png()[:40])]), "DESIGN_REQUIRED", {}),
            (create_body([("front.png", "image/png", png())] * 9), "DESIGN_REQUIRED", {}),
            (create_body([("plans.pdf", "application/pdf", b"%PDF-1.4\n%%EOF")]), "DESIGN_REQUIRED", {}),
            (create_body([("plans.pdf", "application/pdf", support.synthetic_pdf(49))] * 2), "DESIGN_REQUIRED", {}),
            (create_body(model=("design.zip", "application/zip", unsafe_zip)), "DESIGN_REQUIRED", {}),
            (create_body(model=("design.zip", "application/zip", glb(booth_glb_document()))), "DESIGN_REQUIRED", {}),
            (create_body(model=("model.fbx", "application/octet-stream", b"synthetic")), "INVALID_REQUEST", {}),
            (create_body(notes="\ud800"), "INVALID_REQUEST", {}),
            (create_body(), "INVALID_REQUEST", {"MAX_JOB_REQUEST_BYTES": 32}),
            (create_body(model=("design.glb", "model/gltf-binary", glb(booth_glb_document()))),
             "DESIGN_REQUIRED", {"MAX_DRAFT_SOURCE_BYTES": 1024}),
        )
        for index, (raw, code, overrides) in enumerate(cases):
            with self.subTest(case=index), more_request_time(), mock.patch.multiple(server, **overrides) if overrides else nullcontext():
                self.assert_error(code, self.create, raw=raw)
        self.assert_error("DESIGN_REQUIRED", self.create,
                          raw=create_body([("front.png", "image/png", png() + b"\0" * (12 * 1024 * 1024))]))
        self.assert_error("SCOPE_DENIED", self.create, owner="readonly")
        self.assert_error("DESIGN_REQUIRED", self.service.create, self.ctx("confirm"), idempotency_key="meta",
                          inputs=fixture.INPUTS)
        self.assertEqual(self.provider.calls, [])
        self.assertEqual(list(self.stored_files()), [])
        self.assertEqual(self.counts(), (0, 0, 0))

    def test_replay_never_touches_storage_and_retains_the_first_request_and_timers(self):
        first_upload = create_body(notes="Check the booth walls.", client_reference="demo-1")
        accepted = self.create(first_upload)
        self.now += 1
        original = list(self.provider.calls)
        self.reopen()
        replay = self.create(json.dumps(json.loads(first_upload), sort_keys=True, indent=1).encode())
        self.assertEqual(replace(replay, replayed=False), accepted)
        self.assertTrue(replay.replayed)
        self.assertEqual(self.provider.calls, original)
        self.assert_error("IDEMPOTENCY_CONFLICT", self.create,
                          raw=create_body(notes="Check the floor.", client_reference="demo-1"))
        record = self.request(accepted.request_id)
        self.assertEqual((record.created_at, record.uploads_expire_at, record.expires_at),
                         (fixture.START, fixture.START + qs.UPLOAD_SECONDS, fixture.START + qs.RESULT_SECONDS))
        self.now = fixture.START + qs.RECEIPT_SECONDS
        self.assert_error("RESULT_EXPIRED", self.create, raw=first_upload)
        self.assertEqual(self.counts(), (1, 1, 1))
        self.assertEqual(self.provider.calls, original)

    def test_a_replay_with_another_file_name_or_media_type_is_a_conflict(self):
        # PR 543 G2 L3: the receipt binds each file's name and media type as well as its bytes, for
        # renders and for the design model, so a used key never answers for a differently described file.
        render = ("front.png", "image/png", png())
        model = ("design.glb", "model/gltf-binary", glb(booth_glb_document()))
        accepted = self.create(create_body([render], model))
        calls = list(self.provider.calls)
        changed = {
            "render name": ([("side.png", *render[1:])], model),
            "render media type": ([(render[0], "image/webp", render[2])], model),
            "model name": ([render], ("booth.glb", *model[1:])),
            "model media type": ([render], (model[0], "application/zip", model[2])),
        }
        for name, (renders, design) in changed.items():
            with self.subTest(changed=name):
                self.assert_error("IDEMPOTENCY_CONFLICT", self.create, raw=create_body(renders, design))
                self.assertEqual((self.counts(), self.provider.calls), ((1, 1, 1), calls))
        # Control: the unchanged body still answers from its receipt.
        self.assertEqual(self.create(create_body([render], model)), replace(accepted, replayed=True))

    def test_s1_6_a_create_replay_answers_from_its_receipt_before_any_base64_decode(self):
        # PR 510 G2 L6: the receipt lookup digests the parsed envelope with each encoded file
        # replaced by the SHA-256 of its base64 text, so a replay decodes nothing.
        model = ("design.glb", "model/gltf-binary", glb(booth_glb_document()))
        first_upload = create_body(model=model, notes="Check the booth walls.")
        accepted = self.create(first_upload)
        changed_render = create_body([("front.png", "image/png", png(2, 2))], model=model,
                                     notes="Check the booth walls.")
        broken = json.loads(first_upload)
        broken["design_files"][0]["data_url"] = "data:image/png;base64,!!not-base64!!"
        decoded = mock.Mock(wraps=base64.b64decode)
        with mock.patch("base64.b64decode", decoded), \
                mock.patch.object(server, "validate_draft_media", side_effect=AssertionError("media decoded")):
            replay = self.create(json.dumps(json.loads(first_upload), indent=2).encode())
            self.assertEqual((replay.replayed, replay.request_id, replay.job_id),
                             (True, accepted.request_id, accepted.job_id))
            for name, raw in (("changed encoded file", changed_render),
                              ("invalid base64 under a used key", json.dumps(broken).encode())):
                with self.subTest(body=name):
                    self.assert_error("IDEMPOTENCY_CONFLICT", self.create, raw=raw)
        self.assertEqual(decoded.call_count, 0)
        self.assertEqual(self.counts(), (1, 1, 1))
        # A new key still decodes and validates every file before any reservation.
        self.assert_error("DESIGN_REQUIRED", self.create, raw=json.dumps(broken).encode(), key="fresh")
        self.assertEqual(self.counts(), (1, 1, 1))

    def test_create_replays_are_bounded_by_the_address_limit_and_accepted_creates_are_not(self):
        # PR 510 G2 L6, owner E5 Q3-A: through the real route, each replay and each reuse of a key with
        # another body counts against the address; an accepted create and a capped one do not.
        route, credential = RouteCalls(self, limit=3), fixture.CALLERS["confirm"][2]

        def create(key, raw=None):
            return route.call(credential, "create", lambda context: self.service.create_from_uploads(
                context, idempotency_key=key, raw_body=raw or create_body()))
        self.assertEqual([create("one"), create("two"), create("three"), create("four")],
                         ["ok", "ok", "QUOTA_EXCEEDED", "QUOTA_EXCEEDED"])
        self.assertEqual([create("one"), create("one", create_body(notes="Other.")), create("two")],
                         ["replayed", "IDEMPOTENCY_CONFLICT", "replayed"])
        with mock.patch.object(self.registry, "lookup", side_effect=AssertionError("key looked up")):
            self.assertEqual(create("one"), "admission 429")
        self.assertEqual(self.counts(), (2, 2, 2))

    def decodes(self):
        """Counts the create bodies whose files were decoded."""
        decode = mock.patch.object(UploadEnvelope, "decode", autospec=True, side_effect=UploadEnvelope.decode)
        self.addCleanup(decode.stop)
        return decode.start()

    def route_create(self, route, key):
        return route.call(fixture.CALLERS["confirm"][2], "create", lambda context: self.service.create_from_uploads(
            context, idempotency_key=key, raw_body=create_body()))

    def commit_fault(self, outcome):
        """Service connections that lose the create's commit: "rollback" (it never landed) or "lost_reply" (it did)."""
        transactions = 0

        @contextmanager
        def fault():
            nonlocal transactions
            transactions += 1
            # The service's third transaction commits the request, job and receipt (the
            # first looks up the receipt before any decode, the second reserves the upload).
            target = transactions == 3
            with self.runtime() as connection:
                yield connection
                if target and outcome == "rollback":
                    raise TimeoutError("synthetic commit failure")
            if target and outcome == "lost_reply":
                raise TimeoutError("synthetic acknowledgement loss")
        return fault

    def leave_stored_without_a_receipt(self, route, key):
        """A create whose files were stored and whose commit outcome is unknown: its lease stands."""
        self.reopen(service_connections=self.commit_fault("rollback"))
        self.assertEqual(self.route_create(route, key), "CAPACITY_UNAVAILABLE")
        self.reopen()

    def fill_a_cap_during_the_put(self, **used):
        """A tenant cap that fills while the files are being stored, after both early checks passed."""
        self.steady()
        self.provider.hooks["PUT"] = lambda _: self.fill(**used)

    def free_the_cap(self):
        self.provider.hooks.clear()
        self.reset_quotas()

    def test_repeats_of_a_create_without_a_receipt_stop_at_the_address_limit(self):
        # PR 666 G2 M1: each repeat decodes every file, then finds the first attempt's lease. No quota is
        # charged, so the first call and its repeats all stay counted.
        route, decoded = RouteCalls(self, limit=3), self.decodes()
        self.leave_stored_without_a_receipt(route, "raced")
        self.assertEqual([self.route_create(route, "raced") for _ in range(5)],
                         ["CAPACITY_UNAVAILABLE"] * 2 + ["admission 429"] * 3)
        self.assertEqual(decoded.call_count, 1 + 2)
        self.assertEqual(self.counts(), (0, 0, 0))

    def test_creates_capped_after_their_files_were_decoded_stop_at_the_address_limit(self):
        # PR 666 G2 L6: the cap was free at the check before the decode and filled during the decode or the
        # PUT. Such a create cost its decode, so it stays counted; one capped before any decode does not.
        daily = fixture.registry.ACCEPTED_REQUESTS_PER_UTC_DAY_PER_TENANT
        real_decode = UploadEnvelope.decode
        for stage, stored in (("decode", 0), ("put", 3)):
            with self.subTest(stage=stage):
                def decode(envelope):
                    if stage == "decode":
                        self.fill(daily=daily)
                    return real_decode(envelope)

                route, answers = RouteCalls(self, limit=3), []
                with mock.patch.object(UploadEnvelope, "decode", autospec=True, side_effect=decode) as decoded:
                    self.steady()
                    self.fill(daily=daily)
                    self.assertEqual([self.route_create(route, f"{stage}-early") for _ in range(4)],
                                     ["QUOTA_EXCEEDED"] * 4)
                    self.assertEqual((decoded.call_count, route.counted()), (0, 0))
                    for number in range(5):
                        self.free_the_cap()
                        if stage == "put":
                            self.fill_a_cap_during_the_put(daily=daily)
                        answers.append(self.route_create(route, f"{stage}-{number}"))
                    self.free_the_cap()
                self.assertEqual(answers, ["QUOTA_EXCEEDED"] * 3 + ["admission 429"] * 2)
                self.assertEqual((decoded.call_count, len(self.stored_files())), (3, stored))
                self.assertEqual(self.counts(), (0, 0, 0))

    def test_repeats_of_a_create_during_a_storage_outage_stop_at_the_address_limit(self):
        # PR 666 G2 M1: each try decodes every file and writes upload rows before the store fails.
        route, decoded = RouteCalls(self, limit=3), self.decodes()
        self.provider.hooks["PUT"] = mock.Mock(side_effect=TimeoutError("synthetic outage"))
        self.assertEqual([self.route_create(route, "outage") for _ in range(6)],
                         ["CAPACITY_UNAVAILABLE"] * 3 + ["admission 429"] * 3)
        self.assertEqual((decoded.call_count, len(self.stored_files())), (3, 3))

    def test_a_client_that_waits_before_each_retry_never_meets_the_address_limit(self):
        # A 503 asks for 60 seconds. Through the whole lease the retries are answered, another call from the
        # same address is served beside each, and the create is accepted as soon as the lease ends.
        route, clock = RouteCalls(self, limit=2), mock.Mock(return_value=5000.0)
        answers = []
        with mock.patch.object(server.time, "time", clock):
            self.leave_stored_without_a_receipt(route, "raced")
            for _ in range(STAGING_SECONDS // 60):
                clock.return_value += 60
                self.now += 60
                answers.append((self.route_create(route, "raced"), route.call(
                    fixture.CALLERS["readonly"][2], "poll", lambda context: self.service.poll(context, "qj_missing"))))
        self.assertEqual(answers, [("CAPACITY_UNAVAILABLE", "NOT_FOUND")] * (len(answers) - 1) + [("ok", "NOT_FOUND")])

    def test_one_create_costs_one_unit_of_each_create_quota(self):
        # PR 666 G2 L5: the two checks before the files are stored only look; the admission alone charges.
        def charged():
            with self.admin() as connection:
                row = connection.execute("select create_minute_count, create_day_count from sqag_quote_api_tenants "
                                         "where tenant_id='tenant.a'").fetchone()
            return row["create_minute_count"], row["create_day_count"]
        self.steady()
        self.create(key="one")
        self.assertEqual(charged(), (1, 1))
        self.assertTrue(self.create(key="one").replayed)
        self.create(key="two")
        self.assertEqual(charged(), (2, 2))

    def test_a_capped_tenant_is_refused_before_any_reservation_or_put(self):
        first = self.create(key="one")
        self.create(key="two")
        before = (list(self.provider.calls), list(self.stored_files()), self.counts())
        # Two active jobs: the cap. Nothing is decoded, since a capped call leaves the address's count.
        with mock.patch.object(UploadEnvelope, "decode", side_effect=AssertionError("a capped create was decoded")):
            self.assert_error("QUOTA_EXCEEDED", self.create, key="three")
        self.assertEqual(self.create(key="one"), replace(first, replayed=True))  # A replay is not charged.
        self.assertEqual((list(self.provider.calls), list(self.stored_files()), self.counts()), before)
        while self.runner.run_once():
            pass
        self.steady()
        self.fill(daily=fixture.registry.ACCEPTED_REQUESTS_PER_UTC_DAY_PER_TENANT)
        before = (list(self.provider.calls), list(self.stored_files()), self.counts())
        self.assert_error("QUOTA_EXCEEDED", self.create, key="four")
        self.assertEqual((list(self.provider.calls), list(self.stored_files()), self.counts()), before)

    def retry_after_a_late_refusal(self, key):
        """The refused create left one stored file; the same key and body go through at once, and only the
        refused attempt's file is free for the clean-up, with no wait for its lease."""
        self.assertEqual(self.counts(), (0, 0, 0))
        refused, = self.stored_files()
        self.assertEqual((refused["attached_request_id"], refused["write_state"]), (None, "written"))
        accepted = self.create(key=key)
        self.assertFalse(accepted.replayed)
        self.assertEqual(self.counts(), (1, 1, 1))
        kept, = (row for row in self.stored_files() if row["attached_request_id"] == accepted.request_id)
        self.assertEqual(self.cleanup.state(*self.target(refused)), "removable")
        self.assertEqual(self.cleanup.reconcile(*self.target(refused), undecided_is_clear=True), "reconciled")
        self.assertEqual(self.cleanup.reconcile(*self.target(kept), undecided_is_clear=True), "committed")
        self.assertEqual(list(self.provider.objects), [kept["storage_key"]])

    def test_a_day_cap_reached_during_the_upload_leaves_the_same_key_free_to_retry_at_once(self):
        # PR 666 G2 L4: the prechecks passed; the binding charge in the last transaction sees the cap.
        self.fill_a_cap_during_the_put(daily=fixture.registry.ACCEPTED_REQUESTS_PER_UTC_DAY_PER_TENANT)
        self.assert_error("QUOTA_EXCEEDED", self.create, key="raced")
        self.free_the_cap()
        self.retry_after_a_late_refusal("raced")

    def test_a_minute_cap_reached_during_the_upload_leaves_the_same_key_free_to_retry_at_once(self):
        self.fill_a_cap_during_the_put(creates=fixture.registry.CREATES_PER_MINUTE_PER_TENANT)
        self.assert_error("RATE_LIMITED", self.create, key="raced")
        self.free_the_cap()
        self.retry_after_a_late_refusal("raced")

    def test_a_workspace_closed_during_the_upload_leaves_the_same_key_free_to_retry_once_reopened(self):
        # PR 666 G2 L4: any late refusal frees the files and the key, not only a cap.
        self.provider.hooks["PUT"] = lambda _: self.set_workspace("suspended")
        self.assert_error("AUTH_REQUIRED", self.create, key="closed")
        self.provider.hooks.clear()
        self.set_workspace("active")
        self.retry_after_a_late_refusal("closed")

    def test_an_active_job_limit_reached_during_the_upload_leaves_the_same_key_free_once_a_slot_is(self):
        # PR 666 G2 L4: both active-job slots were free at the early checks and are taken by two other
        # creates while this one's files are being stored.
        def take_both_slots(_):
            self.provider.hooks.clear()
            for key in ("other-1", "other-2"):
                self.create(key=key)

        self.steady()
        self.provider.hooks["PUT"] = take_both_slots
        route, decoded, waits = RouteCalls(self, limit=3), self.decodes(), []

        def raced(context):
            try:
                return self.service.create_from_uploads(context, idempotency_key="raced", raw_body=create_body())
            except qs.ServiceError as error:
                waits.append(error.retry_after)
                raise

        self.assertEqual(route.call(fixture.CALLERS["confirm"][2], "create", raced), "QUOTA_EXCEEDED")
        self.assertEqual(waits, [60])
        self.assertEqual((decoded.call_count, self.counts()), (3, (2, 2, 2)))
        refused, = (row for row in self.stored_files() if row["attached_request_id"] is None)
        self.assertEqual(self.cleanup.state(*self.target(refused)), "removable")
        # Refused after its decode: counted. Refused again before any decode, both slots still taken: not.
        self.assertEqual(route.counted(), 1)
        self.assertEqual(self.route_create(route, "raced"), "QUOTA_EXCEEDED")
        self.assertEqual((decoded.call_count, route.counted()), (3, 1))
        self.assertTrue(self.runner.run_once())
        self.assertEqual([self.route_create(route, "raced") for _ in range(2)], ["ok", "replayed"])
        self.assertEqual(self.counts(), (3, 3, 3))

    def test_a_late_refusal_whose_files_cannot_be_freed_is_a_503_and_keeps_the_lease(self):
        self.fill_a_cap_during_the_put(daily=fixture.registry.ACCEPTED_REQUESTS_PER_UTC_DAY_PER_TENANT)
        with mock.patch.object(self.uploads, "_abandon", side_effect=TimeoutError("synthetic database loss")):
            self.assert_error("CAPACITY_UNAVAILABLE", self.create, key="raced")
        self.free_the_cap()
        self.assert_error("CAPACITY_UNAVAILABLE", self.create, key="raced")
        self.now += STAGING_SECONDS
        self.assertFalse(self.create(key="raced").replayed)

    def test_authority_is_revalidated_after_upload_and_before_publication(self):
        owner = self.ctx("confirm")

        def revoke(_):
            with self.admin() as connection:
                connection.execute("update sqag_quote_api_callers set state='revoked', revoked_at=? "
                                   "where tenant_id=? and caller_id=?", (self.now, owner.tenant_id, owner.caller_id))

        self.provider.hooks["PUT"] = revoke
        self.assert_error("AUTH_REQUIRED", self.service.create_from_uploads, owner, idempotency_key="revoked",
                          raw_body=create_body())
        self.assertEqual(self.counts(), (0, 0, 0))
        staged, = self.stored_files()
        self.assertIsNone(staged["attached_request_id"])
        self.assertEqual(staged["write_state"], "written")

    def test_expiry_at_analysis_boundary_refuses_after_successful_preflight(self):
        accepted = self.create()
        record = self.request(accepted.request_id)
        self.now = record.uploads_expire_at - 1
        draft = self.steps.draft_private

        def enter_analysis(request, contents, *, before_analysis, spend):
            def advance():
                self.now += 1
                before_analysis()
            return draft(request, contents, before_analysis=advance, spend=spend)

        with mock.patch.object(self.steps, "draft_private", side_effect=enter_analysis):
            self.runner.run_once()
        self.assertEqual(self.job(accepted.job_id).error_code, "RESULT_EXPIRED")
        self.assertEqual(self.spend_marks, [])
        self.assertEqual(self.provider_calls, [])

    def test_deadlines_crossing_manifest_selection_stop_each_new_storage_read(self):
        renders = [("front.png", "image/png", png()), ("side.png", "image/png", png())]
        for deadline in ("upload", "lease"):
            for reads_before_expiry in (0, 1):
                with self.subTest(deadline=deadline, reads_before_expiry=reads_before_expiry):
                    accepted = self.create(create_body(renders), key=f"pre-read-{deadline}-{reads_before_expiry}")
                    record = self.request(accepted.request_id)
                    if deadline == "upload":
                        self.now = record.uploads_expire_at - 1
                    claim = self.runner.claim()
                    boundary = (record.uploads_expire_at if deadline == "upload"
                                else self.job(accepted.job_id).lease_expires_at)
                    self.now = boundary - 1
                    seen = []
                    keys = [row["storage_key"] for row in self.stored_files()
                            if row["attached_request_id"] == accepted.request_id]
                    prior_analysis = len(self.provider_calls)
                    prior_spend = len(self.spend_marks)
                    selections = 0

                    @contextmanager
                    def advance_after_selection():
                        nonlocal selections
                        with self.runtime() as connection:
                            yield connection
                        selections += 1
                        # The first selection establishes the manifest. Each file then gets its own.
                        if selections == 2 + reads_before_expiry:
                            self.now = boundary

                    with (mock.patch.object(self.uploads._tx, "_connections", advance_after_selection),
                          mock.patch.dict(self.provider.hooks, GET=lambda key: seen.append((key, self.now)))):
                        self.runner.run(claim)
                    self.assertEqual(self.now, boundary)
                    self.assertEqual(len(self.provider_calls), prior_analysis)
                    self.assertEqual(len(self.spend_marks), prior_spend)
                    job = self.job(accepted.job_id)
                    self.assertIsNone(job.paid_step)
                    if deadline == "upload":
                        self.assertEqual((job.state, job.error_code), ("failed", "RESULT_EXPIRED"))
                    else:
                        self.assertEqual((job.state, job.error_code), ("running", None))
                        self.assertTrue(self.runner.run_once())
                        self.assertEqual(len(self.provider_calls), prior_analysis + 1)
                        self.assertEqual(self.job(accepted.job_id).state, "completed")
                    self.assertEqual(seen, [(key, boundary - 1) for key in keys[:reads_before_expiry]])

    def test_each_storage_read_can_start_just_before_upload_expiry(self):
        renders = [("front.png", "image/png", png()), ("side.png", "image/png", png())]
        accepted = self.create(create_body(renders))
        record = self.request(accepted.request_id)
        self.now = record.uploads_expire_at - 1
        seen = []
        self.provider.hooks["GET"] = lambda key: seen.append((key, self.now))
        keys = [row["storage_key"] for row in self.stored_files()]
        self.assertTrue(self.runner.run_once())
        self.assertEqual(seen, [(key, record.uploads_expire_at - 1) for key in keys])
        self.assertEqual(self.spend_marks, [record.request_id])
        self.assertEqual(self.provider_calls, [1])

    def test_configured_sdk_never_retries_deadline_bound_gets(self):
        renders = [("front.png", "image/png", png()), ("side.png", "image/png", png())]
        cases = [(deadline, position, 503) for deadline in ("upload", "lease", "current") for position in (0, 1)]
        cases.extend([("current", 0, 301), ("current", 0, 404), ("current", 1, None), ("current", None, 200)])
        errors = {301: "PermanentRedirect", 404: "NoSuchKey", 503: "ServiceUnavailable"}
        staging_backend = self.backend
        env = synthetic_env()
        with isolated_aws_environment():
            read_backend = server_backend(env, private_reads=True)
        bucket = env["SQAG_OBJECT_STORAGE_BUCKET"]

        for index, (deadline, position, status) in enumerate(cases):
            with self.subTest(deadline=deadline, position=position, status=status):
                self.backend = staging_backend
                self.reopen()
                accepted = self.create(create_body(renders), key=f"sdk-read-{index}")
                record = self.request(accepted.request_id)
                if deadline == "upload":
                    self.now = record.uploads_expire_at - 1
                claim = self.runner.claim()
                self.assertEqual(claim.job_id, accepted.job_id)
                boundary = (record.uploads_expire_at if deadline == "upload"
                            else self.job(accepted.job_id).lease_expires_at)
                self.now = boundary - 1
                keys = [row["storage_key"] for row in self.stored_files()
                        if row["attached_request_id"] == accepted.request_id]
                failing_key = keys[position] if position is not None else None
                sends = []

                def send(request):
                    self.provider.assert_no_tx()
                    prefix = f"/{bucket}/"
                    path = unquote(urlsplit(request.url).path)
                    self.assertEqual(request.method, "GET")
                    self.assertTrue(path.startswith(prefix))
                    key = path.removeprefix(prefix)
                    sends.append((key, self.now))
                    if key == failing_key and sum(sent_key == key for sent_key, _ in sends) == 1:
                        if status is None:
                            raise ReadTimeoutError(endpoint_url=request.url)
                        body = f"<Error><Code>{errors[status]}</Code></Error>".encode()
                        headers = {"content-length": str(len(body)), "x-amz-bucket-region": "us-east-2"}
                        if deadline != "current":
                            self.now = boundary
                        return AWSResponse(request.url, status, headers,
                                           HTTPResponse(body=io.BytesIO(body), preload_content=False))
                    body, metadata = self.provider.objects[key]
                    headers = {"content-type": metadata["ContentType"], "content-length": str(len(body)),
                               **{f"x-amz-meta-{name}": value for name, value in metadata["Metadata"].items()}}
                    return AWSResponse(request.url, 200, headers,
                                       HTTPResponse(body=io.BytesIO(body), preload_content=False))

                self.backend = read_backend
                self.reopen()
                prior_spend, prior_analysis = len(self.spend_marks), len(self.provider_calls)
                with (mock.patch("botocore.httpsession.URLLib3Session.send", side_effect=send),
                      mock.patch("botocore.endpoint.time.sleep") as backoff):
                    self.runner.run(claim)
                    rejected_sends = list(sends)
                    spend = len(self.spend_marks) - prior_spend
                    analyses = len(self.provider_calls) - prior_analysis
                    job = self.job(accepted.job_id)
                    if deadline == "lease":
                        self.assertTrue(self.runner.run_once())
                        self.assertEqual(self.job(accepted.job_id).state, "completed")
                        self.assertEqual(len(self.spend_marks), prior_spend + 1)
                        self.assertEqual(len(self.provider_calls), prior_analysis + 1)
                        self.assertEqual(sends[len(rejected_sends):], [(key, boundary) for key in keys])
                expected_keys = keys if position is None else keys[:position + 1]
                self.assertEqual(rejected_sends, [(key, boundary - 1) for key in expected_keys])
                backoff.assert_not_called()
                self.assertEqual((spend, analyses), (int(position is None), int(position is None)))
                self.assertIsNone(job.paid_step)
                if deadline == "upload":
                    expected = ("failed", "RESULT_EXPIRED")
                elif deadline == "lease":
                    expected = ("running", None)
                else:
                    expected = {200: ("completed", None), 404: ("failed", "DESIGN_REQUIRED")}.get(
                        status, ("failed", "CAPACITY_UNAVAILABLE"))
                self.assertEqual((job.state, job.error_code), expected)

    def test_deadlines_crossing_inside_the_final_manifest_read_stop_analysis(self):
        for deadline in ("upload", "lease"):
            with self.subTest(deadline=deadline):
                accepted = self.create(key=f"manifest-{deadline}")
                record = self.request(accepted.request_id)
                if deadline == "upload":
                    self.now = record.uploads_expire_at - 1
                claim = self.runner.claim()
                job = self.job(accepted.job_id)
                boundary = record.uploads_expire_at if deadline == "upload" else job.lease_expires_at
                self.now = boundary - 1
                read_manifest = self.uploads.manifest
                prior_drafts = len(self.step_payloads)

                def advance_after_read(*args):
                    manifest = read_manifest(*args)
                    if len(self.step_payloads) > prior_drafts:
                        self.now = boundary
                    return manifest

                with mock.patch.object(self.uploads, "manifest", side_effect=advance_after_read):
                    self.runner.run(claim)
                self.assertEqual(self.spend_marks, [])
                self.assertEqual(self.provider_calls, [])
                rejected = self.job(accepted.job_id)
                self.assertIsNone(rejected.paid_step)
                if deadline == "upload":
                    self.assertEqual(rejected.error_code, "RESULT_EXPIRED")
                else:
                    self.assertIsNone(rejected.error_code)
                    self.assertTrue(self.runner.run_once())
                    self.assertEqual(self.provider_calls, [1])
                    self.assertEqual(self.job(accepted.job_id).state, "completed")

    def test_authority_lost_before_the_private_paid_mark_stops_analysis_with_no_spend(self):
        # #306 E4-S1: the private draft's paid mark runs the locked authority check first.
        for name, change, undo in fixture.authority_changes(self):
            with self.subTest(change=name):
                self.reset_quotas()
                accepted = self.create(key=f"authority-{name}")
                claim = self.runner.claim()
                self.assertEqual(claim.job_id, accepted.job_id)
                self.admin_sql(change)
                try:
                    self.runner.run(claim)
                finally:
                    self.admin_sql(undo)
                job = self.job(accepted.job_id)
                self.assertEqual((job.state, job.error_code, job.paid_step), ("failed", "AUTH_REQUIRED", None))
                self.assertEqual(self.request(accepted.request_id).state, "failed")
                self.assertEqual(self.spend_marks, [])
                self.assertEqual(self.provider_calls, [])

    def test_deadlines_crossing_the_paid_marker_commit_prevent_handoff(self):
        for deadline in ("upload", "lease"):
            with self.subTest(deadline=deadline):
                accepted = self.create(key=f"commit-{deadline}")
                record = self.request(accepted.request_id)
                if deadline == "upload":
                    self.now = record.uploads_expire_at - 1
                claim = self.runner.claim()
                boundary = (record.uploads_expire_at if deadline == "upload"
                            else self.job(accepted.job_id).lease_expires_at)
                saw_marker = False
                original_update = self.runner._store.update_job

                def update(*args, **changes):
                    nonlocal saw_marker
                    result = original_update(*args, **changes)
                    saw_marker |= changes.get("paid_step") == "draft"
                    return result

                @contextmanager
                def advance_at_commit():
                    with self.runtime() as connection:
                        yield connection
                    if saw_marker:
                        self.now = boundary

                with (mock.patch.object(self.runner._store, "update_job", side_effect=update),
                      mock.patch.object(self.runner._tx, "_connections", advance_at_commit)):
                    self.runner.run(claim)
                self.assertTrue(saw_marker)
                self.assertEqual(self.spend_marks, [])
                self.assertEqual(self.provider_calls, [])
                job = self.job(accepted.job_id)
                self.assertIsNone(job.paid_step)
                if deadline == "upload":
                    self.assertEqual(job.error_code, "RESULT_EXPIRED")
                else:
                    self.assertIsNone(job.error_code)
                    self.assertTrue(self.runner.run_once())
                    self.assertEqual(self.provider_calls, [1])

    def test_pdf_at_48_mib_is_admitted_and_oversized_pdf_is_refused_before_put(self):
        maximum = 48 * 1024 * 1024
        for size in (maximum, maximum + 1):
            with self.subTest(size=size):
                raw = json.dumps({"design_files": [{"name": "plans.pdf", "data_url": padded_pdf(size)}]}).encode()
                calls = len(self.provider.calls)
                if size == maximum:
                    self.create(raw)
                    (stored, headers), = self.provider.objects.values()
                    self.assertEqual((len(stored), headers["ContentType"]), (maximum, "application/pdf"))
                    self.assertEqual(self.counts(), (1, 1, 1))
                    self.provider.objects.clear()
                else:
                    self.assert_error("DESIGN_REQUIRED", self.create, raw=raw, key="large-pdf")
                    self.assertEqual(len(self.provider.calls), calls)
                    self.assertEqual(self.counts(), (1, 1, 1))
                del raw

    def test_mixed_pdf_and_image_share_the_decoded_byte_budget(self):
        pdf, image = support.synthetic_pdf(1), png()
        raw = create_body([("plans.pdf", "application/pdf", pdf), ("front.png", "image/png", image)])
        total = len(pdf) + len(image)
        with mock.patch.object(server, "MAX_DRAFT_SOURCE_BYTES", total - 1):
            self.assert_error("DESIGN_REQUIRED", self.create, raw=raw)
        self.assertEqual(self.provider.calls, [])
        with mock.patch.object(server, "MAX_DRAFT_SOURCE_BYTES", total):
            self.create(raw)
        self.assertEqual([action for action, _ in self.provider.calls], ["PUT", "GET", "PUT", "GET"])

    def test_private_draft_reclaimed_after_provider_entry_requires_recovery(self):
        accepted = self.create()
        analyse = self.steps._cores.draft

        def interrupt(*args, **kwargs):
            analyse(*args, **kwargs)
            raise fixture.Crash()

        with (mock.patch.object(self.steps, "_cores", replace(self.steps._cores, draft=interrupt)),
              self.assertRaises(fixture.Crash)):
            self.runner.run_once()
        self.assertEqual(self.job(accepted.job_id).paid_step, "draft")
        self.now = self.job(accepted.job_id).lease_expires_at
        self.reopen()
        self.assertFalse(self.runner.run_once())
        self.assertEqual(self.job(accepted.job_id).error_code, "RECOVERY_REQUIRED")
        self.assertEqual(self.provider_calls, [1])

    def test_commit_failure_rolls_back_and_lost_reply_reads_the_durable_receipt(self):
        for outcome in ("rollback", "lost_reply"):
            with self.subTest(outcome=outcome):
                self.reopen(service_connections=self.commit_fault(outcome))
                if outcome == "rollback":
                    self.assert_error("CAPACITY_UNAVAILABLE", self.create, key=outcome)
                    self.assertEqual(self.counts(), (0, 0, 0))
                    # The service cannot tell this from a commit that landed, so the lease holds the key and files.
                    staged, = self.stored_files()
                    self.assertEqual((staged["attached_request_id"], staged["abandoned_at"]), (None, None))
                    self.reopen()
                    self.now += STAGING_SECONDS - 1
                    self.assert_error("CAPACITY_UNAVAILABLE", self.create, key=outcome)
                    self.assertEqual(self.cleanup.state(*self.target(staged)), "staging")
                    self.now += 1
                    self.create(key=outcome)
                else:
                    accepted = self.create(key=outcome)
                    self.assertTrue(accepted.replayed)
                    before = list(self.provider.calls)
                    self.assertEqual(self.create(key=outcome), accepted)
                    self.assertEqual(self.provider.calls, before)
        self.assertEqual(self.counts(), (2, 2, 2))
        self.assertEqual(sum(row["attached_request_id"] is not None for row in self.stored_files()), 2)

    def test_expiry_boundaries_and_corrupt_or_unavailable_gets_precede_spend(self):
        def outage(key):
            raise TimeoutError("synthetic GET outage")

        for index, (operation, expected, state) in enumerate((
                ("missing", "DESIGN_REQUIRED", "needs_input"),
                ("wrong_metadata", "DESIGN_REQUIRED", "needs_input"),
                ("wrong_bytes", "DESIGN_REQUIRED", "needs_input"),
                ("outage", "CAPACITY_UNAVAILABLE", "failed"),
                ("expires_during_get", "RESULT_EXPIRED", "failed"),
                ("exactly_expired", "RESULT_EXPIRED", "failed"),
                ("one_tick_left", None, "awaiting_confirmation"),
        )):
            with self.subTest(operation=operation):
                accepted = self.create(key=f"input-{index}")
                record = self.request(accepted.request_id)
                key = next(row["storage_key"] for row in self.stored_files() if row["attached_request_id"] == record.request_id)
                data, metadata = self.provider.objects[key]
                before = len(self.provider.calls)
                if operation == "missing":
                    del self.provider.objects[key]
                elif operation == "wrong_metadata":
                    metadata["ContentType"] = "image/webp"
                elif operation == "wrong_bytes":
                    self.provider.objects[key] = (b"\0" + data[1:], metadata)
                elif operation == "outage":
                    self.provider.hooks["GET"] = outage
                elif operation == "expires_during_get":
                    self.now = record.uploads_expire_at - 1
                    self.provider.hooks["GET"] = lambda _: setattr(self, "now", record.uploads_expire_at)
                elif operation == "exactly_expired":
                    self.now = record.uploads_expire_at
                else:
                    self.now = record.uploads_expire_at - 1
                self.runner.run_once()
                self.provider.hooks.clear()
                self.assertEqual((self.request(record.request_id).state, self.job(accepted.job_id).error_code),
                                 (state, expected))
                if expected is not None:
                    self.assertEqual(self.spend_marks, [])
                if operation == "exactly_expired":
                    self.assertEqual(len(self.provider.calls), before)
                    self.assert_error("RESULT_EXPIRED", self.service.draft, self.ctx("confirm"), record.request_id,
                                      idempotency_key="at-deadline")
                    self.assertEqual(self.cleanup.reconcile(*self.target(next(
                        row for row in self.stored_files() if row["attached_request_id"] == record.request_id))),
                        "committed")
        self.assertEqual(len(self.spend_marks), 1)
        self.assertEqual(self.provider_calls, [1])

    def test_restart_stages_are_durable_and_cleanup_requires_a_clear_exact_hold(self):
        renders = [("front.png", "image/png", png()), ("back.png", "image/png", png(shade=50))]
        for index, crash_after in enumerate((0, 1, 2)):
            with self.subTest(crash_after=crash_after):
                key = f"crash-{index}"
                current = self.uploads.transfer

                def crash_before(staged, sources):
                    if crash_after == 0:
                        raise fixture.Crash()
                    current(staged, sources)
                    raise fixture.Crash()

                gets = 0

                def crash_during(key):
                    nonlocal gets
                    gets += 1
                    if crash_after == 1 and gets == 1:
                        raise fixture.Crash()

                self.provider.hooks["GET"] = crash_during
                with mock.patch.object(self.uploads, "transfer", side_effect=crash_before), self.assertRaises(fixture.Crash):
                    self.create(create_body(renders), key=key)
                self.provider.hooks.clear()
                self.reopen()
                self.assertEqual(self.counts(), (0, 0, 0))
                files = [row for row in self.stored_files() if row["lease_until"] == self.now + STAGING_SECONDS]
                self.assertEqual(len(files), 2)
                target, unrelated = map(self.target, files)
                self.now += STAGING_SECONDS - 1
                self.assertEqual(self.cleanup.reconcile(*target), "staging")
                self.now += 1
                self.assertEqual(self.cleanup.reconcile(*target), "unknown_hold")
                self.assertEqual(self.cleanup.set_hold(*target, held=True), "held")
                self.assertEqual(self.cleanup.reconcile(*target), "held")
                self.cleanup.set_hold(*unrelated, held=False)
                self.assertEqual(self.cleanup.reconcile(*unrelated), "reconciled")
                self.cleanup.set_hold(*target, held=False)
                self.assertEqual(self.cleanup.reconcile(*target), "reconciled")
                self.assertEqual(self.cleanup.set_hold(*target, held=True), "reconciled")

    def test_takeover_fences_late_writer_and_orders_hold_during_delete(self):
        ready, release = threading.Event(), threading.Event()
        first_key = []
        errors = []

        def block_first(key):
            if not first_key:
                first_key.append(key)
                ready.set()
                if not release.wait(15):
                    raise TimeoutError("synthetic PUT did not resume")

        def writer():
            try:
                self.create()
            except BaseException as error:
                errors.append(error)

        self.provider.hooks["PUT"] = block_first
        thread = threading.Thread(target=writer)
        thread.start()
        try:
            self.assertTrue(ready.wait(15))
            self.assert_error("CAPACITY_UNAVAILABLE", self.create)
            self.assert_error("IDEMPOTENCY_CONFLICT", self.create, raw=create_body(notes="Other booth details."))
            old, = self.stored_files()
            target = self.target(old)
            self.now += STAGING_SECONDS
            self.cleanup.set_hold(*target, held=False)
            self.assertEqual(self.cleanup.reconcile(*target), "pending")
            self.assertNotIn(("HEAD", old["storage_key"]), self.provider.calls)
            accepted = self.create()
        finally:
            release.set()
            thread.join(15)
        self.assertFalse(thread.is_alive())
        # A same-body late finaliser either sees the winning receipt or abandons its own lease.
        self.assertTrue(not errors or len(errors) == 1 and getattr(errors[0], "code", None) == "CAPACITY_UNAVAILABLE")
        self.assertEqual(self.counts(), (1, 1, 1))
        new = next(row for row in self.stored_files() if row["attached_request_id"] == accepted.request_id)
        self.assertNotEqual(old["storage_key"], new["storage_key"])
        self.assertIn(old["storage_key"], self.provider.objects)
        hold_results = []
        self.provider.hooks["DELETE"] = lambda _: hold_results.append(self.cleanup.set_hold(*target, held=True))
        self.assertEqual(self.cleanup.reconcile(*target), "reconciled")
        self.assertEqual(hold_results, ["pending"])
        self.assertIn(new["storage_key"], self.provider.objects)
        self.assertEqual(self.cleanup.reconcile(*self.target(new)), "committed")

    def test_provider_outages_retain_exact_unknown_put_and_delete_records(self):
        def outage(key):
            raise TimeoutError("synthetic outage with an uncertain result")

        self.provider.hooks["PUT"] = outage
        self.assert_error("CAPACITY_UNAVAILABLE", self.create, key="uncertain-put")
        put, = self.stored_files()
        self.assertEqual(put["write_state"], "writing")
        self.cleanup.set_hold(*self.target(put), held=False)
        self.assertEqual(self.cleanup.reconcile(*self.target(put)), "pending")
        self.assertNotIn(("HEAD", put["storage_key"]), self.provider.calls)
        self.assertEqual(self.counts(), (0, 0, 0))
        self.provider.hooks.clear()

        self.provider.hooks["GET"] = outage
        self.assert_error("CAPACITY_UNAVAILABLE", self.create, key="verify-outage")
        stored = next(row for row in self.stored_files() if row["write_state"] == "written")
        target = self.target(stored)
        self.cleanup.set_hold(*target, held=False)
        self.provider.hooks["HEAD"] = outage
        self.assertEqual(self.cleanup.reconcile(*target), "pending")
        self.assertNotIn(("DELETE", stored["storage_key"]), self.provider.calls)
        self.provider.hooks.clear()

        def missing_bucket(key):
            raise UnavailableNamespace()

        self.provider.hooks["HEAD"] = missing_bucket
        self.assertEqual(self.cleanup.reconcile(*target), "pending")
        self.assertNotIn(("DELETE", stored["storage_key"]), self.provider.calls)
        self.provider.hooks.clear()
        _, metadata = self.provider.objects[stored["storage_key"]]
        metadata["ContentType"] = "image/webp"
        self.assertEqual(self.cleanup.reconcile(*target), "pending")
        self.assertNotIn(("DELETE", stored["storage_key"]), self.provider.calls)
        metadata["ContentType"] = "image/png"

        def lost_delete_reply(key):
            self.provider.objects.pop(key)
            outage(key)

        self.provider.hooks["DELETE"] = lost_delete_reply
        self.assertEqual(self.cleanup.reconcile(*target), "pending")
        self.provider.hooks.clear()
        self.reopen()
        self.assertEqual(self.cleanup.reconcile(*target), "reconciled")
        self.assertEqual(self.provider.calls.count(("DELETE", stored["storage_key"])), 1)
        self.assertEqual(self.counts(), (0, 0, 0))
        self.assertEqual(self.spend_marks, [])

    def abandoned_version(self, key):
        def offline(_):
            raise TimeoutError("synthetic verification outage")

        self.provider.hooks["GET"] = offline
        try:
            self.assert_error("CAPACITY_UNAVAILABLE", self.create, key=key)
        finally:
            self.provider.hooks.clear()
        entry = next(row for row in self.stored_files() if row["storage_key"] == self.provider.calls[-1][1])
        return self.target(entry), entry["storage_key"]

    def test_interrupted_cleanup_reconciles_the_same_version_using_current_hold_and_evidence(self):
        for loss, held in (("before_io", True), ("after_dispatch", True), ("after_delete", True),
                           ("finalise_rollback", False), ("finalise_reply", False)):
            with self.subTest(loss=loss, held=held):
                target, key = self.abandoned_version(loss)
                self.cleanup.set_hold(*target, held=False)
                transactions = 0

                @contextmanager
                def interrupt():
                    nonlocal transactions
                    transactions += 1
                    with self.maintenance() as connection:
                        yield connection
                        if loss == "finalise_rollback" and transactions == 3:
                            raise fixture.Crash()
                    after_commit = {"before_io": 1, "after_dispatch": 2, "finalise_reply": 3}
                    if after_commit.get(loss) == transactions:
                        raise fixture.Crash()

                def lose_worker_after_delete(storage_key):
                    self.provider.objects.pop(storage_key)
                    raise fixture.Crash()

                if loss == "after_delete":
                    self.provider.hooks["DELETE"] = lose_worker_after_delete
                with mock.patch.object(self.cleanup._tx, "_connections", interrupt), self.assertRaises(fixture.Crash):
                    self.cleanup.reconcile(*target)
                self.provider.hooks.clear()
                self.reopen()
                if held:
                    status = self.cleanup.set_hold(*target, held=True)
                    self.assertEqual(status, "held" if loss == "before_io" else "pending")
                if loss == "after_dispatch":
                    before = len(self.provider.calls)
                    self.assertIn(key, self.provider.objects)
                    self.assertEqual(self.cleanup.reconcile(*target), "pending")
                    self.assertEqual(self.provider.calls[before:], [("HEAD", key)])
                    self.assertNotIn(("DELETE", key), self.provider.calls)
                    continue
                if loss == "before_io":
                    self.assertIn(key, self.provider.objects)
                    self.assertEqual(self.cleanup.reconcile(*target), "held")
                    self.assertNotIn(("DELETE", key), self.provider.calls)
                    self.cleanup.set_hold(*target, held=False)
                before = len(self.provider.calls)
                self.assertEqual(self.cleanup.reconcile(*target), "reconciled")
                self.assertEqual(self.provider.calls.count(("DELETE", key)), 1)
                self.assertNotIn(key, self.provider.objects)
                if loss == "finalise_reply":
                    self.assertEqual(len(self.provider.calls), before)
                elif loss != "before_io":
                    self.assertEqual(self.provider.calls[before:], [("HEAD", key)])
                self.assertEqual(self.cleanup.set_hold(*target, held=True), "reconciled")

    def test_replaced_claim_and_hold_before_dispatch_fence_the_original_worker(self):
        for interleave in ("replace", "hold"):
            with self.subTest(interleave=interleave):
                target, key = self.abandoned_version(interleave)
                self.cleanup.set_hold(*target, held=False)

                def race(_):
                    self.provider.hooks.clear()
                    if interleave == "replace":
                        self.assertEqual(self.cleanup.reconcile(*target), "reconciled")
                    else:
                        self.assertEqual(self.cleanup.set_hold(*target, held=True), "held")

                self.provider.hooks["HEAD"] = race
                result = self.cleanup.reconcile(*target)
                if interleave == "replace":
                    self.assertEqual(result, "reconciled")
                    self.assertEqual(self.provider.calls.count(("DELETE", key)), 1)
                else:
                    self.assertEqual(result, "held")
                    self.assertNotIn(("DELETE", key), self.provider.calls)

    def test_unknown_delete_with_present_object_only_observes_even_after_restart(self):
        target, key = self.abandoned_version("unknown-delete")
        self.cleanup.set_hold(*target, held=False)

        def timeout(_):
            raise TimeoutError("synthetic uncertain deletion")

        self.provider.hooks["DELETE"] = timeout
        self.assertEqual(self.cleanup.reconcile(*target), "pending")
        self.provider.hooks.clear()
        self.reopen()
        before = len(self.provider.calls)
        self.assertEqual(self.cleanup.reconcile(*target), "pending")
        self.assertEqual(self.provider.calls[before:], [("HEAD", key)])
        self.assertEqual(self.provider.calls.count(("DELETE", key)), 1)


class SQLiteQuoteUploadStorageTest(UploadCases, unittest.TestCase):
    setUp = fixture.SQLiteQuoteServiceTest.setUp
    transaction = fixture.SQLiteQuoteServiceTest.transaction
    admin = fixture.SQLiteQuoteServiceTest.admin
    registry_now = fixture.SQLiteQuoteServiceTest.registry_now
    steady = fixture.SQLiteQuoteServiceTest.steady
    maintenance_transaction = transaction


@unittest.skipUnless(fixture.postgres_enabled(), "disposable PostgreSQL 17 service is not configured")
class PostgresQuoteUploadStorageTest(UploadCases, unittest.TestCase):
    migration_head = migrations.QUOTE_API_RECORD_GUARDS_MIGRATION_ID
    setUp = fixture.PostgresQuoteServiceTest.setUp
    transaction = fixture.PostgresQuoteServiceTest.transaction
    admin = fixture.PostgresQuoteServiceTest.admin
    registry_now = fixture.PostgresQuoteServiceTest.registry_now
    steady = fixture.PostgresQuoteServiceTest.steady

    @contextmanager
    def maintenance_transaction(self):
        from tests.disposable_database_mode import bootstrap_settings, role_url

        url = role_url(bootstrap_settings(), "sqag_maintenance", self.database.name)
        with self.psycopg.connect(url, row_factory=self.dict_row) as connection:
            yield self.adapter(connection)

    def test_migration_016_runtime_and_maintenance_privileges_and_readiness(self):
        accepted = self.create()
        self.assertEqual(self.counts(), (1, 1, 1))
        with self.runtime() as connection:
            self.assertTrue(quote_api_readiness.verify_quote_api_readiness(
                connection, fixture.ROOT / "migrations", require_uploads=True))
            self.assertEqual(connection.execute(
                "select public.sqag_quote_api_uploads_ready(?) as ready", ("0" * 64,)).fetchone(), {"ready": False})
        for statement in (
            "select * from public.sqag_quote_upload_cleanup",
            "select * from public.sqag_schema_migrations",
            "delete from public.sqag_quote_upload_files",
            "update public.sqag_quote_upload_files set storage_key='wrong'",
        ):
            with self.subTest(statement=statement), self.assertRaises(self.psycopg.errors.InsufficientPrivilege):
                with self.runtime() as connection:
                    connection.execute(statement)
        for statement in (
            "update public.sqag_quote_upload_attempts set attached_request_id=null",
            "update public.sqag_quote_upload_files set write_state='written'",
            "select public.sqag_quote_api_uploads_ready('unverified')",
        ):
            with self.subTest(statement=statement), self.assertRaises(self.psycopg.errors.InsufficientPrivilege):
                with self.maintenance() as connection:
                    connection.execute(statement)
        self.assertEqual(self.request(accepted.request_id).state, "drafting")

    def test_015_to_016_upgrade_proves_016_and_the_api_opens_only_with_the_whole_ledger(self):
        from tests.disposable_database_mode import DisposableDatabase, role_url

        prefix = DisposableDatabase(self.database.settings, migration_head=migrations.QUOTE_API_READINESS_MIGRATION_ID)
        self.addCleanup(prefix.drop)
        prefix.create()
        source = fixture.ROOT / "migrations"
        manifest = migrations.migration_manifest(source)
        with self.psycopg.connect(prefix.runtime_url, row_factory=self.dict_row) as connection:
            runtime = self.adapter(connection)
            self.assertFalse(quote_api_readiness.verify_quote_api_readiness(runtime, source))
        migrator_url = role_url(prefix.settings, "sqag_migrator", prefix.name)
        with self.psycopg.connect(migrator_url, row_factory=self.dict_row) as connection:
            migrator = self.adapter(connection)
            pending = migrations.inspect_postgres_migrations(migrator, manifest)
            self.assertEqual(pending["blockers"], [])
            self.assertEqual(pending["pendingMigrationIds"], [migrations.QUOTE_API_UPLOADS_MIGRATION_ID,
                                                              migrations.QUOTE_API_RESULTS_MIGRATION_ID,
                                                              migrations.QUOTE_API_SERVICE_CUSTODY_MIGRATION_ID,
                                                              migrations.QUOTE_GENERATION_ADMISSION_MIGRATION_ID,
                                                              migrations.QUOTE_API_CLEANUP_GRANTS_MIGRATION_ID,
                                                              self.migration_head,
                                                              migrations.TELEMETRY_GATEWAY_PROVIDER_MIGRATION_ID])
            through_uploads = tuple(item for item in manifest if item.sequence_no <= 15)
            self.assertEqual(migrations.apply_postgres_migrations(migrator, through_uploads)["appliedNow"],
                             [migrations.QUOTE_API_UPLOADS_MIGRATION_ID])
        with self.psycopg.connect(prefix.runtime_url, row_factory=self.dict_row) as connection:
            runtime = self.adapter(connection)
            self.assertEqual(runtime.execute("select public.sqag_quote_api_uploads_ready(?) as ready",
                                             (through_uploads[-1].checksum_sha256,)).fetchone(), {"ready": True})
            self.assertFalse(quote_api_readiness.verify_quote_api_readiness(runtime, source, require_uploads=True))
        with self.psycopg.connect(migrator_url, row_factory=self.dict_row) as connection:
            migrations.apply_postgres_migrations(self.adapter(connection), manifest)
        with self.psycopg.connect(prefix.runtime_url, row_factory=self.dict_row) as connection:
            runtime = self.adapter(connection)
            self.assertTrue(quote_api_readiness.verify_quote_api_readiness(runtime, source))
            self.assertTrue(quote_api_readiness.verify_quote_api_readiness(runtime, source, require_uploads=True))


if __name__ == "__main__":
    unittest.main()
