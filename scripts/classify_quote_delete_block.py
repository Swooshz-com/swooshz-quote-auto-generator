#!/usr/bin/env python3
"""Find out why saved quotes cannot be deleted, without changing anything (read-only).

For each target quote (its Dashboard Ref, the day it was created and its project number) the
run reports which fail-closed step of the app's delete would refuse it: the saved record itself
(class 1), its owner (class 2), the database deletion hold (class 3, each branch of the live hold
function), its stored files (class 4: row, object present, bytes and metadata match), or no match
at all (class 5, already gone). It mirrors DatabaseSqagStorage.delete_quote_session on PostgreSQL
with object storage, reusing the app's own readers and checks.

Run from the operator's laptop checkout. The database URL is quote-internal's runtime-role URL,
put into the credential store as SQAG_CLASSIFY_DATABASE_URL (its own owner OK, at the live read),
never typed into a terminal or a chat; with the live read-only bucket token it reaches the run
through toolkit env run (names only):

    node "<toolkit>/repo/scripts/toolkit-env.cjs" run --names SQAG_CLASSIFY_DATABASE_URL,SWOOSHZ_SQAG_LIVE_R2_READONLY_ENDPOINT_URL,SWOOSHZ_SQAG_LIVE_R2_READONLY_ACCESS_KEY_ID,SWOOSHZ_SQAG_LIVE_R2_READONLY_SECRET_ACCESS_KEY -- python scripts/classify_quote_delete_block.py --targets <targets.json> --bucket <live bucket>

--targets is JSON (no other keys):
    {"schema": "sqag-delete-block-targets/v1", "workspace_id": "<workspace>", "utc_offset": "+08:00",
     "targets": [{"ref": "QUOTE-EA", "created_on": "2026-09-21", "project_number": "<as on the Dashboard>"}]}
created_on is the Dashboard's created date in utc_offset's time zone.

Optional session settings: SQAG_CLASSIFY_CALLER_USER_ID (the deleting user's id, compared in
memory) and SQAG_CLASSIFY_ID_HASH_KEY (16+ characters; the same key gives the same id hashes across runs,
so a later run can show the same quotes are gone; without it hashes hold for this run only).

Per matching quote: blocked_by lists fixed codes (metadata_invalid, hold:<branch>,
hold:legal_holds_table, hold:unexplained, file:<state>) for steps that refuse anyone;
deletable_by_admin is true when none does, and deletable_by_owner also needs a recorded owner
(an admin passes the owner step, INT-SQAG-202611260003). Quotes sharing the Ref but not the date
and project number are counted, never classified. The report also counts how many of the
workspace's quotes the hold function blocks.

Legal holds: the runtime role cannot read sqag_legal_holds, so on live each quote says
legal_holds_checked false and the branch that reads only that table (workspace_hold_rows) is null.
hold:legal_holds_table means the function blocks with no other branch true, so the block comes
from that table: an enabled hold on this quote's records, OR a malformed or dangling hold row
anywhere in the workspace (which blocks every quote; the workspace count shows it). A hold
alongside another true branch is not shown. A hold answer that is not true or false is
hold:unexplained (the app refuses it with 503).

Safety: the database session must be the runtime role, inside one READ ONLY, REPEATABLE READ
transaction that is rolled back; the bucket client passes only head_object and get_object, and
object bytes are hashed in memory, never written or printed. The report holds hashed ids,
counts, booleans and fixed codes only: no id, title, customer text, file name, key or URL.
Exit: 0 ran, 1 run error (error type only), 2 refused.
"""

from __future__ import annotations

import argparse
import copy
import datetime as dt
import hashlib
import hmac
import json
import os
import re
import secrets
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

