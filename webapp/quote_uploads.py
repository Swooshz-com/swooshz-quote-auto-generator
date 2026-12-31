"""Private original uploads for the dormant Quotation API service."""
from __future__ import annotations

import base64
import binascii
from dataclasses import dataclass, replace
import hashlib
import json
import secrets
import time
from typing import Protocol

from webapp import api_schema, model_intake
from webapp.api_catalogue import API_LIMITS, CATALOGUE
from webapp.api_projection import field_schema
from webapp.object_storage import (
    ObjectArtifactMetadata, ObjectStorageBackend, ObjectStorageContractError,
    ObjectStorageIntegrityError, ObjectStorageNotFoundError, artifact_checksum, object_artifact_key,
)
from webapp.quote_service import RENDER_TYPES, ServiceError, UPLOAD_SECONDS, _Store, _Transactions, _row


STAGING_SECONDS = 900
OWNER_TYPE = "quote_api_upload"
FILE_KIND = "original"
STORAGE_FILENAME = "input.bin"
REMOVED_FILE_NAME = "removed"
_ATTEMPT_COLUMNS = (
    "workspace_id", "attempt_id", "candidate_request_id", "tenant_id", "auth_mode",
    "owner_subject", "caller_id", "scope_digest", "body_digest", "backend_id",
    "staged_at", "lease_until", "retain_until", "abandoned_at", "attached_request_id",
)
_FILE_COLUMNS = (
    "workspace_id", "attempt_id", "slot", "version_id", "display_name", "media_type",
    "size_bytes", "checksum_sha256", "storage_key", "write_state",
)
_MODEL_TYPES = {media: (kind, limit) for kind, (media, limit) in model_intake.DESIGN_FORMATS.items()}


@dataclass(frozen=True)
class SourceFile:
    name: str
    media_type: str
    data: bytes
    sha256: str

    def descriptor(self):
        return {"name": self.name, "media_type": self.media_type, "bytes": len(self.data), "sha256": self.sha256}


