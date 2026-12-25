"""The stored facts of many quotes, or of one, in a fixed number of database questions (#429).

This module reads rows and hands them over. It decides nothing: the storage's own rules judge every row it
returns (state, session, job, digests, who may see it), and `QuoteReadRules` are those rules for one stored
text at a time. One `StoredQuoteReads` belongs to one answer and is thrown away with it. What it keeps between
requests are results in `ContentFacts`, used only when the database reports, in this request, the fingerprint
of the text each was made from.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any

from webapp.content_facts import MISSING, ContentFacts

QUOTE_TEXTS_AT_ONCE = 50
EVIDENCE_RUNS_AT_ONCE = 8
FILES_AT_ONCE = 8
# Bytes of files held at once, the one in use included. Eight PDFs of up to 2 MB each still come side by side. A larger
# file is held alone, as every file was before files were read ahead, so a list holds at most this much more than then.
FILES_AHEAD_BYTES = 16 * 1024 * 1024
IDS_PER_QUESTION = 5000
SQLITE_TEXT_FINGERPRINT = "sqag_text_sha256"
OBJECT_FILE_COLUMNS = (
    "artifact_id, workspace_id, owner_type, owner_id, platform_user_id, session_id, job_id, artifact_kind, filename, "
    "content_type, size_bytes, checksum_sha256, object_provider_type, object_key_ref, status, retention_status, "
    "created_at, updated_at, deleted_at"
)
NOT_READ = object()  # this answer never asked for the row: the caller reads it itself


def text_fingerprint(text: Any) -> str | None:
    """SHA-256 of a stored text's UTF-8 bytes, as `text_fingerprint_sql` has the database work it out."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest() if isinstance(text, str) else None


def text_fingerprint_sql(database_family: str, column: str) -> str:
    if database_family == "postgres_compatible":
        # Every function by its schema: these connections look in "public" first.
        return f"pg_catalog.encode(pg_catalog.sha256(pg_catalog.convert_to({column}, 'UTF8')), 'hex')"
    return f"{SQLITE_TEXT_FINGERPRINT}({column})"


class ReadOnlyViolation(RuntimeError):
    """Code asked a read-only block for something other than a plain select."""


class ReadOnlyConnection:
    """A connection that runs plain selects only: no change, row lock, lock function or transaction control."""

    _SELECT = re.compile(r"\s*select\b", re.IGNORECASE)
    _REFUSED = re.compile(
        r";|\bfor\s+(?:no\s+key\s+)?(?:update|share)\b|\bfor\s+key\s+share\b|\binto\b|"
        r"\b(?:pg_(?:try_)?advisory\w*|set_config|nextval|setval)\b", re.IGNORECASE)

    def __init__(self, connection: Any) -> None:
        self._connection = connection

    def execute(self, sql: str, params: tuple[Any, ...] | list[Any] = ()) -> Any:
        if not self._SELECT.match(sql) or self._REFUSED.search(sql):
            raise ReadOnlyViolation("A read-only database block runs plain selects only.")
        return self._connection.execute(sql, params)


@dataclass(frozen=True)
class QuoteReadRules:
    """The storage's rules for one stored text. Each reads that text, the workspace and the record id, nothing else."""

    # (row's session id, quote text, draft files text) -> (facts or None, whether they may be kept)
    quote: Callable[[str, Any, Any], tuple[dict[str, Any] | None, bool]]
    # (version text) -> the text with only what the version rules read
    version: Callable[[Any], str]
    # (evidence rows, run id, job id) -> the profile authority the run recorded, or {}
    profile: Callable[[list[Any], str, Any], dict[str, Any]]
    # (price list text, reference id) -> its digest; raises when the text cannot be used
    price_list: Callable[[Any, str], str]


@dataclass(frozen=True)
class PublicationWanted:
    session_id: str
    run_id: str
    price_list_id: str


def _groups(values: Iterable[str], size: int) -> Iterator[tuple[str, ...]]:
    ordered = tuple(dict.fromkeys(values))
    for start in range(0, len(ordered), size):
        yield ordered[start:start + size]


def _marks(values: tuple[str, ...]) -> str:
    return ", ".join("?" for _ in values)


