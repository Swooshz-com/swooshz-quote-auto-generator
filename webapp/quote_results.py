"""Private result custody for the dormant Quotation API."""
from __future__ import annotations

from dataclasses import dataclass, replace
import hashlib
import secrets
import time
from typing import Protocol

from webapp.object_storage import (
    ObjectArtifactMetadata, ObjectStorageContractError, ObjectStorageIntegrityError,
    ObjectStorageNotFoundError, artifact_checksum, object_artifact_key,
)
from webapp.quote_service import FORMATS, ServiceError, _Store, _Transactions, _dump, _row
from webapp.quote_steps import ARTIFACT_FILES


OWNER_TYPE = "quote_api_result"
_ATTEMPTS = "public.sqag_quote_result_attempts"
_FILES = "public.sqag_quote_result_files"
_CLEANUP = "public.sqag_quote_result_cleanup"
_ATTEMPT = (
    "workspace_id", "attempt_id", "request_id", "job_id", "tenant_id", "auth_mode", "owner_subject",
    "caller_id", "policy", "basis_revision", "priced_revision", "authority_revision", "claim_token", "claim_generation",
    "priced_digest", "source_attempt_id", "source_versions", "reference_id", "profile_id", "tax_rate",
    "formats", "backend_id", "staged_at", "lease_until", "committed_at", "abandoned_at",
)
_FILE = ("workspace_id", "attempt_id", "kind", "version_id", "filename", "media_type", "size_bytes",
         "checksum_sha256", "storage_key", "write_state")
_DECISION = ("hold_state", "phase", "delete_token", "writer_quiesced")
_BINDING = ("workspace_id", "request_id", "job_id", "tenant_id", "auth_mode", "owner_subject", "caller_id",
            "policy", "basis_revision", "priced_revision", "authority_revision", "priced_digest", "reference_id",
            "profile_id", "tax_rate", "formats", "claim_generation")


class ResultWriter(Protocol):
    def store_artifact(self, *, workspace_id, owner_type, owner_id, artifact_kind, filename,
                       content_type, content) -> ObjectArtifactMetadata: ...

    def retrieve_private_artifact(self, metadata, *, workspace_id) -> bytes: ...


class ResultMaintenanceBackend(Protocol):
    def private_result_exists(self, metadata, *, workspace_id) -> bool: ...

    def delete_private_result(self, metadata, *, workspace_id) -> None: ...


def _one(cursor, columns):
    row = cursor.fetchone()
    return None if row is None else _row(row, columns)


def _formats(job):
    formats = tuple((job.formats or "").split())
    if not formats or formats != tuple(kind for kind in FORMATS if kind in formats):
        raise ServiceError("STATE_CONFLICT")
    return formats


def _binding(request, job):
    if (job is None or job.workspace_id != request.workspace_id or job.request_id != request.request_id
            or job.basis_revision != request.basis_revision or job.kind not in ("export", "straight_through")
            or request.auth_mode != "service" or not request.has_private_uploads()
            or request.priced_basis_revision != request.basis_revision or request.priced_json is None
            or (request.caller_policy == "confirm_first"
                and request.confirmed_basis_revision != request.basis_revision)):
        raise ServiceError("STATE_CONFLICT")
    return dict(zip(_BINDING, (
        request.workspace_id, request.request_id, job.job_id, request.tenant_id, request.auth_mode,
        request.owner_subject, request.caller_id, request.caller_policy, request.basis_revision,
        request.priced_basis_revision, request.authority_revision,
        hashlib.sha256(request.priced_json.encode("utf-8")).hexdigest(), request.pricing_reference_id,
        request.profile_id, request.tax_rate, _dump(_formats(job)), job.attempts,
    ), strict=True))


def _source(manifest):
    return manifest.attempt_id, _dump([item.owner_id for item in manifest.files])