def _unique_fields(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Repeated field")
    return result


def _decode(encoded, limit):
    if not encoded or len(encoded) > 4 * ((limit + 2) // 3):
        raise ServiceError("DESIGN_REQUIRED")
    try:
        data = base64.b64decode(encoded, validate=True)
        if data and len(data) <= limit and base64.b64encode(data).decode("ascii") == encoded:
            return data
    except (ValueError, binascii.Error):
        pass
    raise ServiceError("DESIGN_REQUIRED")


@dataclass(frozen=True)
class EncodedFile:
    """One design file as sent: its base64 text, not yet decoded or checked."""
    name: str
    media_type: str
    encoded: str
    model: bool

    def digest_entry(self):
        return {"name": self.name, "media_type": self.media_type,
                "encoded_sha256": hashlib.sha256(self.encoded.encode("ascii")).hexdigest()}


@dataclass(frozen=True)
class UploadEnvelope:
    """A parsed create body whose files are still base64 text (PR 510 G2 L6).

    parse_upload_body checks the JSON shape, names, media types and encoded lengths; designs()
    gives each file as the SHA-256 of its base64 text, so the receipt lookup needs no decode.
    decode() then decodes and checks every file (signatures, dimensions, pages, model intake)."""
    files: tuple[EncodedFile, ...]
    notes: object
    client_reference: object
    quote_details: dict | None = None  # the client and project details given, checked

    def designs(self):
        return [item.digest_entry() for item in self.files]

    def decode(self):
        from webapp import server

        with server.pdf_pages.PdfWork(server.pdf_pages.FOR_A_REQUEST) as pdfs:
            return self._decoded(server, pdfs)

    def _decoded(self, server, pdfs):
        sources = []
        remaining = server.MAX_DRAFT_SOURCE_BYTES
        pdf_pages = []
        for item in self.files:
            if item.model:
                pdfs.end_counting()  # reading a 3D file takes long, and others wait for the place
                kind, model_limit = _MODEL_TYPES[item.media_type]
                data = _decode(item.encoded, min(remaining, model_intake.LIMITS[model_limit]))
                try:
                    if model_intake.sniff(data) != kind:
                        raise ServiceError("DESIGN_REQUIRED")
                    model_intake.read_design(data, name=item.name)
                except model_intake.IntakeRefused:
                    raise ServiceError("DESIGN_REQUIRED") from None
            else:
                limit = min(remaining, _render_limit(item.media_type, server))
                data = _decode(item.encoded, limit)
                try:
                    server.validate_draft_media(f"data:{item.media_type};base64,{item.encoded}", limit,
                                                pdf_page_counts=pdf_pages, pdfs=pdfs)
                except server.OpenAIAnalysisError:
                    raise ServiceError("DESIGN_REQUIRED") from None
                if sum(pdf_pages) > server.MAX_DRAFT_PDF_PAGES:
                    raise ServiceError("DESIGN_REQUIRED")
            remaining -= len(data)
            sources.append(SourceFile(item.name, item.media_type, data, artifact_checksum(data)))
        return tuple(sources)


def _render_limit(media, server):
    return server.MAX_PDF_BYTES if media == "application/pdf" else API_LIMITS["image_bytes"]


def _encoded_length_ok(encoded, limit):
    return bool(encoded) and encoded.isascii() and len(encoded) <= 4 * ((limit + 2) // 3)


def parse_upload_body(raw_body):
    """Validate the wire body's shape with no base64 decode; returns an UploadEnvelope."""
    from webapp import server
    from webapp.quote_api_details import create_details

    if type(raw_body) is not bytes or len(raw_body) > server.MAX_JOB_REQUEST_BYTES:
        raise ServiceError("INVALID_REQUEST")
    try:
        body = json.loads(raw_body.decode("utf-8"), object_pairs_hook=_unique_fields)
    except (ValueError, RecursionError):
        raise ServiceError("INVALID_REQUEST") from None
    field = CATALOGUE.get("create").request
    schema = field_schema(replace(field, require_any=()),
                          (("anyOf", [{"required": list(group)} for group in field.require_any]),))
    try:
        api_schema.check(schema, body, root=schema)
    except api_schema.SchemaViolation:
        raise ServiceError("INVALID_REQUEST") from None
    renders, model = body.get("design_files", []), body.get("design_model")
    if len(renders) > server.MAX_REFERENCE_IMAGES or ("design_files" in body and not renders):
        raise ServiceError("DESIGN_REQUIRED")
    files = []
    for entry in renders + ([model] if model else []):
        name = entry["name"]
        if (len(name) > 128 or not name.strip() or any(ord(char) < 32 or ord(char) == 127
                                                     or 0xD800 <= ord(char) <= 0xDFFF for char in name)):
            raise ServiceError("INVALID_REQUEST")
        if entry is model:
            media, encoded = entry["media_type"], entry["data_base64"]
            limit = model_intake.LIMITS[_MODEL_TYPES[media][1]]
        else:
            url = entry["data_url"]
            comma = url.find(",", 0, 40)
            if comma < 0:
                raise ServiceError("DESIGN_REQUIRED")
            prefix, encoded = url[:comma], url[comma + 1:]
            media = prefix.removeprefix("data:").removesuffix(";base64")
            if prefix != f"data:{media};base64" or media not in RENDER_TYPES:
                raise ServiceError("DESIGN_REQUIRED")
            limit = _render_limit(media, server)
        if not _encoded_length_ok(encoded, min(limit, server.MAX_DRAFT_SOURCE_BYTES)):
            raise ServiceError("DESIGN_REQUIRED")
        files.append(EncodedFile(name, media, encoded, entry is model))
    return UploadEnvelope(tuple(files), body.get("notes"), body.get("client_reference"), create_details(body))


def _metadata(workspace, version, media, size, digest, timestamp):
    key = object_artifact_key(workspace_id=workspace, owner_type=OWNER_TYPE, owner_id=version,
                              artifact_kind=FILE_KIND, filename=STORAGE_FILENAME, checksum_sha256=digest)
    return ObjectArtifactMetadata(workspace, OWNER_TYPE, version, FILE_KIND, STORAGE_FILENAME,
                                  media, size, digest, key, str(timestamp), str(timestamp))


def _file_metadata(row, staged_at):
    metadata = _metadata(row["workspace_id"], row["version_id"], row["media_type"],
                         row["size_bytes"], row["checksum_sha256"], staged_at)
    if metadata.storage_key != row["storage_key"]:
        raise ServiceError("DESIGN_REQUIRED")
    return metadata


def _one(cursor, columns):
    value = cursor.fetchone()
    return _row(value, columns) if value is not None else None


@dataclass(frozen=True)
class StagedUpload:
    workspace_id: str
    attempt_id: str
    request_id: str
    admitted_at: int
    files: tuple[ObjectArtifactMetadata, ...]

    def inputs(self, sources):
        return {"private_uploads": True, "designs": [
            {**source.descriptor(), "version": item.owner_id} for source, item in zip(sources, self.files, strict=True)
        ]}


@dataclass(frozen=True)
class _UploadManifest:
    attempt_id: str
    files: tuple[ObjectArtifactMetadata, ...]
    lease_expires_at: int
    retain_until: int


class PrivateUploadBackend(ObjectStorageBackend, Protocol):
    def retrieve_private_artifact(self, metadata: ObjectArtifactMetadata, *, workspace_id: str) -> bytes: ...


class PrivateUploads:
    """Own staging, verified storage I/O and request-bound reads. The service owns publication."""

    def __init__(self, *, connections, dialect, backend: PrivateUploadBackend, backend_id: str, clock=time.time):
        if not backend_id:
            raise ValueError("Missing private upload backend identity")
        self._tx = _Transactions(connections, dialect)
        self._store = _Store(dialect)
        self._backend = backend
        self._backend_id = backend_id
        self._clock = clock

    def _attempt(self, connection, workspace, attempt_id):
        return _one(self._store.x(connection, f"select {', '.join(_ATTEMPT_COLUMNS)} from public.sqag_quote_upload_attempts "
                                  "where workspace_id=? and attempt_id=? for update", (workspace, attempt_id)),
                    _ATTEMPT_COLUMNS)

    def reserve(self, connection, context, scope_digest, body_digest, request_id, sources, now):
        current = _one(self._store.x(connection, f"select {', '.join(_ATTEMPT_COLUMNS)} from public.sqag_quote_upload_attempts "
                                     "where workspace_id=? and scope_digest=? and abandoned_at is null "
                                     "and attached_request_id is null for update", (context.workspace_id, scope_digest)),
                       _ATTEMPT_COLUMNS)
        if current is not None:
            if current["body_digest"] != body_digest and now < current["lease_until"]:
                raise ServiceError("IDEMPOTENCY_CONFLICT")
            if now < current["lease_until"]:
                raise ServiceError("CAPACITY_UNAVAILABLE")
            self._store.x(connection, "update public.sqag_quote_upload_attempts set abandoned_at=? where workspace_id=? and attempt_id=?",
                          (now, current["workspace_id"], current["attempt_id"]))
        attempt_id = secrets.token_hex(16)
        self._store.x(connection, f"insert into public.sqag_quote_upload_attempts ({', '.join(_ATTEMPT_COLUMNS[:-2])}) "
                      "values (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (context.workspace_id, attempt_id, request_id, context.tenant_id, context.auth_mode,
                       context.owner_subject, context.caller_id, scope_digest, body_digest, self._backend_id,
                       now, now + STAGING_SECONDS, now + UPLOAD_SECONDS))
        metadata = []
        for slot, source in enumerate(sources):
            entry = _metadata(context.workspace_id, secrets.token_hex(16), source.media_type,
                              len(source.data), source.sha256, now)
            self._store.x(connection, f"insert into public.sqag_quote_upload_files ({', '.join(_FILE_COLUMNS[:-1])}) "
                          "values (?,?,?,?,?,?,?,?,?)",
                          (context.workspace_id, attempt_id, slot, entry.owner_id, source.name, source.media_type,
                           entry.size_bytes, entry.checksum_sha256, entry.storage_key))
            metadata.append(entry)
        return StagedUpload(context.workspace_id, attempt_id, request_id, now, tuple(metadata))

    def _current(self, connection, staged):
        attempt = self._attempt(connection, staged.workspace_id, staged.attempt_id)
        if (attempt is None or attempt["abandoned_at"] is not None or attempt["attached_request_id"] is not None
                or int(self._clock()) >= attempt["lease_until"] or attempt["backend_id"] != self._backend_id
                or attempt["candidate_request_id"] != staged.request_id):
            raise ServiceError("CAPACITY_UNAVAILABLE")
        return attempt

    def _write_state(self, connection, staged, item, before, after):
        if before == "reserved":
            self._current(connection, staged)
        else:
            # A fenced writer may record that its already-issued PUT returned successfully.
            self._attempt(connection, staged.workspace_id, staged.attempt_id)
        changed = self._store.x(connection, "update public.sqag_quote_upload_files set write_state=? where workspace_id=? "
                                "and attempt_id=? and version_id=? and write_state=?",
                                (after, staged.workspace_id, staged.attempt_id, item.owner_id, before))
        if changed.rowcount != 1:
            raise ServiceError("CAPACITY_UNAVAILABLE")

    def transfer(self, staged, sources):
        try:
            for item, source in zip(staged.files, sources, strict=True):
                self._tx.run(lambda connection: self._write_state(connection, staged, item, "reserved", "writing"))
                stored = self._backend.store_artifact(
                    workspace_id=item.workspace_id, owner_type=item.owner_type, owner_id=item.owner_id,
                    artifact_kind=item.artifact_kind, filename=item.filename, content_type=item.content_type,
                    content=source.data,
                )
                if stored.storage_key != item.storage_key:
                    raise ObjectStorageIntegrityError("Upload key mismatch.")
                self._tx.run(lambda connection: self._write_state(connection, staged, item, "writing", "written"))
                self._fetch(item, self._backend.retrieve_artifact)
        except (ServiceError, ObjectStorageContractError):
            self.abandon(staged)
            raise ServiceError("CAPACITY_UNAVAILABLE") from None

    def abandon(self, staged):
        """Give up a staged upload at once: its key can be used again and the clean-up may take its files.
        An upload that was attached, or already given up, stays as it is."""
        self._tx.run(lambda connection: self._abandon(connection, staged))

    def _abandon(self, connection, staged):
        now = int(self._clock())
        self._store.x(connection, "update public.sqag_quote_upload_attempts set abandoned_at=? where workspace_id=? and attempt_id=? "
                      "and abandoned_at is null and attached_request_id is null",
                      (now, staged.workspace_id, staged.attempt_id))

    def attach(self, connection, context, staged, inputs):
        attempt = self._current(connection, staged)
        if not context.owns(**{name: attempt[name] for name in
                               ("workspace_id", "auth_mode", "tenant_id", "owner_subject", "caller_id")}):
            raise ServiceError("AUTH_REQUIRED")
        if not self._matches(connection, attempt, inputs):
            raise ServiceError("CAPACITY_UNAVAILABLE")
        self._store.x(connection, "update public.sqag_quote_upload_attempts set attached_request_id=? where workspace_id=? and attempt_id=?",
                      (staged.request_id, staged.workspace_id, staged.attempt_id))

    def _matches(self, connection, attempt, inputs):
        rows = self._store.x(connection, f"select {', '.join(_FILE_COLUMNS)} from public.sqag_quote_upload_files "
                             "where workspace_id=? and attempt_id=? order by slot",
                             (attempt["workspace_id"], attempt["attempt_id"])).fetchall()
        files = [_row(row, _FILE_COLUMNS) for row in rows]
        descriptors = [{"version": row["version_id"], "name": row["display_name"], "media_type": row["media_type"],
                        "bytes": row["size_bytes"], "sha256": row["checksum_sha256"]} for row in files]
        if (not files or descriptors != inputs.get("designs")
                or any(row["slot"] != slot or row["write_state"] != "written" for slot, row in enumerate(files))):
            return ()
        return tuple(_file_metadata(row, attempt["staged_at"]) for row in files)

    def manifest(self, connection, request, claim, now, *, purpose="draft") -> _UploadManifest:
        current = self._store.request(connection, claim.workspace_id, claim.request_id)
        job = self._store.job(connection, claim.workspace_id, claim.job_id)
        if (current != request or current is None or job is None or job.state != "running"
                or not job.active or job.kind != claim.kind
                or job.request_id != request.request_id or current.active_job_id != job.job_id
                or job.basis_revision != current.basis_revision or job.lease_token != claim.lease_token
                or job.attempts != claim.generation
                or now >= job.lease_expires_at or job.paid_step is not None):
            raise ServiceError("STATE_CONFLICT")
        if purpose == "draft":
            eligible = job.kind in ("draft", "straight_through") and current.state == "drafting"
        elif purpose == "export":
            eligible = (job.kind in ("export", "straight_through") and current.state == "generating"
                        and current.priced_json is not None
                        and current.priced_basis_revision == current.basis_revision
                        and (current.caller_policy == "straight_through"
                             or current.confirmed_basis_revision == current.basis_revision))
            self._store.workspace_open(connection, current)
        else:
            eligible = False
        if not eligible:
            raise ServiceError("STATE_CONFLICT")
        if now >= request.uploads_expire_at or request.expired(now):
            raise ServiceError("RESULT_EXPIRED")
        attempt, files = self.attached_source(connection, request)
        if now >= attempt["retain_until"]:
            raise ServiceError("DESIGN_REQUIRED")
        return _UploadManifest(attempt["attempt_id"], files, job.lease_expires_at, attempt["retain_until"])

    def attached_source(self, connection, request):
        """Recheck lineage without reading files or renewing source-read eligibility."""
        attempt = _one(self._store.x(connection, f"select {', '.join(_ATTEMPT_COLUMNS)} from public.sqag_quote_upload_attempts "
                                     "where workspace_id=? and attached_request_id=? and tenant_id=? "
                                     "and auth_mode='service' and owner_subject=? and caller_id=?",
                                     (request.workspace_id, request.request_id, request.tenant_id,
                                      request.owner_subject, request.caller_id)), _ATTEMPT_COLUMNS)
        if attempt is None or request.auth_mode != "service" or attempt["abandoned_at"] is not None:
            raise ServiceError("DESIGN_REQUIRED")
        if attempt["backend_id"] != self._backend_id:
            raise ServiceError("CAPACITY_UNAVAILABLE")
        files = self._matches(connection, attempt, request.json("inputs_json"))
        if not files:
            raise ServiceError("DESIGN_REQUIRED")
        return attempt, files

    def _fetch(self, item, retrieve):
        try:
            data = retrieve(item, workspace_id=item.workspace_id)
            if type(data) is not bytes or len(data) != item.size_bytes or artifact_checksum(data) != item.checksum_sha256:
                raise ObjectStorageIntegrityError("Upload integrity check failed.")
            return data
        except (ObjectStorageNotFoundError, ObjectStorageIntegrityError):
            raise ServiceError("DESIGN_REQUIRED") from None
        except ObjectStorageContractError:
            raise ServiceError("CAPACITY_UNAVAILABLE") from None

    def load(self, request, claim):
        manifest, contents = self._load(request, claim, {})
        return manifest.files, contents

    def load_for_export(self, request, claim):
        return self._load(request, claim, {"purpose": "export"})

    def _load(self, request, claim, purpose):
        def selection(connection):
            return self.manifest(connection, request, claim, int(self._clock()), **purpose)

        def check_deadlines(selected):
            # Selection and its transaction may have crossed a deadline.
            now = int(self._clock())
            if now >= selected.lease_expires_at:
                raise ServiceError("STATE_CONFLICT")
            if now >= request.uploads_expire_at or request.expired(now):
                raise ServiceError("RESULT_EXPIRED")
            if now >= selected.retain_until:
                raise ServiceError("DESIGN_REQUIRED")

        manifest = self._tx.run(selection)
        contents = []
        for item in manifest.files:
            selected = self._tx.run(selection)
            if selected != manifest:
                raise ServiceError("DESIGN_REQUIRED")
            check_deadlines(selected)
            try:
                contents.append(self._fetch(item, self._backend.retrieve_private_artifact))
            finally:
                # Classify a read that crossed a deadline before reporting its storage outcome.
                check_deadlines(selected)
        if purpose and self._tx.run(selection) != manifest:
            raise ServiceError("DESIGN_REQUIRED")
        return manifest, tuple(contents)


class CleanupBackend(Protocol):
    def private_upload_exists(self, metadata: ObjectArtifactMetadata, *, workspace_id: str) -> bool: ...

    def delete_artifact(self, metadata: ObjectArtifactMetadata, *, workspace_id: str) -> bool: ...


class PrivateUploadCleanup:
    """Maintenance-only deletion of the uploads nobody can read again, one exact file at a time: those
    of a create that was never finished, and those of a request past its upload deadline with no job
    left to run. `webapp/quote_api_cleanup.py` runs it for an operator.

    writer_quiescent(item): True once a PUT whose answer was lost can no longer land; without it such
    a file stays pending."""

    def __init__(self, *, connections, dialect, backend: CleanupBackend, backend_id: str, writer_quiescent=None,
                 clock=time.time):
        if not backend_id:
            raise ValueError("Missing private upload backend identity")
        self._tx = _Transactions(connections, dialect, role="sqag_maintenance")
        self._store = _Store(dialect)
        self._backend = backend
        self._backend_id = backend_id
        self._writer_quiescent = writer_quiescent
        self._clock = clock

    def _target(self, connection, workspace, attempt_id, version):
        # All abandonment, attachment, hold and delete decisions serialize on the attempt.
        attempt = _one(self._store.x(connection, f"select {', '.join(_ATTEMPT_COLUMNS)} from public.sqag_quote_upload_attempts "
                                     "where workspace_id=? and attempt_id=? for update", (workspace, attempt_id)),
                       _ATTEMPT_COLUMNS)
        if attempt is None or attempt["backend_id"] != self._backend_id:
            raise ServiceError("NOT_FOUND")
        file = _one(self._store.x(connection, f"select {', '.join(_FILE_COLUMNS)} from public.sqag_quote_upload_files "
                                  "where workspace_id=? and attempt_id=? and version_id=?",
                                  (workspace, attempt_id, version)), _FILE_COLUMNS)
        if file is None:
            raise ServiceError("NOT_FOUND")
        return attempt, file

    def _decision(self, connection, version):
        return _one(self._store.x(connection, "select hold_state, phase, delete_token "
                                  "from public.sqag_quote_upload_cleanup where version_id=?", (version,)),
                    ("hold_state", "phase", "delete_token"))

    def _in_use(self, connection, attempt) -> str | None:
        """Why the attempt's files must stay: a request may read them, or a create is storing them."""
        now = int(self._clock())
        if attempt["attached_request_id"] is not None:
            released = self._store.files_released(connection, attempt["workspace_id"],
                                                  attempt["attached_request_id"], "uploads_expire_at", now)
            return None if released else "committed"
        return "staging" if attempt["abandoned_at"] is None and now < attempt["lease_until"] else None

    def set_hold(self, workspace, attempt_id, version, *, held: bool):
        if type(held) is not bool:
            raise ValueError("A hold decision is required")

        def apply(connection):
            self._target(connection, workspace, attempt_id, version)
            decision = self._decision(connection, version)
            if decision is not None and decision["phase"] == "reconciled":
                return "reconciled"
            self._store.x(connection, "insert into public.sqag_quote_upload_cleanup (version_id, hold_state) values (?,?) "
                          "on conflict (version_id) do update set hold_state=excluded.hold_state",
                          (version, "held" if held else "clear"))
            if decision is not None and decision["phase"] == "deleting":
                return "pending"
            return "held" if held else "clear"

        return self._tx.run(apply)

    def state(self, workspace, attempt_id, version) -> str:
        """What reconcile would find, changing nothing: committed or staging (in use), held, pending
        (an unconfirmed write or delete), reconciled, or removable."""
        def read(connection):
            attempt, file = self._target(connection, workspace, attempt_id, version)
            decision = self._decision(connection, version)
            if decision is not None and decision["phase"] == "reconciled":
                return "reconciled"
            in_use = self._in_use(connection, attempt)
            if in_use is not None:
                return in_use
            if decision is not None and decision["hold_state"] == "held":
                return "held"
            if decision is not None and decision["phase"] == "deleting" or not self._writer_done(attempt, file):
                return "pending"
            return "removable"

        return self._tx.run(read)

    def reconcile(self, workspace, attempt_id, version, *, undecided_is_clear=False, retry_unconfirmed=False):
        """Delete one file when nothing needs it, and report where it stands.

        undecided_is_clear: a file nobody decided to hold may go; without it, it answers unknown_hold.
        retry_unconfirmed: send a delete again whose answer was lost. Keys are never reused, so the
        second delete can reach nothing but the same file."""
        token = secrets.token_hex(16)

        def claim(connection):
            attempt, file = self._target(connection, workspace, attempt_id, version)
            decision = self._decision(connection, version)
            if decision is not None and decision["phase"] == "reconciled":
                return "reconciled"
            in_use = self._in_use(connection, attempt)
            if in_use is not None:
                return in_use
            if attempt["attached_request_id"] is None and attempt["abandoned_at"] is None:
                attempt["abandoned_at"] = int(self._clock())
                self._store.x(connection, "update public.sqag_quote_upload_attempts set abandoned_at=? where workspace_id=? and attempt_id=?",
                              (attempt["abandoned_at"], workspace, attempt_id))
            if decision is None:
                if not undecided_is_clear:
                    return "unknown_hold"
                self._store.x(connection, "insert into public.sqag_quote_upload_cleanup (version_id, hold_state) "
                              "values (?,'clear')", (version,))
                decision = {"hold_state": "clear", "phase": "idle", "delete_token": None}
            if not self._writer_done(attempt, file):
                return "pending"
            item = _file_metadata(file, attempt["staged_at"])
            if decision["phase"] == "deleting" and not (retry_unconfirmed and decision["hold_state"] == "clear"):
                # The previous operation may have reached the backend. Recover by observation only.
                return item, "deleting", decision["delete_token"]
            if decision["hold_state"] == "held":
                return "held"
            self._store.x(connection, "update public.sqag_quote_upload_cleanup set phase='claimed', delete_token=? "
                          "where version_id=?", (token, version))
            return item, "claimed", token

        decision = self._tx.run(claim)
        if isinstance(decision, str):
            return decision
        item, phase, claim_token = decision

        def current(connection):
            attempt, file = self._target(connection, workspace, attempt_id, version)
            state = self._decision(connection, version)
            if state is not None and state["phase"] == "reconciled":
                return "reconciled"
            if (self._in_use(connection, attempt) is not None or not self._writer_done(attempt, file)
                    or _file_metadata(file, attempt["staged_at"]) != item
                    or state is None or state["phase"] != phase or state["delete_token"] != claim_token):
                return "pending"
            return state

        def authorise_delete(connection):
            state = current(connection)
            if isinstance(state, str):
                return state
            if state["hold_state"] != "clear":
                return "held"
            result = self._store.x(connection, "update public.sqag_quote_upload_cleanup set phase='deleting' "
                                   "where version_id=? and phase='claimed' and delete_token=?",
                                   (version, claim_token))
            return "deleting" if result.rowcount == 1 else "pending"

        def settle_absence(connection):
            state = current(connection)
            if isinstance(state, str):
                return state
            result = self._store.x(connection, "update public.sqag_quote_upload_cleanup "
                                   "set phase='reconciled', delete_token=null "
                                   "where version_id=? and phase=? and delete_token=?",
                                   (version, phase, claim_token))
            if result.rowcount != 1:
                return "pending"
            # The client named the file, so the name goes with it.
            self._store.x(connection, "update public.sqag_quote_upload_files set display_name=? "
                          "where workspace_id=? and attempt_id=? and version_id=?",
                          (REMOVED_FILE_NAME, workspace, attempt_id, version))
            return "reconciled"

        try:
            exists = self._backend.private_upload_exists(item, workspace_id=workspace)
        except ObjectStorageContractError:
            return "pending"
        if exists is False:
            return self._tx.run(settle_absence)
        if exists is not True or phase == "deleting":
            return "pending"

        outcome = self._tx.run(authorise_delete)
        if outcome != "deleting":
            return outcome
        phase = "deleting"
        try:
            if self._backend.delete_artifact(item, workspace_id=workspace) is not True:
                return "pending"
        except ObjectStorageContractError:
            return "pending"
        return self._tx.run(settle_absence)

    def _writer_done(self, attempt, file):
        """No PUT can still land. An attached or abandoned attempt starts none, but one already sent
        when a 'writing' file was abandoned may arrive late."""
        if file["write_state"] != "writing":
            return True
        return (self._writer_quiescent is not None
                and self._writer_quiescent(_file_metadata(file, attempt["staged_at"])) is True)