class StoredQuoteReads:
    def __init__(self, *, workspace_id: str, database_family: str, read_block: Callable[[], Any],
                 memory: ContentFacts, rules: QuoteReadRules, older_files: bool) -> None:
        self._workspace_id = workspace_id
        self._family = database_family
        self._read_block = read_block
        self._memory = memory
        self._deletions_seen = memory.deletions  # before any text is read
        self._rules = rules
        self._older_files = older_files  # quotes published before version records keep their files under the quote
        self._versions: dict[str, dict[str, Any] | None] = {}
        self._runs: dict[str, Any] = {}
        self._profiles: dict[str, dict[str, Any]] = {}
        self._files: dict[tuple[str, str, str], Any] = {}
        self._file_owners: set[tuple[str, str]] = set()
        self._price_lists: dict[str, Any] = {}

    # --- every quote of the workspace ---

    def quotes(self) -> list[dict[str, Any]]:
        """Each quote's facts. A text this process has worked out before does not leave the database."""
        fingerprints = ", ".join(
            f"{text_fingerprint_sql(self._family, column)} as {column}_sha256" for column in ("metadata_json", "draft_files_json"))
        found: dict[str, Any] = {}
        with self._read_block() as connection:
            rows = connection.execute(
                f"select session_id, {fingerprints} from sqag_quote_sessions where workspace_id = ?", (self._workspace_id,),
            ).fetchall()
            for row in rows:
                found[row["session_id"]] = self._memory.get(
                    "quote", self._workspace_id, row["session_id"],
                    self._quote_fingerprint(row["metadata_json_sha256"], row["draft_files_json_sha256"]))
            for ids in _groups((key for key, facts in found.items() if facts is MISSING), QUOTE_TEXTS_AT_ONCE):
                for row in connection.execute(
                    "select session_id, metadata_json, draft_files_json from sqag_quote_sessions "
                    f"where workspace_id = ? and session_id in ({_marks(ids)})", (self._workspace_id, *ids),
                ).fetchall():
                    found[row["session_id"]] = self._quote_facts(row)
        return [facts for facts in found.values() if isinstance(facts, dict)]

    @staticmethod
    def _quote_fingerprint(metadata: str | None, draft_files: str | None) -> str:
        return f"{metadata}:{draft_files}" if metadata else ""

    def _quote_facts(self, row: Any) -> dict[str, Any] | None:
        facts, may_keep = self._rules.quote(row["session_id"], row["metadata_json"], row["draft_files_json"])
        if may_keep:
            # Under the fingerprint of the text that came, not of the one asked about: it may have changed since.
            self._memory.keep("quote", self._workspace_id, row["session_id"], self._quote_fingerprint(
                text_fingerprint(row["metadata_json"]), text_fingerprint(row["draft_files_json"])), facts,
                quote_id=row["session_id"], deletions_seen=self._deletions_seen)
        return facts

    # --- the published files of the quotes that name some ---

    def read_publications(self, wanted: Iterable[PublicationWanted]) -> None:
        wanted = [item for item in wanted if item.run_id not in self._versions]
        if not wanted:
            return
        runs = tuple(dict.fromkeys(item.run_id for item in wanted))
        with self._read_block() as connection:
            self._read_versions(connection, runs)
            versioned = tuple(run_id for run_id in runs if self._versions[run_id] is not None)
            self._read_runs(connection, versioned)
            self._read_profiles(connection, versioned)
            self._read_files(connection, self._owners(wanted))
            self._read_price_lists(connection, (item.price_list_id for item in wanted))

    def version_row(self, run_id: str) -> Any:
        return self._versions.get(run_id, NOT_READ)

    def run_row(self, run_id: str) -> Any:
        return self._runs.get(run_id, NOT_READ)

    def profile_authority(self, run_id: str) -> Any:
        return self._profiles.get(run_id, NOT_READ)

    def file_row(self, owner_type: str, owner_id: str, kind: str) -> Any:
        if (owner_type, owner_id) not in self._file_owners:
            return NOT_READ
        return self._files.get((owner_type, owner_id, kind))

    def price_list_digest(self, reference_id: str) -> Any:
        """Its digest, None when it is gone, NOT_READ when it was not asked for or its text cannot be used."""
        return self._price_lists.get(reference_id, NOT_READ)

    def read_files_again(self, owners: Iterable[tuple[str, str]]) -> None:
        """The same rows as they are now, for the check after a file's bytes arrived."""
        with self._read_block() as connection:
            self._read_files(connection, owners)

    def _read_versions(self, connection: Any, runs: tuple[str, ...]) -> None:
        self._versions.update(dict.fromkeys(runs))
        unknown = []
        for ids in _groups(runs, IDS_PER_QUESTION):
            for row in connection.execute(
                "select run_id, session_id, state, artifact_source, artifact_storage_mode, "
                f"{text_fingerprint_sql(self._family, 'metadata_json')} as metadata_sha256 "
                "from sqag_quote_publication_versions where workspace_id = ? "
                f"and run_id in ({_marks(ids)}) and deletion_state = ?", (self._workspace_id, *ids, "active"),
            ).fetchall():
                version = {key: row[key] for key in ("run_id", "session_id", "state", "artifact_source", "artifact_storage_mode")}
                text = self._memory.get("version", self._workspace_id, row["run_id"], row["metadata_sha256"] or "")
                if text is MISSING:
                    unknown.append(row["run_id"])
                else:
                    version["metadata_json"] = text
                self._versions[row["run_id"]] = version
        for ids in _groups(unknown, QUOTE_TEXTS_AT_ONCE):
            texts = {row["run_id"]: row["metadata_json"] for row in connection.execute(
                "select run_id, metadata_json from sqag_quote_publication_versions where workspace_id = ? "
                f"and run_id in ({_marks(ids)}) and deletion_state = ?", (self._workspace_id, *ids, "active"),
            ).fetchall()}
            for run_id in ids:
                if run_id not in texts:  # gone since the question before
                    self._versions[run_id] = None
                    continue
                self._versions[run_id]["metadata_json"] = text = self._rules.version(texts[run_id])
                self._memory.keep("version", self._workspace_id, run_id, text_fingerprint(texts[run_id]) or "", text,
                                  quote_id=self._versions[run_id]["session_id"], deletions_seen=self._deletions_seen)

    def _read_runs(self, connection: Any, runs: tuple[str, ...]) -> None:
        self._runs.update(dict.fromkeys(runs))
        for ids in _groups(runs, IDS_PER_QUESTION):
            for row in connection.execute(
                "select run_id, job_id, quote_session_id from sqag_generation_runs where workspace_id = ? "
                f"and run_id in ({_marks(ids)}) and completed_at is not null and deletion_state = 'active'",
                (self._workspace_id, *ids),
            ).fetchall():
                self._runs[row["run_id"]] = row

    def _read_profiles(self, connection: Any, runs: tuple[str, ...]) -> None:
        runs = tuple(run_id for run_id in runs if self._runs.get(run_id) is not None)
        rows: dict[str, list[Any]] = {run_id: [] for run_id in runs}
        for ids in _groups(runs, IDS_PER_QUESTION):
            for row in connection.execute(
                "select run_id, evidence_type, evidence_sha256, "
                f"{text_fingerprint_sql(self._family, 'evidence_json')} as current_sha256 "
                f"from sqag_generation_evidence where workspace_id = ? and run_id in ({_marks(ids)})",
                (self._workspace_id, *ids),
            ).fetchall():
                rows[row["run_id"]].append(row)
        unknown = []
        for run_id, evidence in rows.items():
            if not evidence or any(row["current_sha256"] is None or row["current_sha256"] != row["evidence_sha256"] for row in evidence):
                self._profiles[run_id] = {}  # a text that is no longer the recorded one proves nothing
                continue
            facts = self._memory.get("run-profile", self._workspace_id, run_id, self._evidence_fingerprint(
                run_id, ((row["evidence_type"], row["current_sha256"]) for row in evidence)))
            if facts is MISSING:
                unknown.append(run_id)
            else:
                self._profiles[run_id] = facts
        for ids in _groups(unknown, EVIDENCE_RUNS_AT_ONCE):
            texts: dict[str, list[Any]] = {run_id: [] for run_id in ids}
            for row in connection.execute(
                "select run_id, evidence_type, evidence_json, evidence_sha256 from sqag_generation_evidence "
                f"where workspace_id = ? and run_id in ({_marks(ids)})", (self._workspace_id, *ids),
            ).fetchall():
                texts[row["run_id"]].append(row)
            for run_id, evidence in texts.items():
                facts = self._rules.profile(evidence, run_id, self._runs[run_id]["job_id"])
                self._profiles[run_id] = facts
                current = [(row["evidence_type"], text_fingerprint(row["evidence_json"])) for row in evidence]
                if current and all(row["evidence_sha256"] == sha for row, (_kind, sha) in zip(evidence, current)):
                    self._memory.keep("run-profile", self._workspace_id, run_id, self._evidence_fingerprint(run_id, current), facts,
                                      quote_id=self._runs[run_id]["quote_session_id"], deletions_seen=self._deletions_seen,
                                      lasting=True)

    def _evidence_fingerprint(self, run_id: str, texts: Iterable[tuple[str, str | None]]) -> str:
        """One fingerprint for all of a run's evidence texts, with the job the rule compares them to."""
        return text_fingerprint(json.dumps([self._runs[run_id]["job_id"], sorted([kind, sha or ""] for kind, sha in texts)])) or ""

    def _owners(self, wanted: list[PublicationWanted]) -> list[tuple[str, str]]:
        owners = []
        for item in wanted:
            version = self._versions[item.run_id]
            if version is None:
                if self._older_files:
                    owners.append(("generated_quote", item.session_id))
            elif version["artifact_storage_mode"] == "object":
                owners.append(("generated_quote", item.session_id) if version["artifact_source"] == "legacy_current"
                              else ("generated_quote_version", item.run_id))
        return owners

    def _read_files(self, connection: Any, owners: Iterable[tuple[str, str]]) -> None:
        for group in _groups(owners, IDS_PER_QUESTION):
            self._file_owners.update(group)
            for owner in group:
                for kind in ("xlsx", "pdf"):
                    self._files.pop((*owner, kind), None)
            by_type: dict[str, list[str]] = {}
            for owner_type, owner_id in group:
                by_type.setdefault(owner_type, []).append(owner_id)
            places = " or ".join(f"(owner_type = ? and owner_id in ({_marks(tuple(ids))}))" for ids in by_type.values())
            named = [value for owner_type, ids in by_type.items() for value in (owner_type, *ids)]
            for row in connection.execute(
                f"select {OBJECT_FILE_COLUMNS} from sqag_object_artifacts where workspace_id = ? and ({places}) "
                "and artifact_kind in ('xlsx', 'pdf') and status = ? and retention_status = ? and deleted_at is null",
                (self._workspace_id, *named, "active", "active"),
            ).fetchall():
                self._files[(row["owner_type"], row["owner_id"], row["artifact_kind"])] = row

    def _read_price_lists(self, connection: Any, reference_ids: Iterable[str]) -> None:
        ids = tuple(dict.fromkeys(item for item in reference_ids if item and item not in self._price_lists))
        unknown = []
        for group in _groups(ids, IDS_PER_QUESTION):
            self._price_lists.update(dict.fromkeys(group))
            for row in connection.execute(
                f"select reference_id, {text_fingerprint_sql(self._family, 'payload_json')} as payload_sha256 "
                f"from sqag_pricing_references where workspace_id = ? and reference_id in ({_marks(group)})",
                (self._workspace_id, *group),
            ).fetchall():
                digest = self._memory.get("price-list", self._workspace_id, row["reference_id"], row["payload_sha256"] or "")
                self._price_lists[row["reference_id"]] = NOT_READ if digest is MISSING else digest
                if digest is MISSING:
                    unknown.append(row["reference_id"])
        for reference_id in unknown:  # one at a time: a price list can be large, and few quotes' lists differ
            row = connection.execute(
                "select payload_json from sqag_pricing_references where workspace_id = ? and reference_id = ?",
                (self._workspace_id, reference_id),
            ).fetchone()
            if row is None:
                self._price_lists[reference_id] = None
                continue
            try:
                digest = self._rules.price_list(row["payload_json"], reference_id)
            except Exception:
                continue  # NOT_READ: the storage's own read refuses it where the answer needs it, with its own error
            self._price_lists[reference_id] = digest
            self._memory.keep("price-list", self._workspace_id, reference_id, text_fingerprint(row["payload_json"]) or "", digest,
                              lasting=True)