def _metadata(workspace, kind, version, size, digest, staged_at):
    filename, media_type = ARTIFACT_FILES[kind]
    key = object_artifact_key(workspace_id=workspace, owner_type=OWNER_TYPE, owner_id=version,
                              artifact_kind=kind, filename=filename, checksum_sha256=digest)
    return ObjectArtifactMetadata(workspace, OWNER_TYPE, version, kind, filename, media_type,
                                  size, digest, key, str(staged_at), str(staged_at))


def _descriptor(item):
    return {"name": item.filename, "media_type": item.content_type, "bytes": item.size_bytes,
            "sha256": item.checksum_sha256}


def _file_metadata(file, staged_at):
    try:
        item = _metadata(file["workspace_id"], file["kind"], file["version_id"],
                         file["size_bytes"], file["checksum_sha256"], staged_at)
    except (KeyError, ObjectStorageContractError):
        raise ServiceError("CAPACITY_UNAVAILABLE") from None
    if (item.storage_key != file["storage_key"] or item.filename != file["filename"]
            or item.content_type != file["media_type"]):
        raise ServiceError("CAPACITY_UNAVAILABLE")
    return item


@dataclass(frozen=True)
class ResultAttempt:
    workspace_id: str
    attempt_id: str
    formats: tuple[str, ...]
    staged_at: int
    lease_until: int


@dataclass(frozen=True)
class PublishedResult:
    attempt_id: str
    files: tuple[ObjectArtifactMetadata, ...]
    expires_at: int

    def descriptors(self):
        return {"artifacts": {item.artifact_kind: _descriptor(item) for item in self.files}}


