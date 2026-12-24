"""What the Quotation API keeps past its time, and the deletes that end it (#306 E5).

`scripts/clean_up_quote_api.py` runs this for an operator; nothing in the web process imports it. It
works as sqag_maintenance with the grants of migration 020, reads ids, states and times only, and
never touches a staff table, a staff file or a quote.

- RecordRetention: service events and provider send records older than RECORD_DAYS. A send record
  stays while it is `reserved` or its job may still run, because the runner decides from it whether a
  paid call was already made. Migration 021's guard refuses any other delete in the database itself.
- StoredFileCleanup: uploads and result files no request can read again (PrivateUploadCleanup and
  PrivateResultCleanup decide, one exact file at a time). A held file stays.
- WorkFolderCleanup: the work folder a killed render left on this computer, once its job's lease is
  past. An entry that is not a known render folder stays and is counted as unknown.

Every part lists by default and deletes only with apply=True. Reports hold counts and sizes only.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import time
from typing import Any, Callable

from webapp.quote_api_composition import storage_backend_id
from webapp.quote_results import PrivateResultCleanup
from webapp.quote_service import FILE_GRACE_SECONDS, LEASE_SECONDS, PostgresDialect, ServiceError, _Store, _Transactions, _row
from webapp.quote_steps import PrivateRenderScratch
from webapp.quote_uploads import PrivateUploadCleanup

RECORD_DAYS = 90
# How long after its lease a file write whose answer was lost may still land.
LOST_WRITE_SECONDS = 86400
BATCH = 500
PARTS = ("records", "files", "work-folders")


class CleanupRefused(RuntimeError):
    """The clean-up cannot start here. `reason` is a fixed code for the operator."""

    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(reason)


class RecordRetention:
    """Service events and provider send records past RECORD_DAYS, by this computer's clock or the
    database's, whichever is earlier: the guard of migration 021 goes by the database's, and one refused
    row would end the whole batch."""

    _OLD_EVENTS = "from public.sqag_quote_api_events where occurred_at < ?"
    _OLD_SENDS = ("from public.sqag_quote_api_spend_attempts s join public.sqag_quote_jobs j "
                  "on j.workspace_id=s.workspace_id and j.job_id=s.job_id where s.reserved_at < ?")
    _FINISHED = " and s.state <> 'reserved' and j.state in ('completed','failed')"

    def __init__(self, *, connections, dialect, clock: Callable[[], float] = time.time):
        self._tx = _Transactions(connections, dialect, role="sqag_maintenance")
        self._store = _Store(dialect)
        self._dialect = dialect
        self._clock = clock

    def run(self, *, apply: bool) -> dict[str, dict[str, int]]:
        cutoff = min(int(self._clock()), self._tx.run(self._dialect.now)) - RECORD_DAYS * 86400

        def count(sql):
            return self._tx.run(lambda connection: int(_row(
                self._store.x(connection, "select count(*) as n " + sql, (cutoff,)).fetchone(), ("n",))["n"]))

        events, sends = count(self._OLD_EVENTS), count(self._OLD_SENDS + self._FINISHED)
        kept = count(self._OLD_SENDS) - sends
        if apply:
            events = self._delete("delete from public.sqag_quote_api_events where event_id in "
                                  f"(select event_id {self._OLD_EVENTS} order by occurred_at, event_id limit ?)", cutoff)
            sends = self._delete("delete from public.sqag_quote_api_spend_attempts "
                                 "where (workspace_id, job_id, ordinal) in (select s.workspace_id, s.job_id, s.ordinal "
                                 f"{self._OLD_SENDS}{self._FINISHED} "
                                 "order by s.reserved_at, s.workspace_id, s.job_id, s.ordinal limit ?)", cutoff)
        done = "removed" if apply else "removable"
        return {"events": {done: events}, "send_records": {done: sends, "job_unfinished": kept}}

    def _delete(self, sql, cutoff) -> int:
        total = 0
        while True:
            removed = self._tx.run(lambda connection: self._store.x(connection, sql, (cutoff, BATCH)).rowcount)
            total += removed
            if removed < BATCH:
                return total


@dataclass(frozen=True)
class _FileKind:
    """One kind of private file: its owner, and the fixed names of its tables."""
    name: str
    cleanup: Any
    attempts: str
    files: str
    decisions: str
    request_column: str


class StoredFileCleanup:
    """Every stored upload and result file that is not removed yet, one at a time."""

    def __init__(self, *, connections, dialect, backend, backend_id: str, clock: Callable[[], float] = time.time):
        config = {"connections": connections, "dialect": dialect, "backend": backend, "backend_id": backend_id,
                  "clock": clock, "writer_quiescent": self._writer_done}
        self._tx = _Transactions(connections, dialect, role="sqag_maintenance")
        self._store = _Store(dialect)
        self._backend_id = backend_id
        self._clock = clock
        self._kinds = (
            _FileKind("uploads", PrivateUploadCleanup(**config), "public.sqag_quote_upload_attempts",
                      "public.sqag_quote_upload_files", "public.sqag_quote_upload_cleanup", "candidate_request_id"),
            _FileKind("results", PrivateResultCleanup(**config), "public.sqag_quote_result_attempts",
                      "public.sqag_quote_result_files", "public.sqag_quote_result_cleanup", "request_id"))

    def _writer_done(self, item) -> bool:
        # A staging or job lease never ends later than LEASE_SECONDS after the write was reserved.
        return self._clock() >= int(item.created_at) + LEASE_SECONDS + LOST_WRITE_SECONDS

    def run(self, *, apply: bool, retry_unconfirmed: bool = False) -> dict[str, dict[str, dict[str, int]]]:
        report = {}
        for kind in self._kinds:
            tally: dict[str, dict[str, int]] = {}
            for target, size in self._remaining(kind):
                try:
                    if apply:
                        state = kind.cleanup.reconcile(*target, undecided_is_clear=True,
                                                       retry_unconfirmed=retry_unconfirmed)
                    else:
                        state = kind.cleanup.state(*target)
                except ServiceError:
                    state = "failed"  # One row the owner refuses must not keep the others.
                entry = tally.setdefault(self._word(state), {"files": 0, "bytes": 0})
                entry["files"] += 1
                entry["bytes"] += size
            elsewhere = self._elsewhere(kind)
            if elsewhere:
                tally["other_storage"] = elsewhere
            report[kind.name] = tally
        return report

    @staticmethod
    def _word(state: str) -> str:
        return {"committed": "in_use", "staging": "in_use", "pending": "unconfirmed", "reconciled": "removed"}.get(
            state, state)

    def _query(self, sql, params, columns):
        rows = self._tx.run(lambda connection: self._store.x(connection, sql, params).fetchall())
        return [_row(row, columns) for row in rows]

    def _remaining(self, kind):
        """Files with no confirmed removal, by version id, so one that stays never holds back the rest."""
        after = ""
        while True:
            rows = self._query(
                f"select f.workspace_id, f.attempt_id, f.version_id, f.size_bytes from {kind.files} f "
                f"join {kind.attempts} a on a.workspace_id=f.workspace_id and a.attempt_id=f.attempt_id "
                f"left join {kind.decisions} d on d.version_id=f.version_id "
                "where a.backend_id=? and f.version_id > ? and (d.phase is null or d.phase <> 'reconciled') "
                "order by f.version_id limit ?", (self._backend_id, after, BATCH),
                ("workspace_id", "attempt_id", "version_id", "size_bytes"))
            for row in rows:
                yield (row["workspace_id"], row["attempt_id"], row["version_id"]), row["size_bytes"]
            if len(rows) < BATCH:
                return
            after = rows[-1]["version_id"]

    def _elsewhere(self, kind):
        row, = self._query(
            f"select count(*) as files, coalesce(sum(f.size_bytes), 0) as bytes from {kind.files} f "
            f"join {kind.attempts} a on a.workspace_id=f.workspace_id and a.attempt_id=f.attempt_id "
            f"left join {kind.decisions} d on d.version_id=f.version_id "
            "where a.backend_id <> ? and (d.phase is null or d.phase <> 'reconciled')", (self._backend_id,),
            ("files", "bytes"))
        return {name: int(value) for name, value in row.items()} if row["files"] else None

    def set_hold(self, workspace_id: str, request_id: str, *, held: bool) -> dict[str, dict[str, int]]:
        """Hold, or release, every file of one request. `unconfirmed`: its delete was already sent."""
        report = {}
        for kind in self._kinds:
            tally: dict[str, int] = {}
            for row in self._query(
                    f"select f.workspace_id, f.attempt_id, f.version_id from {kind.files} f "
                    f"join {kind.attempts} a on a.workspace_id=f.workspace_id and a.attempt_id=f.attempt_id "
                    f"where a.workspace_id=? and a.{kind.request_column}=? and a.backend_id=? order by f.version_id",
                    (workspace_id, request_id, self._backend_id), ("workspace_id", "attempt_id", "version_id")):
                state = self._word(kind.cleanup.set_hold(*row.values(), held=held))
                tally[state] = tally.get(state, 0) + 1
            report[kind.name] = tally
        if not any(report.values()):
            raise CleanupRefused("request_has_no_stored_files")
        return report


class WorkFolderCleanup:
    """Render folders left on this computer by a job whose process was killed."""

    def __init__(self, *, connections, dialect, scratch: PrivateRenderScratch, clock: Callable[[], float] = time.time):
        self._tx = _Transactions(connections, dialect, role="sqag_maintenance")
        self._store = _Store(dialect)
        self._scratch = scratch
        self._clock = clock

    def run(self, *, apply: bool) -> dict[str, int]:
        tally: dict[str, int] = {}
        for attempt_id, identity in self._scratch.leftovers():
            state = "unknown" if attempt_id is None else self._state(attempt_id)
            if apply and state == "removable":
                # The folder must still be the one this decision was made about.
                removed = self._scratch.reconcile(attempt_id, identity=identity,
                                                  disposition=lambda found, _: self._state(found) == "removable")
                state = "removed" if removed == "reconciled" else "failed"
            tally[state] = tally.get(state, 0) + 1
        return tally

    def _state(self, attempt_id) -> str:
        def read(connection):
            leases = self._store.x(connection, "select lease_until from public.sqag_quote_result_attempts "
                                   "where attempt_id=?", (attempt_id,)).fetchall()
            if len(leases) != 1:
                return "unknown"
            if self._clock() < _row(leases[0], ("lease_until",))["lease_until"] + FILE_GRACE_SECONDS:
                return "in_use"
            held = self._store.x(connection, "select f.version_id from public.sqag_quote_result_files f "
                                 "join public.sqag_quote_result_cleanup d on d.version_id=f.version_id "
                                 "where f.attempt_id=? and d.hold_state='held'", (attempt_id,)).fetchall()
            return "held" if held else "removable"

        return self._tx.run(read)


class QuoteApiCleanup:
    """The clean-up of one database, storage bucket and work root."""

    def __init__(self, *, connections, dialect, backend, backend_id: str, work_root,
                 clock: Callable[[], float] = time.time):
        shared = {"connections": connections, "dialect": dialect, "clock": clock}
        if not _Transactions(connections, dialect, role="sqag_maintenance").run(dialect.cleanup_granted):
            raise CleanupRefused("migration_020_not_applied")
        self.files = StoredFileCleanup(**shared, backend=backend, backend_id=backend_id)
        self._records = RecordRetention(**shared)
        self._folders = WorkFolderCleanup(**shared, scratch=PrivateRenderScratch(work_root))

    @classmethod
    def from_server(cls, server) -> "QuoteApiCleanup":
        """Over the process's own settings, as sqag_maintenance. Raises CleanupRefused."""
        url = server.configured_maintenance_database_url()
        if not url:
            raise CleanupRefused("maintenance_database_url_absent")
        if not server.postgres_database_url_is_supported(url):
            raise CleanupRefused("maintenance_database_url_requires_postgres")

        @contextmanager
        def connections():
            with server.postgres_storage_connection(
                    url, expected_role=server.SQAG_MAINTENANCE_DATABASE_ROLE) as connection:
                try:
                    yield connection
                    connection.commit()
                except BaseException:
                    connection.rollback()
                    raise

        try:
            backend = server.configured_object_storage_backend(private_deletes=True)
        except server.ObjectStorageConfigurationError:
            raise CleanupRefused("object_storage_not_configured") from None
        return cls(connections=connections, dialect=PostgresDialect(), backend=backend,
                   backend_id=storage_backend_id(server), work_root=server.configured_tmp_root())

    def run(self, parts=PARTS, *, apply: bool = False, retry_unconfirmed: bool = False) -> dict[str, Any]:
        report: dict[str, Any] = {}
        if "records" in parts:
            report["records"] = self._records.run(apply=apply)
        if "files" in parts:
            report["files"] = self.files.run(apply=apply, retry_unconfirmed=retry_unconfirmed)
        if "work-folders" in parts:
            report["work_folders"] = self._folders.run(apply=apply)
        return report

    @staticmethod
    def incomplete(report: dict[str, Any]) -> bool:
        """An applied run left something it should have removed: run it again later."""
        stuck = ("unconfirmed", "failed")
        return (any(state in tally for tally in report.get("files", {}).values() for state in stuck)
                or any(state in report.get("work_folders", {}) for state in stuck))