class FilesAhead:
    """Reads files side by side while the caller takes them one by one, in order.

    At most `limit` are read at once or wait to be taken, and together with the file the caller took last they stay
    within `max_bytes` by their recorded sizes, so memory does not grow with the list. One larger than that is held
    alone: it is started when nothing else is held, and nothing beside it. A worker only reads: what a file's bytes prove is the taker's check, and a failed read fails there. Files that
    were not named are read when they are taken.
    """

    def __init__(self, read: Callable[[Any], bytes], files: Iterable[Any], *, size: Callable[[Any], int],
                 limit: int = FILES_AT_ONCE, max_bytes: int | None = None) -> None:
        self._read = read
        self._size = size
        self._limit = limit
        self._max_bytes = FILES_AHEAD_BYTES if max_bytes is None else max_bytes
        self._in_use = 0  # bytes of the file the caller took last
        self._waiting = list(dict.fromkeys(files))
        self._started: dict[Any, Future[bytes]] = {}
        self._pool: ThreadPoolExecutor | None = None

    def __enter__(self) -> "FilesAhead":
        if len(self._waiting) > 1:
            self._pool = ThreadPoolExecutor(max_workers=min(self._limit, len(self._waiting)), thread_name_prefix="sqag-files")
            self._start()
        return self

    def __exit__(self, *_error: Any) -> None:
        self._waiting.clear()
        if self._pool is not None:
            self._pool.shutdown(wait=True, cancel_futures=True)

    def take(self, file: Any) -> bytes:
        started = self._started.pop(file, None)
        self._in_use = self._size(file)
        if started is None and file in self._waiting:
            self._waiting.remove(file)
        try:
            return self._read(file) if started is None else started.result()
        finally:
            self._start()

    def leave(self, file: Any | None) -> None:
        """The caller is past this file, taken or not, and holds none."""
        self._started.pop(file, None)
        self._in_use = 0
        self._start()

    def _start(self) -> None:
        while self._pool is not None and self._waiting and len(self._started) < self._limit:
            held = self._in_use + sum(map(self._size, self._started))
            if held and held + self._size(self._waiting[0]) > self._max_bytes:
                return  # in order: a smaller file behind it waits too
            file = self._waiting.pop(0)
            self._started[file] = self._pool.submit(self._read, file)