TARGETS_SCHEMA = "sqag-delete-block-targets/v1"
REPORT_SCHEMA = "sqag-delete-block/v1"
DB_URL_ENV = "SQAG_CLASSIFY_DATABASE_URL"
CALLER_ENV = "SQAG_CLASSIFY_CALLER_USER_ID"
HASH_KEY_ENV = "SQAG_CLASSIFY_ID_HASH_KEY"
R2_ENDPOINT = "SWOOSHZ_SQAG_LIVE_R2_READONLY_ENDPOINT_URL"
R2_KEY_ID = "SWOOSHZ_SQAG_LIVE_R2_READONLY_ACCESS_KEY_ID"
R2_SECRET = "SWOOSHZ_SQAG_LIVE_R2_READONLY_SECRET_ACCESS_KEY"
R2_NAMES = (R2_ENDPOINT, R2_KEY_ID, R2_SECRET)
R2_REGION = "auto"
RUNTIME_ROLE = "sqag_runtime"
MAX_TARGETS = 10
# The Dashboard Ref is the first 8 characters of the quote id, upper-cased (app.js
# dashboardShortSessionReference); quote ids are quote-[A-Za-z0-9_-]{3,64}.
REF = re.compile(r"QUOTE-[A-Z0-9_-]{2}")
# Same shape the hold function requires of its workspace argument.
WORKSPACE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}")
UTC_OFFSET = re.compile(r"([+-])(\d{2}):(\d{2})")
TARGET_KEYS = {"ref", "created_on", "project_number"}
FILE_KEYS = {"schema", "workspace_id", "utc_offset", "targets"}
HOLD_FUNCTION = ("public", "sqag_quote_session_deletion_hold_blocked_v2", "text, text")
READ_METHODS = frozenset({"head_object", "get_object"})


class Refusal(Exception):
    """Stops the run. The message names no values."""


class ReadOnlyObjectViolation(Exception):
    """A write method was called on the bucket client. It never reached the client."""


@dataclass(frozen=True)
class Target:
    prefix: str
    created_on: dt.date
    project_number: str


@dataclass(frozen=True)
class TargetsFile:
    workspace_id: str
    utc_offset_minutes: int
    targets: tuple[Target, ...]


def load_targets(path: Path) -> TargetsFile:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise Refusal("targets file is unreadable or not JSON") from None
    if not isinstance(data, dict) or set(data) != FILE_KEYS or data.get("schema") != TARGETS_SCHEMA:
        raise Refusal(f"targets file needs schema {TARGETS_SCHEMA} and exactly: " + ", ".join(sorted(FILE_KEYS)))
    workspace = data["workspace_id"]
    if not isinstance(workspace, str) or not WORKSPACE.fullmatch(workspace) or ".." in workspace:
        raise Refusal("workspace_id is not a workspace id")
    offset = UTC_OFFSET.fullmatch(data["utc_offset"]) if isinstance(data["utc_offset"], str) else None
    if not offset or int(offset.group(2)) > 14 or int(offset.group(3)) > 59:
        raise Refusal("utc_offset must look like +08:00")
    minutes = (int(offset.group(2)) * 60 + int(offset.group(3))) * (-1 if offset.group(1) == "-" else 1)
    items = data["targets"]
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_TARGETS:
        raise Refusal(f"targets must hold 1 to {MAX_TARGETS} items")
    targets: list[Target] = []
    for item in items:
        if not isinstance(item, dict) or set(item) != TARGET_KEYS or not all(isinstance(v, str) for v in item.values()):
            raise Refusal("each target needs exactly ref, created_on and project_number, as text")
        if not REF.fullmatch(item["ref"]):
            raise Refusal("a ref is not a Dashboard Ref like QUOTE-EA")
        try:
            created_on = dt.date.fromisoformat(item["created_on"])
        except ValueError:
            raise Refusal("a created_on is not a YYYY-MM-DD date") from None
        if not item["project_number"].strip():
            raise Refusal("a project_number is empty")
        targets.append(Target(item["ref"].lower(), created_on, item["project_number"]))
    if len(set(targets)) != len(targets):
        raise Refusal("a target repeats")
    return TargetsFile(workspace, minutes, tuple(targets))


class ReadOnlyObjectClient:
    """Bucket client wrapper: only head_object and get_object reach it; any other call is refused and counted."""

    def __init__(self, client: Any) -> None:
        self._client = client
        self.write_attempts_refused = 0

    def __getattr__(self, name: str) -> Any:
        if name in READ_METHODS:
            return getattr(self._client, name)

        def refuse(*_args: Any, **_kwargs: Any) -> None:
            self.write_attempts_refused += 1
            raise ReadOnlyObjectViolation(name)

        return refuse