class PrivateResults:
    """Own attempt and manifest rows and immutable writes. The runner owns publication."""

    def __init__(self, *, connections, dialect, backend: ResultWriter, backend_id: str, clock=time.time):
        if not backend_id:
            raise ValueError("Missing private result backend identity")
        self._tx = _Transactions(connections, dialect)
        self._store = _Store(dialect)
        self._backend = backend
        self._backend_id = backend_id
        self._clock = clock
        try:
            self._tx.run(dialect.require_result_custody)
        except Exception:
            raise ServiceError("CAPACITY_UNAVAILABLE") from None

    def _attempt(self, connection, workspace, attempt_id, *, lock=False):
        return _one(self._store.x(connection, f"select {', '.join(_ATTEMPT)} from {_ATTEMPTS} "
                                  "where workspace_id=? and attempt_id=?" + (" for update" if lock else ""),
                                  (workspace, attempt_id)), _ATTEMPT)

    def reserve(self, connection, request, job, manifest, now):
        binding = _binding(request, job)
        # This request and job are already locked by the runner. A newer claim fences older writers.
        current = _one(self._store.x(connection, f"select attempt_id, claim_token, claim_generation from {_ATTEMPTS} "
                                    "where workspace_id=? and request_id=? and basis_revision=? "
                                    "and committed_at is null and abandoned_at is null for update",
                                    (request.workspace_id, request.request_id, request.basis_revision)),
                       ("attempt_id", "claim_token", "claim_generation"))
        if current is not None:
            if (current["claim_token"], current["claim_generation"]) == (job.lease_token, job.attempts):
                raise ServiceError("STATE_CONFLICT")
            self.abandon(connection, request.workspace_id, current["attempt_id"], now)
        attempt = ResultAttempt(request.workspace_id, secrets.token_hex(16), _formats(job), now,
                                min(job.lease_expires_at, request.expires_at))
        source_id, versions = _source(manifest)
        values = {**binding, "attempt_id": attempt.attempt_id, "claim_token": job.lease_token,
                  "source_attempt_id": source_id, "source_versions": versions, "backend_id": self._backend_id,
                  "staged_at": now, "lease_until": attempt.lease_until}
        self._store.x(connection, f"insert into {_ATTEMPTS} ({', '.join(values)}) "
                      f"values ({', '.join('?' for _ in values)})", values.values())
        return attempt

    def check_staged(self, connection, attempt, request, job, manifest, now):
        row = self._attempt(connection, attempt.workspace_id, attempt.attempt_id, lock=True)
        if (row is None or row["committed_at"] is not None or row["abandoned_at"] is not None
                or row["backend_id"] != self._backend_id or row["claim_token"] != job.lease_token
                or row["staged_at"] != attempt.staged_at or row["lease_until"] != attempt.lease_until
                or now >= row["lease_until"] or any(row[name] != value for name, value in _binding(request, job).items())
                or (row["source_attempt_id"], row["source_versions"]) != _source(manifest)):
            raise ServiceError("STATE_CONFLICT")

    def abandon(self, connection, workspace, attempt_id, now):
        self._store.x(connection, f"update {_ATTEMPTS} set abandoned_at=? where workspace_id=? and attempt_id=? "
                      "and committed_at is null and abandoned_at is null", (now, workspace, attempt_id))

    def stage(self, attempt, batch, fence):
        from webapp.server import MAX_QUOTE_ARTIFACT_BYTES

        if set(batch.files) != set(attempt.formats) or any(
                type(data) is not bytes or not 0 < len(data) <= MAX_QUOTE_ARTIFACT_BYTES
                for data in batch.files.values()):
            raise ServiceError("CAPACITY_UNAVAILABLE")
        files = tuple(_metadata(attempt.workspace_id, kind, secrets.token_hex(16), len(batch.files[kind]),
                                artifact_checksum(batch.files[kind]), attempt.staged_at) for kind in attempt.formats)

        def register(connection):
            fence(connection)
            self._store.x(connection, f"update {_ATTEMPTS} set render_provenance=? "
                          "where workspace_id=? and attempt_id=?",
                          (_dump(batch.provenance), attempt.workspace_id, attempt.attempt_id))
            for item in files:
                self._store.x(connection, f"insert into {_FILES} ({', '.join(_FILE[:-1])}) values (?,?,?,?,?,?,?,?,?)",
                              (attempt.workspace_id, attempt.attempt_id, item.artifact_kind, item.owner_id,
                               item.filename, item.content_type, item.size_bytes, item.checksum_sha256, item.storage_key))

        def advance(connection, item, previous, next_state):
            fence(connection)
            cursor = self._store.x(connection, f"update {_FILES} set write_state=? where workspace_id=? "
                                   "and attempt_id=? and kind=? and version_id=? and write_state=?",
                                   (next_state, attempt.workspace_id, attempt.attempt_id, item.artifact_kind,
                                    item.owner_id, previous))
            if cursor.rowcount != 1:
                raise ServiceError("STATE_CONFLICT")

        self._tx.run(register)
        for item in files:
            self._tx.run(lambda connection: advance(connection, item, "reserved", "writing"))
            self._before_io(attempt)
            try:
                stored = self._backend.store_artifact(
                    workspace_id=item.workspace_id, owner_type=OWNER_TYPE, owner_id=item.owner_id,
                    artifact_kind=item.artifact_kind, filename=item.filename, content_type=item.content_type,
                    content=batch.files[item.artifact_kind],
                )
                if replace(stored, created_at=item.created_at, updated_at=item.updated_at) != item:
                    raise ObjectStorageIntegrityError("Result write returned unexpected metadata.")
            except ObjectStorageContractError:
                # A failed acknowledgement may be followed by a PUT landing. Leave 'writing'.
                raise ServiceError("CAPACITY_UNAVAILABLE") from None
            self._tx.run(fence)
            self._before_io(attempt)
            try:
                self.verify(item)
            except ServiceError:
                raise ServiceError("CAPACITY_UNAVAILABLE") from None
            self._tx.run(lambda connection: advance(connection, item, "writing", "verified"))
        return files

    def _before_io(self, attempt):
        if int(self._clock()) >= attempt.lease_until:
            raise ServiceError("STATE_CONFLICT")

    def verify(self, item):
        try:
            data = self._backend.retrieve_private_artifact(item, workspace_id=item.workspace_id)
        except ObjectStorageNotFoundError:
            raise ServiceError("NOT_FOUND") from None
        except ObjectStorageContractError:
            raise ServiceError("CAPACITY_UNAVAILABLE") from None
        if type(data) is not bytes or len(data) != item.size_bytes or artifact_checksum(data) != item.checksum_sha256:
            raise ServiceError("CAPACITY_UNAVAILABLE")

    def _verified_files(self, connection, workspace, attempt, formats, staged_at):
        rows = self._store.x(connection, f"select {', '.join(_FILE)} from {_FILES} where workspace_id=? and attempt_id=?",
                             (workspace, attempt)).fetchall()
        files = {}
        for row in rows:
            values = _row(row, _FILE)
            if values["write_state"] != "verified":
                raise ServiceError("CAPACITY_UNAVAILABLE")
            files[values["kind"]] = _file_metadata(values, staged_at)
        if set(files) != set(formats):
            raise ServiceError("CAPACITY_UNAVAILABLE")
        return tuple(files[kind] for kind in formats)

    def publish(self, connection, attempt, files, now):
        verified = self._verified_files(connection, attempt.workspace_id, attempt.attempt_id,
                                        attempt.formats, attempt.staged_at)
        if verified != files:
            raise ServiceError("STATE_CONFLICT")
        now = max(now, int(self._clock()))
        cursor = self._store.x(connection, f"update {_ATTEMPTS} set committed_at=? "
                               "where workspace_id=? and attempt_id=? and abandoned_at is null "
                               "and committed_at is null and lease_until>?",
                               (now, attempt.workspace_id, attempt.attempt_id, now))
        if cursor.rowcount != 1:
            raise ServiceError("STATE_CONFLICT")
        return {"result_attempt": attempt.attempt_id}, now

    def committed(self, connection, attempt, job_id):
        row = self._attempt(connection, attempt.workspace_id, attempt.attempt_id)
        if row is None or row["job_id"] != job_id or row["committed_at"] is None:
            return False
        job = self._store.job(connection, attempt.workspace_id, job_id)
        if (job is None or job.request_id != row["request_id"] or job.basis_revision != row["basis_revision"]
                or job.state != "completed" or job.active):
            raise ServiceError("CAPACITY_UNAVAILABLE")
        return True

    def current(self, connection, request):
        marker = request.json("result_json")
        attempt_id = marker.get("result_attempt") if isinstance(marker, dict) else None
        if request.state != "completed" or type(attempt_id) is not str:
            raise ServiceError("RESULT_NOT_READY")
        attempt = self._attempt(connection, request.workspace_id, attempt_id)
        if (attempt is None or attempt["request_id"] != request.request_id
                or attempt["committed_at"] is None or attempt["abandoned_at"] is not None):
            raise ServiceError("RESULT_NOT_READY")
        job = self._store.job(connection, request.workspace_id, attempt["job_id"])
        try:
            binding = _binding(request, job)
        except ServiceError:
            raise ServiceError("RESULT_NOT_READY") from None
        designs = request.json("inputs_json")["designs"]
        if (job.state != "completed" or job.active
                or any(attempt[key] != value for key, value in binding.items())
                or attempt["source_versions"] != _dump([design.get("version") for design in designs])):
            raise ServiceError("RESULT_NOT_READY")
        if attempt["backend_id"] != self._backend_id:
            raise ServiceError("CAPACITY_UNAVAILABLE")
        files = self._verified_files(connection, request.workspace_id, attempt_id,
                                     _formats(job), attempt["staged_at"])
        return PublishedResult(attempt_id, files, request.expires_at)