class HoldBreakdown:
    """Each branch of the live deletion hold function, computed from that function's own migration
    source (one source of truth): the function's common table expressions, with its final OR split
    into one column per branch. A changed final answer is refused, never guessed.

    The runtime role cannot read sqag_legal_holds (the function reads it as its definer), so when
    the table is not readable it is read as empty. Every legal-hold term in the function is a positive
    `exists`, so this can only turn a branch off: the branches then show every block that does not
    come from a hold row. workspace_hold_rows reads only that table, so it is not evaluated (null).
    A block the function reports with no branch true comes from a row of that table: an enabled hold
    on this quote's records, or a malformed or dangling hold row anywhere in the workspace (which
    blocks every quote there). A hold alongside another true branch is not shown."""

    BRANCHES: tuple[tuple[str, str], ...] = (
        ("input_invalid", "not (select valid from input_state)"),
        ("session_missing", "not exists (select 1 from session_rows)"),
        ("publication_version", "(select blocked from publication_version_state)"),
        ("run_graph", "exists (select 1 from run_graph_detail where blocked)"),
        ("feedback", "(select blocked from feedback_state)"),
        ("session_audit", "(select blocked from session_audit_state)"),
        ("standalone_audit", "(select blocked from standalone_audit_state)"),
        ("telemetry", "(select blocked from telemetry_state)"),
        ("workspace_hold_rows", "(select blocked from hold_state)"),
    )
    COUNTS: tuple[tuple[str, str], ...] = (
        ("publication_versions", "publication_versions"),
        ("runs", "session_runs"),
        ("feedback", "feedback_rows"),
        ("session_audits", "session_audits"),
        ("standalone_audits", "standalone_audits"),
        ("telemetry", "telemetry_rows"),
    )
    # Branches that read nothing but sqag_legal_holds: not evaluated when it is unreadable.
    HOLD_TABLE_ONLY = frozenset({"workspace_hold_rows"})
    LEGAL_HOLDS = "public.sqag_legal_holds"
    NO_LEGAL_HOLDS = (
        "(select null::text as workspace_id, null::text as target_type, "
        "null::text as target_id, null::integer as enabled where false)"
    )

    def __init__(self, body: str) -> None:
        self.body = body
        split = body.rfind("\nselect (")
        expected = "select ( " + " or ".join(term for _name, term in self.BRANCHES) + " ) as hold_blocked"
        if split < 0 or " ".join(body[split:].split()) != expected:
            raise Refusal("the hold function's final answer changed; update HoldBreakdown.BRANCHES")
        self._tables = body[:split]

    @classmethod
    def from_migrations(cls, root: Path = ROOT) -> "HoldBreakdown":
        from webapp import postgres_migrations as migrations

        manifest = migrations.migration_manifest(root / "migrations")
        return cls(migrations._canonical_routine_body(migrations.ROUTINE_SPECS_BY_KEY[HOLD_FUNCTION], manifest))

    @property
    def branch_names(self) -> tuple[str, ...]:
        return tuple(name for name, _term in self.BRANCHES)

    def sql(self, *, legal_holds_readable: bool) -> str:
        tables = self._tables
        if not legal_holds_readable:
            tables = tables.replace(self.LEGAL_HOLDS, self.NO_LEGAL_HOLDS)
            if "sqag_legal_holds" in tables:
                raise Refusal("the hold function reads legal holds in a way this run cannot replace")
        columns = [f"{term} as branch_{name}" for name, term in self.BRANCHES]
        columns += [f"(select count(*) from {table}) as count_{name}" for name, table in self.COUNTS]
        text = tables + "\nselect " + ",\n  ".join(columns)
        # The function's two text arguments, bound by name; the casts keep its (text, text) types.
        return re.sub(r"\$([12])(?![0-9])",
                      lambda m: "cast(%(workspace)s as text)" if m.group(1) == "1" else "cast(%(session)s as text)",
                      text.replace("%", "%%"))

    def evaluate(self, connection: Any, workspace_id: str, session_id: str, *, legal_holds_readable: bool) -> dict[str, Any]:
        cursor = connection.execute(self.sql(legal_holds_readable=legal_holds_readable),
                                    {"workspace": workspace_id, "session": session_id})
        row = named_row(cursor, cursor.fetchone())
        return {
            "branches": {
                name: None if name in self.HOLD_TABLE_ONLY and not legal_holds_readable else row[f"branch_{name}"]
                for name in self.branch_names
            },
            "related_rows": {name: int(row[f"count_{name}"]) for name, _table in self.COUNTS},
        }


def named_row(cursor: Any, row: Any) -> dict[str, Any]:
    if isinstance(row, Mapping):
        return dict(row)
    return {column.name: value for column, value in zip(cursor.description, row)}


def first_value(cursor: Any) -> Any:
    row = cursor.fetchone()
    return next(iter(row.values())) if isinstance(row, Mapping) else row[0]


def open_read_only_connection(url: str) -> Any:
    """The app's own PostgreSQL connection settings, read-only and one snapshot before the first statement."""
    import psycopg

    from webapp import server as webapp

    connection = webapp.postgres_driver_connection_factory()(url)
    connection.read_only = True
    connection.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
    return connection


def make_object_client(env: Mapping[str, str]) -> Any:
    import boto3  # lazy: tests need neither boto3 nor a network
    from botocore.config import Config

    from webapp.object_storage import S3_CLIENT_RETRIES

    endpoint, key_id, secret = (env[name].strip() for name in R2_NAMES)
    return boto3.client(
        "s3", endpoint_url=endpoint, region_name=R2_REGION, aws_access_key_id=key_id,
        aws_secret_access_key=secret, config=Config(retries=dict(S3_CLIENT_RETRIES)),
    )


class DeleteBlockClassifier:
    """Answers, per target quote, which step of the app's delete would refuse it. Reads only."""

    def __init__(self, connection: Any, targets: TargetsFile, object_client: ReadOnlyObjectClient,
                 bucket: str, hash_key: bytes, caller_id: str) -> None:
        from webapp import object_storage
        from webapp import server as webapp

        self.webapp = webapp
        self.objects = object_storage
        self.connection = connection
        self.adapter = webapp.PostgresConnectionAdapter(connection)
        self.targets = targets
        self.hash_key = hash_key
        self.caller_id = webapp.privacy_safe_tracking_id(caller_id, "") if caller_id else ""
        # The app's own storage object: its readers and checks run on this connection; it never
        # opens one itself here. Admin role, as an admin delete is the widest the app allows.
        self.storage = webapp.DatabaseSqagStorage(
            "postgresql://unused.invalid/unused", targets.workspace_id, role="admin", user_id=self.caller_id,
            expected_session_role=webapp.SQAG_RUNTIME_DATABASE_ROLE,
        )
        self.backend = object_storage.S3CompatibleObjectStorageBackend(bucket=bucket, client=object_client)
        self.breakdown = HoldBreakdown.from_migrations()

    def database_facts(self) -> dict[str, bool]:
        row = self.connection.execute("select session_user as session_role, current_user as active_role").fetchone()
        runtime = dict(row) == {"session_role": RUNTIME_ROLE, "active_role": RUNTIME_ROLE}
        if not runtime:
            raise Refusal("the database session is not the runtime role")
        read_only = first_value(self.connection.execute("show transaction_read_only")) == "on"
        if not read_only:
            raise Refusal("the database transaction is not read-only")
        live_body = self.connection.execute(
            "select p.prosrc from pg_catalog.pg_proc p join pg_catalog.pg_namespace n on n.oid = p.pronamespace "
            "where n.nspname = %s and p.proname = %s and pg_catalog.pg_get_function_identity_arguments(p.oid) = %s",
            HOLD_FUNCTION,
        ).fetchall()
        from webapp.postgres_migrations import _semantic_sql_tokens

        matches = len(live_body) == 1 and (
            _semantic_sql_tokens(named_row(None, live_body[0])["prosrc"]) == _semantic_sql_tokens(self.breakdown.body))
        readable = bool(first_value(self.connection.execute(
            "select pg_catalog.has_table_privilege('public.sqag_legal_holds', 'select')")))
        return {"session_role_is_runtime": runtime, "transaction_read_only": read_only,
                "hold_function_matches_migration": matches, "legal_holds_readable": readable}

    def id_hash(self, session_id: str) -> str:
        return hmac.new(self.hash_key, session_id.encode("utf-8"), hashlib.sha256).hexdigest()[:16]

    def created_on(self, metadata: Mapping[str, Any], row_created_at: Any) -> dt.date | None:
        value = self.webapp.clean_text(metadata.get("created_at")) or self.webapp.clean_text(row_created_at)
        try:
            moment = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=dt.timezone.utc)
        return moment.astimezone(dt.timezone(dt.timedelta(minutes=self.targets.utc_offset_minutes))).date()

    def project_number(self, metadata: Mapping[str, Any]) -> str:
        # The Dashboard's project number: the saved summary, with the app's own draft fallbacks.
        shown = copy.deepcopy(dict(metadata))
        if not isinstance(shown.get("customer_summary"), dict):
            shown["customer_summary"] = {}
        self.webapp.quote_session_apply_draft_summary_fallbacks(shown)
        return self.webapp.dashboard_safe_text(shown["customer_summary"].get("project_number"))

    def target_report(self, number: int, target: Target, facts: Mapping[str, bool]) -> dict[str, Any]:
        workspace = self.targets.workspace_id
        rows = self.connection.execute(
            "select session_id, metadata_json, created_at from public.sqag_quote_sessions "
            "where workspace_id = %s and lower(left(session_id, 8)) = %s order by session_id",
            (workspace, target.prefix),
        ).fetchall()
        report: dict[str, Any] = {
            "target": number, "prefix_matches": len(rows), "metadata_unreadable": 0, "created_on_matches": 0,
            "project_number_matches": 0, "matches": 0, "sessions": [],
            "other_workspace_prefix_matches": int(first_value(self.connection.execute(
                "select count(*) from public.sqag_quote_sessions "
                "where workspace_id <> %s and lower(left(session_id, 8)) = %s", (workspace, target.prefix)))),
        }
        wanted_number = self.webapp.dashboard_safe_text(target.project_number)
        for row in rows:
            try:
                metadata = json.loads(row["metadata_json"])
            except (TypeError, ValueError):
                metadata = None
            if not isinstance(metadata, dict):
                report["metadata_unreadable"] += 1
                continue
            created = self.created_on(metadata, row["created_at"]) == target.created_on
            numbered = self.project_number(metadata) == wanted_number
            report["created_on_matches"] += created
            report["project_number_matches"] += numbered
            if created and numbered:
                report["matches"] += 1
                report["sessions"].append(self.session_report(str(row["session_id"]), metadata, facts))
        return report

    def hold_report(self, session_id: str, facts: Mapping[str, bool]) -> tuple[dict[str, Any], dict[str, int]]:
        workspace = self.targets.workspace_id
        blocked = self.connection.execute(
            "select public.sqag_quote_session_deletion_hold_blocked_v2(cast(%s as text), cast(%s as text)) as blocked",
            (workspace, session_id),
        ).fetchone()["blocked"]
        readable = facts["legal_holds_readable"]
        answers = self.breakdown.evaluate(self.connection, workspace, session_id, legal_holds_readable=readable)
        hold: dict[str, Any] = {"function_blocked": blocked, "legal_holds_checked": readable, "branches": None,
                                "blocked_only_by_legal_holds_table": None, "breakdown_agrees": None}
        if facts["hold_function_matches_migration"]:
            branches = answers["branches"]
            any_branch = any(value is True for value in branches.values())
            hold["branches"] = branches
            hold["blocked_only_by_legal_holds_table"] = bool(not readable and blocked is True and not any_branch)
            if isinstance(blocked, bool):
                hold["breakdown_agrees"] = (blocked is any_branch) if readable else (blocked or not any_branch)
        return hold, answers["related_rows"]

    def files_report(self, session_id: str) -> tuple[bool, list[dict[str, Any]]]:
        try:
            rows = self.storage._active_object_quote_rows_for_session(self.adapter, session_id)
        except self.objects.ObjectStorageContractError:
            return False, []
        files = []
        for row in rows:
            item: dict[str, Any] = {"owner_type": self.webapp.clean_text(row["owner_type"]), "metadata_valid": False,
                                    "object": "not_checked", "head_matches": None}
            try:
                metadata = self.storage._object_metadata_from_row(row)
                self.storage._validate_object_artifact_metadata(metadata)
            except (self.objects.ObjectStorageContractError, TypeError, ValueError):
                files.append(item)
                continue
            item["metadata_valid"] = True
            item["object"] = self.object_state(metadata)
            if item["object"] == "matches":
                item["head_matches"] = self.backend.verify_metadata(metadata, workspace_id=self.targets.workspace_id)
            files.append(item)
        return True, files

    def object_state(self, metadata: Any) -> str:
        """The app's own read-back check before it deletes a stored file (bytes hashed in memory)."""
        try:
            self.backend.retrieve_artifact(metadata, workspace_id=self.targets.workspace_id)
        except self.objects.ObjectStorageNotFoundError:
            return "missing"
        except self.objects.ObjectStorageIntegrityError:
            return "differs"
        except self.objects.ObjectStorageContractError:
            return "unreadable"
        return "matches"

    def session_report(self, session_id: str, metadata: Mapping[str, Any], facts: Mapping[str, bool]) -> dict[str, Any]:
        blocked_by: list[str] = []
        if not self.webapp.safe_quote_session_id(session_id, ""):
            blocked_by.append("session_id_invalid")
        valid, _files = self.storage._read_quote_session_metadata_for_workspace_on_connection(self.adapter, session_id)
        if not valid:
            blocked_by.append("metadata_invalid")
        owner = self.storage._quote_session_owner_id(dict(metadata))
        hold, related = self.hold_report(session_id, facts)
        if hold["function_blocked"] is not False:
            # The app refuses any answer that is not true or false (503), so it is never deletable.
            if hold["branches"] is None or not hold["breakdown_agrees"]:
                blocked_by.append("hold:unexplained")
            else:
                blocked_by += [f"hold:{name}" for name, value in hold["branches"].items() if value is True]
                if hold["blocked_only_by_legal_holds_table"]:
                    blocked_by.append("hold:legal_holds_table")
        ownership_valid, files = self.files_report(session_id)
        if not ownership_valid:
            blocked_by.append("file:ownership_invalid")
        for item in files:
            code = ("file:metadata_invalid" if not item["metadata_valid"]
                    else f"file:{item['object']}" if item["object"] != "matches"
                    else "file:head_differs" if not item["head_matches"] else "")
            if code and code not in blocked_by:
                blocked_by.append(code)
        return {
            "id_hash": self.id_hash(session_id),
            "metadata_valid": bool(valid),
            "owner_present": bool(owner),
            "owner_is_caller": hmac.compare_digest(owner, self.caller_id) if owner and self.caller_id else None,
            "admin_visible": self.storage._quote_session_visible_to_admin(dict(metadata)),
            "hold": hold,
            "related_rows": related,
            "file_ownership_valid": ownership_valid,
            "files": files,
            "blocked_by": blocked_by,
            "deletable_by_owner": not blocked_by and bool(owner),
            "deletable_by_admin": not blocked_by,
        }

    def workspace_report(self) -> dict[str, int]:
        """How many of the workspace's quotes the hold function blocks, out of how many (counts only):
        one block across every quote points at a workspace-wide hold row, not at one quote."""
        row = self.connection.execute(
            "select count(*) as quotes, "
            "count(*) filter (where answer is true) as hold_blocked, "
            "count(*) filter (where answer is null) as hold_unanswered "
            "from (select public.sqag_quote_session_deletion_hold_blocked_v2(workspace_id, session_id) as answer "
            "from public.sqag_quote_sessions where workspace_id = %s) answers",
            (self.targets.workspace_id,),
        ).fetchone()
        return {key: int(row[key]) for key in ("quotes", "hold_blocked", "hold_unanswered")}

    def classify(self) -> dict[str, Any]:
        facts = self.database_facts()
        return {
            "database": facts,
            "workspace": self.workspace_report(),
            "targets": [self.target_report(n, t, facts) for n, t in enumerate(self.targets.targets, start=1)],
        }