class PrivateResultCleanup:
    """Maintenance-only deletion of the result files nobody can read again, one exact file at a time:
    those of a batch that was never published, and published ones of a request past its result deadline
    with no job left to run. `webapp/quote_api_cleanup.py` runs it for an operator.

    writer_quiescent(item): True once a PUT whose answer was lost can no longer land; without it such
    a file stays pending."""

    def __init__(self, *, connections, dialect, backend: ResultMaintenanceBackend, backend_id: str,
                 writer_quiescent=None, clock=time.time):
        if not backend_id:
            raise ValueError("Missing private result backend identity")
        self._tx = _Transactions(connections, dialect, role="sqag_maintenance")
        self._store = _Store(dialect)
        self._backend = backend
        self._backend_id = backend_id
        self._writer_quiescent = writer_quiescent
        self._clock = clock

    def _attempt(self, connection, workspace, attempt_id):
        attempt = _one(self._store.x(connection, f"select {', '.join(_ATTEMPT)} from {_ATTEMPTS} "
                                      "where workspace_id=? and attempt_id=? for update",
                                      (workspace, attempt_id)), _ATTEMPT)
        if attempt is None or attempt["backend_id"] != self._backend_id:
            raise ServiceError("NOT_FOUND")
        return attempt

    def _target(self, connection, workspace, attempt_id, version):
        attempt = self._attempt(connection, workspace, attempt_id)
        file = _one(self._store.x(connection, f"select {', '.join(_FILE)} from {_FILES} "
                                   "where workspace_id=? and attempt_id=? and version_id=?",
                                   (workspace, attempt_id, version)), _FILE)
        if file is None:
            raise ServiceError("NOT_FOUND")
        decision = _one(self._store.x(connection, f"select {', '.join(_DECISION)} from {_CLEANUP} "
                                       "where version_id=?", (version,)), _DECISION)
        return attempt, file, decision

    def _in_use(self, connection, attempt) -> str | None:
        """Why the batch's files must stay: a caller may fetch them, or a job is storing them."""
        now = int(self._clock())
        if attempt["committed_at"] is not None:
            released = self._store.files_released(connection, attempt["workspace_id"], attempt["request_id"],
                                                  "expires_at", now)
            return None if released else "committed"
        return "staging" if attempt["abandoned_at"] is None and now < attempt["lease_until"] else None

    def set_hold(self, workspace, attempt_id, version, *, held: bool):
        if type(held) is not bool:
            raise ValueError("A hold decision is required")

        def apply(connection):
            _, _, decision = self._target(connection, workspace, attempt_id, version)
            if decision is not None and decision["phase"] == "reconciled":
                return "reconciled"
            state = "held" if held else "clear"
            self._store.x(connection, f"insert into {_CLEANUP} (version_id, hold_state) values (?,?) "
                          "on conflict (version_id) do update set hold_state=excluded.hold_state", (version, state))
            return "pending" if decision is not None and decision["phase"] == "deleting" else state

        return self._tx.run(apply)

    def state(self, workspace, attempt_id, version) -> str:
        """What reconcile would find, changing nothing: committed or staging (in use), held, pending
        (an unconfirmed write or delete), reconciled, or removable."""
        def read(connection):
            attempt, file, decision = self._target(connection, workspace, attempt_id, version)
            if decision is not None and decision["phase"] == "reconciled":
                return "reconciled"
            in_use = self._in_use(connection, attempt)
            if in_use is not None:
                return in_use
            if decision is not None and decision["hold_state"] == "held":
                return "held"
            if decision is not None and decision["phase"] == "deleting":
                return "pending"
            if file["write_state"] == "writing" and not (decision is not None and decision["writer_quiesced"]):
                return "removable" if self._quiescent(_file_metadata(file, attempt["staged_at"])) else "pending"
            return "removable"

        return self._tx.run(read)

    def _quiescent(self, item) -> bool:
        if self._writer_quiescent is None:
            return False
        try:
            return self._writer_quiescent(item) is True
        except (TimeoutError, ObjectStorageContractError):
            return False

    def _claim(self, connection, workspace, attempt_id, version, undecided_is_clear, retry_unconfirmed):
        attempt, file, decision = self._target(connection, workspace, attempt_id, version)
        if decision is not None and decision["phase"] == "reconciled":
            return "reconciled"
        in_use = self._in_use(connection, attempt)
        if in_use is not None:
            return in_use
        if attempt["committed_at"] is None and attempt["abandoned_at"] is None:
            self._store.x(connection, f"update {_ATTEMPTS} set abandoned_at=? where workspace_id=? and attempt_id=?",
                          (int(self._clock()), workspace, attempt_id))
        if decision is None:
            if not undecided_is_clear:
                return "unknown_hold"
            self._store.x(connection, f"insert into {_CLEANUP} (version_id, hold_state) values (?,'clear')", (version,))
            decision = {"hold_state": "clear", "phase": "idle", "delete_token": None, "writer_quiesced": 0}
        phase = decision["phase"]
        if phase != "deleting" and decision["hold_state"] != "clear":
            return "held"
        item = _file_metadata(file, attempt["staged_at"])
        if file["write_state"] == "writing" and not decision["writer_quiesced"]:
            return item, "writer_unknown", None
        if phase == "deleting" and not (retry_unconfirmed and decision["hold_state"] == "clear"):
            return item, phase, decision["delete_token"]
        token = secrets.token_hex(16)
        self._store.x(connection, f"update {_CLEANUP} set phase='claimed', delete_token=? where version_id=?",
                      (token, version))
        return item, "claimed", token

    def reconcile(self, workspace, attempt_id, version, *, undecided_is_clear=False, retry_unconfirmed=False):
        """Delete one file when nothing needs it, and report where it stands.

        undecided_is_clear: a file nobody decided to hold may go; without it, it answers unknown_hold.
        retry_unconfirmed: send a delete again whose answer was lost. Keys are never reused, so the
        second delete can reach nothing but the same file."""
        def claim(connection):
            return self._claim(connection, workspace, attempt_id, version, undecided_is_clear, retry_unconfirmed)

        claimed = self._tx.run(claim)
        if isinstance(claimed, str):
            return claimed
        item, phase, token = claimed
        if phase == "writer_unknown":
            if not self._quiescent(item):
                return "pending"

            def record_quiescence(connection):
                attempt, file, decision = self._target(connection, workspace, attempt_id, version)
                if (self._in_use(connection, attempt) is not None
                        or _file_metadata(file, attempt["staged_at"]) != item or decision is None):
                    return "pending"
                self._store.x(connection, f"update {_CLEANUP} set writer_quiesced=1 where version_id=?", (version,))
                return claim(connection)

            claimed = self._tx.run(record_quiescence)
            if isinstance(claimed, str):
                return claimed
            item, phase, token = claimed

        def move(connection, next_phase):
            attempt, file, decision = self._target(connection, workspace, attempt_id, version)
            if decision is not None and decision["phase"] == "reconciled":
                return "reconciled"
            if (self._in_use(connection, attempt) is not None
                    or _file_metadata(file, attempt["staged_at"]) != item
                    or decision is None or decision["phase"] != phase or decision["delete_token"] != token
                    or (file["write_state"] == "writing" and not decision["writer_quiesced"])):
                return "pending"
            if phase == "claimed" and decision["hold_state"] != "clear":
                return "held"
            self._store.x(connection, f"update {_CLEANUP} set phase=?, delete_token=? where version_id=?",
                          (next_phase, token if next_phase == "deleting" else None, version))
            return next_phase

        try:
            exists = self._backend.private_result_exists(item, workspace_id=workspace)
        except ObjectStorageContractError:
            return "pending"
        if exists is False:
            return self._tx.run(lambda connection: move(connection, "reconciled"))
        if exists is not True or phase == "deleting":
            return "pending"
        outcome = self._tx.run(lambda connection: move(connection, "deleting"))
        if outcome != "deleting":
            return outcome
        phase = "deleting"
        try:
            self._backend.delete_private_result(item, workspace_id=workspace)
            absent = self._backend.private_result_exists(item, workspace_id=workspace) is False
        except ObjectStorageContractError:
            return "pending"
        return self._tx.run(lambda connection: move(connection, "reconciled")) if absent else "pending"