def check_env(env: Mapping[str, str]) -> None:
    missing = [name for name in (DB_URL_ENV, *R2_NAMES) if not str(env.get(name) or "").strip()]
    if missing:
        raise Refusal("settings missing: " + ", ".join(missing))
    if not env[DB_URL_ENV].strip().startswith(("postgresql://", "postgres://")):
        raise Refusal("database URL must start with postgresql:// or postgres://")
    if not env[R2_ENDPOINT].strip().startswith("https://"):
        raise Refusal("the storage endpoint must be https")
    key = str(env.get(HASH_KEY_ENV) or "")
    if key and len(key) < 16:
        raise Refusal(f"{HASH_KEY_ENV} must be at least 16 characters")


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Report why saved quotes cannot be deleted (read-only).")
    parser.add_argument("--targets", type=Path, required=True)
    parser.add_argument("--bucket", required=True)
    parser.add_argument("--report", type=Path)
    return parser.parse_args(argv)


def run(
    argv: list[str] | None,
    env: Mapping[str, str],
    *,
    connect: Callable[[str], Any] | None = None,
    object_client_factory: Callable[[Mapping[str, str]], Any] | None = None,
) -> tuple[int, dict[str, Any]]:
    args = parse_args(argv)
    report: dict[str, Any] = {"schema": REPORT_SCHEMA, "status": "fail", "id_hash_scope": "this_run",
                              "database": {}, "object_store": {"write_attempts_refused": 0}, "targets": []}
    code = 1
    connection: Any = None
    client: ReadOnlyObjectClient | None = None
    try:
        targets = load_targets(args.targets)
        check_env(env)
        bucket = args.bucket.strip()
        if not bucket:
            raise Refusal("--bucket is empty")
        key = str(env.get(HASH_KEY_ENV) or "")
        report["id_hash_scope"] = "keyed" if key else "this_run"
        client = ReadOnlyObjectClient((object_client_factory or make_object_client)(env))
        connection = (connect or open_read_only_connection)(env[DB_URL_ENV].strip())
        classifier = DeleteBlockClassifier(
            connection, targets, client, bucket, key.encode("utf-8") if key else secrets.token_bytes(32),
            str(env.get(CALLER_ENV) or "").strip(),
        )
        report.update(classifier.classify())
        report["status"] = "ok"
        code = 0
    except Refusal as exc:
        report.update(status="refused", error=str(exc))
        code = 2
    except Exception as exc:  # any other failure: its type name only, never its message
        report.update(status="fail", error=f"run error: {type(exc).__name__}")
    finally:
        if client is not None:
            report["object_store"]["write_attempts_refused"] = client.write_attempts_refused
        if connection is not None:
            try:
                connection.rollback()
            finally:
                connection.close()
    if args.report is not None:
        try:
            args.report.write_text(json.dumps(report, sort_keys=True) + "\n", encoding="utf-8")
        except OSError:
            report.update(status="fail", error="report file could not be written")
            code = 1
    return code, report


def main(
    argv: list[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    connect: Callable[[str], Any] | None = None,
    object_client_factory: Callable[[Mapping[str, str]], Any] | None = None,
) -> int:
    code, report = run(argv, os.environ if env is None else env, connect=connect,
                       object_client_factory=object_client_factory)
    print(json.dumps(report, sort_keys=True))
    return code


if __name__ == "__main__":
    os.environ["SQAG_DISABLE_DOTENV"] = "1"  # settings come from the session, never a checkout's .env
    sys.exit(main())
