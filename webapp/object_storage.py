"""Object-storage artifact backend contract and adapter boundary for SQAG.

This module defines provider-neutral metadata plus S3-compatible adapter
operations. Runtime configuration is handled elsewhere and must fail closed
without committing or printing credentials.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import importlib.util
import ipaddress
import re
from dataclasses import asdict, dataclass, replace
from typing import Callable, Mapping, Protocol
from urllib.parse import urlparse


SAFE_SEGMENT_RE = re.compile(r"[^A-Za-z0-9_.-]+")
SAFE_SEGMENT_MAX_LENGTH = 120
TRANSFORMED_IDENTITY_MARKER = "~"
ALLOWED_OWNER_TYPES = {
    "generated_quote",
    "generated_quote_version",
    "uploaded_reference",
    "quote_api_upload",
    "quote_api_result",
    "profile",
    "pricing_reference",
}
PRIVATE_OWNER_TYPES = frozenset({"quote_api_upload", "quote_api_result"})
OBJECT_STORAGE_PROVIDER_ENV_NAME = "SQAG_OBJECT_STORAGE_PROVIDER"
OBJECT_STORAGE_ENDPOINT_URL_ENV_NAME = "SQAG_OBJECT_STORAGE_ENDPOINT_URL"
OBJECT_STORAGE_BUCKET_ENV_NAME = "SQAG_OBJECT_STORAGE_BUCKET"
OBJECT_STORAGE_REGION_ENV_NAME = "SQAG_OBJECT_STORAGE_REGION"
OBJECT_STORAGE_ACCESS_KEY_ID_ENV_NAME = "SQAG_OBJECT_STORAGE_ACCESS_KEY_ID"
OBJECT_STORAGE_SECRET_ACCESS_KEY_ENV_NAME = "SQAG_OBJECT_STORAGE_SECRET_ACCESS_KEY"
S3_COMPATIBLE_REQUIRED_ENV_NAMES = [
    OBJECT_STORAGE_ENDPOINT_URL_ENV_NAME,
    OBJECT_STORAGE_BUCKET_ENV_NAME,
    OBJECT_STORAGE_REGION_ENV_NAME,
    OBJECT_STORAGE_ACCESS_KEY_ID_ENV_NAME,
    OBJECT_STORAGE_SECRET_ACCESS_KEY_ENV_NAME,
]


class ObjectStorageContractError(Exception):
    """Raised when the provider-neutral object storage contract is violated."""


class ObjectStorageConfigurationError(ObjectStorageContractError):
    """Raised when object storage configuration exists but no safe backend can run."""


class ObjectStorageNotFoundError(ObjectStorageContractError):
    """Raised only when the provider authoritatively reports a missing object."""


class ObjectStorageIntegrityError(ObjectStorageContractError):
    """The provider returned data that does not match the expected object."""


def _provider_object_missing_error(exc: Exception, *, private=False) -> bool:
    if isinstance(exc, KeyError):
        return not private
    response = getattr(exc, "response", None)
    if not isinstance(response, Mapping):
        return False
    error = response.get("Error")
    code = str(error.get("Code") or "").strip().lower() if isinstance(error, Mapping) else ""
    if private:
        return code in {"nosuchkey", "nosuchobject"}
    metadata = response.get("ResponseMetadata")
    status = metadata.get("HTTPStatusCode") if isinstance(metadata, Mapping) else None
    return code in {"404", "nosuchkey", "notfound"} or status == 404


@dataclass(frozen=True)
class ObjectArtifactMetadata:
    workspace_id: str
    owner_type: str
    owner_id: str
    artifact_kind: str
    filename: str
    content_type: str
    size_bytes: int
    checksum_sha256: str
    storage_key: str
    created_at: str
    updated_at: str

    def public_metadata(self) -> dict[str, object]:
        payload = asdict(self)
        payload.pop("storage_key", None)
        return payload


class ObjectStorageBackend(Protocol):
    backend_name: str

    def readiness_probe(self) -> bool:
        ...

    def store_artifact(
        self,
        *,
        workspace_id: str,
        owner_type: str,
        owner_id: str,
        artifact_kind: str,
        filename: str,
        content_type: str,
        content: bytes,
    ) -> ObjectArtifactMetadata:
        ...

    def retrieve_artifact(self, metadata: ObjectArtifactMetadata, *, workspace_id: str) -> bytes:
        ...

    def delete_artifact(self, metadata: ObjectArtifactMetadata, *, workspace_id: str) -> bool:
        ...

    def verify_metadata(self, metadata: ObjectArtifactMetadata, *, workspace_id: str) -> bool:
        ...


def utc_timestamp() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def safe_segment(value: object, fallback: str) -> str:
    text = str(value or "").strip()
    text = SAFE_SEGMENT_RE.sub("-", text).strip(".-_")
    return text[:SAFE_SEGMENT_MAX_LENGTH] if text else fallback


def canonical_identity(value: object) -> str:
    return str(value or "").strip()


def identity_segment(value: object, fallback: str) -> str:
    canonical = canonical_identity(value)
    if not canonical:
        return fallback
    readable = safe_segment(canonical, fallback)
    if readable == canonical:
        return readable
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    fixed_length = (
        len(TRANSFORMED_IDENTITY_MARKER)
        + 1
        + len(digest)
    )
    prefix_max_length = SAFE_SEGMENT_MAX_LENGTH - fixed_length
    prefix = readable[:prefix_max_length].rstrip(".-_")
    if not prefix:
        prefix = safe_segment(fallback, "identity")[:prefix_max_length]
        prefix = prefix.rstrip(".-_") or "identity"
    return f"{TRANSFORMED_IDENTITY_MARKER}{prefix}-{digest}"


def normalize_owner_type(value: object) -> str:
    owner_type = safe_segment(value, "")
    if owner_type not in ALLOWED_OWNER_TYPES:
        raise ObjectStorageContractError("Artifact owner type is not supported.")
    return owner_type


def artifact_checksum(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _clean_config_value(value: object) -> str:
    return str(value or "").strip()


def _configured_provider(env: Mapping[str, str] | None) -> str:
    raw = _clean_config_value((env or {}).get(OBJECT_STORAGE_PROVIDER_ENV_NAME)).lower().replace("-", "_")
    if raw in {"", "disabled", "none", "off", "false", "0"}:
        return "disabled"
    if raw in {"s3", "s3_compatible", "s3compatible"}:
        return "s3_compatible"
    if raw == "synthetic":
        return "synthetic"
    return "unsupported"


# botocore 1.44.0 changed the SDK's default retry mode from "legacy" (5 attempts,
# seconds-scale backoff) to "standard" (3 attempts, 50 ms base backoff).
# Keep ordinary storage retries pinned regardless of SDK or AWS_* defaults.
S3_CLIENT_RETRIES: Mapping[str, str] = {"mode": "legacy"}


def s3_client_config(*, single_attempt: bool = False, connections_kept: int | None = None) -> object:
    """Pin the default retry policy and limit the private-read client to one attempt.

    `connections_kept` is how many idle connections the client keeps for later reads (the SDK keeps 10 unless told).
    """
    botocore_config = importlib.import_module("botocore.config")
    retries: dict[str, int | str] = dict(S3_CLIENT_RETRIES)
    if single_attempt:
        retries["total_max_attempts"] = 1
    options = {} if connections_kept is None else {"max_pool_connections": connections_kept}
    return botocore_config.Config(retries=retries, **options)


def _single_attempt_s3_operation(make_client, operation, method, **options):
    """Create a private operation with no retries or S3 redirects."""
    from botocore.exceptions import ClientError

    def refuse_retry(response, **_):
        # S3's region handler can resend independently of the configured retry limit.
        if response is not None and response[0].status_code >= 300:
            raise ClientError(response[1], operation)

    client = make_client("s3", **options, config=s3_client_config(single_attempt=True))
    client.meta.events.register_first("needs-retry.s3." + operation, refuse_retry)
    return getattr(client, method)


def make_single_attempt_s3_get_object(make_client, **options) -> Callable[..., Mapping[str, object]]:
    return _single_attempt_s3_operation(make_client, "GetObject", "get_object", **options)


def make_single_attempt_s3_delete_object(make_client, **options) -> Callable[..., Mapping[str, object]]:
    return _single_attempt_s3_operation(make_client, "DeleteObject", "delete_object", **options)


def make_single_attempt_s3_put_object(make_client, **options) -> Callable[..., Mapping[str, object]]:
    return _single_attempt_s3_operation(make_client, "PutObject", "put_object", **options)


def _optional_s3_sdk_available() -> bool:
    return importlib.util.find_spec("boto3") is not None


def _endpoint_uses_https_or_loopback_http(value: object) -> bool:
    parsed = urlparse(_clean_config_value(value))
    if not parsed.scheme or not parsed.netloc:
        return False
    if parsed.scheme == "https":
        return True
    if parsed.scheme != "http":
        return False
    hostname = (parsed.hostname or "").strip().lower().rstrip(".")
    if hostname == "localhost":
        return True
    try:
        return ipaddress.ip_address(hostname).is_loopback
    except ValueError:
        return False


def object_storage_provider_status(env: Mapping[str, str] | None) -> dict[str, object]:
    """Return metadata-only provider configuration status.

    Secret values, endpoint values, bucket names, and object keys are never
    returned. The S3-compatible provider is a scaffold until credentialed
    runtime wiring and integration tests are added.
    """

    provider = _configured_provider(env)
    base: dict[str, object] = {
        "provider": provider,
        "configured": False,
        "required_fields": [],
        "missing_fields": [],
        "adapter": None,
        "runtime_backend_available": False,
        "production_provider_ready": False,
        "synthetic_only": False,
        "sdk": None,
        "blockers": [],
        "notes": [
            "Provider status is metadata-only; environment values, credentials, endpoint URLs, bucket names, and object keys are not reported.",
        ],
    }
    if provider == "disabled":
        base["blockers"] = ["provider_disabled"]
        return base
    if provider == "unsupported":
        base["blockers"] = ["unsupported_provider"]
        return base
    if provider == "synthetic":
        base.update(
            {
                "configured": True,
                "adapter": "synthetic-test-only",
                "synthetic_only": True,
                "blockers": ["synthetic_provider_test_only"],
                "notes": list(base["notes"])
                + ["Synthetic object storage is for contract tests and verifiers only, not production runtime readiness."],
            }
        )
        return base

    endpoint_url = _clean_config_value((env or {}).get(OBJECT_STORAGE_ENDPOINT_URL_ENV_NAME))
    endpoint_transport_ok = _endpoint_uses_https_or_loopback_http(endpoint_url)
    missing_fields = [
        name
        for name in S3_COMPATIBLE_REQUIRED_ENV_NAMES
        if not _clean_config_value((env or {}).get(name))
    ]
    sdk_available = _optional_s3_sdk_available()
    configured = not missing_fields and endpoint_transport_ok
    blockers = []
    if missing_fields:
        blockers.append("missing_provider_config")
    if endpoint_url and not endpoint_transport_ok:
        blockers.append("insecure_endpoint_url")
    if not sdk_available:
        blockers.append("optional_s3_sdk_missing")
    if configured and sdk_available:
        runtime_backend_available = True
        blockers.extend([
            "live_provider_evidence_missing",
            "db_object_backup_restore_unverified",
            "retention_delete_evidence_missing",
        ])
    else:
        runtime_backend_available = False
    base.update(
        {
            "configured": configured,
            "required_fields": list(S3_COMPATIBLE_REQUIRED_ENV_NAMES),
            "missing_fields": missing_fields,
            "adapter": "s3_compatible",
            "sdk": {"name": "boto3", "available": sdk_available},
            "runtime_backend_available": runtime_backend_available,
            "blockers": blockers,
            "notes": list(base["notes"])
            + [
                "S3-compatible runtime integration requires the optional SDK plus complete provider configuration.",
                "Runtime availability is not production readiness; live provider evidence, DB+object backup/restore, and retention/delete evidence remain separate gates.",
            ],
        }
    )
    return base


class S3CompatibleObjectStorageBackend:
    """S3/R2/MinIO-compatible object adapter.

    The adapter accepts an already configured client so tests can use a stubbed
    S3-compatible client without credentials or network access. Runtime factory
    code is responsible for constructing the real credentialed client.
    """

    backend_name = "s3-compatible"

    def __init__(self, *, bucket: str, client: object, status: Mapping[str, object] | None = None,
                 private_get_object: Callable[..., Mapping[str, object]] | None = None,
                 private_delete_object: Callable[..., Mapping[str, object]] | None = None,
                 private_put_object: Callable[..., Mapping[str, object]] | None = None) -> None:
        self.bucket = str(bucket or "").strip()
        self.client = client
        self.status = dict(status or {})
        self._private_get_object = private_get_object
        self._private_delete_object = private_delete_object
        self._private_put_object = private_put_object
        if not self.bucket or self.client is None:
            raise ObjectStorageConfigurationError("Object storage backend is not available.")

    def readiness_probe(self) -> bool:
        try:
            self.client.head_bucket(Bucket=self.bucket)
        except Exception:
            return False
        return True

    def _require_workspace(self, metadata: ObjectArtifactMetadata, workspace_id: str) -> None:
        if metadata.workspace_id != canonical_identity(workspace_id):
            raise ObjectStorageContractError("Artifact is not available for this workspace.")

    def _object_metadata(
        self,
        *,
        workspace_id: str,
        owner_type: str,
        owner_id: str,
        artifact_kind: str,
        checksum_sha256: str,
    ) -> dict[str, str]:
        return {
            "sqag-workspace-id": canonical_identity(workspace_id),
            "sqag-owner-type": normalize_owner_type(owner_type),
            "sqag-owner-id": canonical_identity(owner_id),
            "sqag-artifact-kind": safe_segment(artifact_kind, ""),
            "sqag-checksum-sha256": checksum_sha256,
        }

    def _validate_remote_metadata(self, metadata: ObjectArtifactMetadata, response: Mapping[str, object]) -> None:
        remote_metadata = response.get("Metadata") if isinstance(response.get("Metadata"), Mapping) else {}
        normalized_remote = {str(key).lower(): str(value) for key, value in dict(remote_metadata).items()}
        expected = self._object_metadata(
            workspace_id=metadata.workspace_id,
            owner_type=metadata.owner_type,
            owner_id=metadata.owner_id,
            artifact_kind=metadata.artifact_kind,
            checksum_sha256=metadata.checksum_sha256,
        )
        for key, value in expected.items():
            if normalized_remote.get(key) != value:
                raise ObjectStorageIntegrityError("Artifact metadata verification failed.")
        if metadata.owner_type in PRIVATE_OWNER_TYPES and (
                response.get("ContentType") != metadata.content_type
                or response.get("ContentLength") != metadata.size_bytes):
            raise ObjectStorageIntegrityError("Artifact metadata verification failed.")

    def store_artifact(
        self,
        *,
        workspace_id: str,
        owner_type: str,
        owner_id: str,
        artifact_kind: str,
        filename: str,
        content_type: str,
        content: bytes,
    ) -> ObjectArtifactMetadata:
        if not content:
            raise ObjectStorageContractError("Artifact content is required.")
        checksum = artifact_checksum(content)
        key = object_artifact_key(
            workspace_id=workspace_id,
            owner_type=owner_type,
            owner_id=owner_id,
            artifact_kind=artifact_kind,
            filename=filename,
            checksum_sha256=checksum,
        )
        now = utc_timestamp()
        metadata = ObjectArtifactMetadata(
            workspace_id=canonical_identity(workspace_id),
            owner_type=normalize_owner_type(owner_type),
            owner_id=canonical_identity(owner_id),
            artifact_kind=safe_segment(artifact_kind, ""),
            filename=safe_segment(filename, "artifact.bin"),
            content_type=str(content_type or "application/octet-stream").strip() or "application/octet-stream",
            size_bytes=len(content),
            checksum_sha256=checksum,
            storage_key=key,
            created_at=now,
            updated_at=now,
        )
        put_object = self._private_put_object if metadata.owner_type == "quote_api_result" else self.client.put_object
        if put_object is None:
            raise ObjectStorageContractError("Private result writing is not available.")
        try:
            put_object(
                Bucket=self.bucket,
                Key=key,
                Body=bytes(content),
                ContentType=metadata.content_type,
                **({"IfNoneMatch": "*"} if metadata.owner_type in PRIVATE_OWNER_TYPES else {}),
                Metadata=self._object_metadata(
                    workspace_id=metadata.workspace_id,
                    owner_type=metadata.owner_type,
                    owner_id=metadata.owner_id,
                    artifact_kind=metadata.artifact_kind,
                    checksum_sha256=metadata.checksum_sha256,
                ),
            )
        except Exception as exc:
            raise ObjectStorageContractError("Artifact could not be stored.") from exc
        return metadata

    def retrieve_artifact(self, metadata: ObjectArtifactMetadata, *, workspace_id: str) -> bytes:
        if metadata.owner_type == "quote_api_result":
            raise ObjectStorageContractError("Private artifact retrieval requires a private reader.")
        return self._retrieve_artifact(metadata, workspace_id, self.client.get_object)

    def retrieve_private_artifact(self, metadata: ObjectArtifactMetadata, *, workspace_id: str) -> bytes:
        if self._private_get_object is None or metadata.owner_type not in PRIVATE_OWNER_TYPES:
            raise ObjectStorageContractError("Private artifact retrieval is not available.")
        return self._retrieve_artifact(metadata, workspace_id, self._private_get_object)

    def _retrieve_artifact(self, metadata: ObjectArtifactMetadata, workspace_id: str,
                           get_object: Callable[..., Mapping[str, object]]) -> bytes:
        self._require_workspace(metadata, workspace_id)
        private = metadata.owner_type in PRIVATE_OWNER_TYPES
        try:
            response = get_object(Bucket=self.bucket, Key=metadata.storage_key)
            body = response.get("Body")
            try:
                self._validate_remote_metadata(metadata, response)
                if hasattr(body, "read"):
                    content = body.read(metadata.size_bytes + 1) if private else body.read()
                else:
                    content = body
                content_bytes = bytes(content or b"")
            finally:
                if hasattr(body, "close"):
                    body.close()
        except ObjectStorageContractError:
            raise
        except Exception as exc:
            if _provider_object_missing_error(exc, private=private):
                raise ObjectStorageNotFoundError("Artifact is not available.") from exc
            raise ObjectStorageContractError("Artifact is not available.") from exc
        if len(content_bytes) != metadata.size_bytes or artifact_checksum(content_bytes) != metadata.checksum_sha256:
            raise ObjectStorageIntegrityError("Artifact integrity check failed.")
        return content_bytes

    def private_upload_exists(self, metadata: ObjectArtifactMetadata, *, workspace_id: str) -> bool:
        if metadata.owner_type != "quote_api_upload":
            raise ObjectStorageContractError("Private upload metadata is required.")
        return self._private_exists(metadata, workspace_id)

    def private_result_exists(self, metadata: ObjectArtifactMetadata, *, workspace_id: str) -> bool:
        if metadata.owner_type != "quote_api_result":
            raise ObjectStorageContractError("Private result metadata is required.")
        return self._private_exists(metadata, workspace_id)

    def _private_exists(self, metadata, workspace_id):
        self._require_workspace(metadata, workspace_id)
        try:
            response = self.client.head_object(Bucket=self.bucket, Key=metadata.storage_key)
        except Exception as exc:
            if _provider_object_missing_error(exc, private=True):
                return False
            raise ObjectStorageContractError("Artifact is not available.") from exc
        self._validate_remote_metadata(metadata, response)
        return True

    def delete_private_result(self, metadata: ObjectArtifactMetadata, *, workspace_id: str) -> None:
        self._require_workspace(metadata, workspace_id)
        if metadata.owner_type != "quote_api_result" or self._private_delete_object is None:
            raise ObjectStorageContractError("Private result deletion is not available.")
        # The maintenance owner has already observed and fenced the exact version.
        # No implicit HEAD or retry is allowed after its dispatch decision.
        try:
            self._private_delete_object(Bucket=self.bucket, Key=metadata.storage_key)
        except Exception as exc:
            raise ObjectStorageContractError("Artifact could not be deleted.") from exc

    def delete_artifact(self, metadata: ObjectArtifactMetadata, *, workspace_id: str) -> bool:
        self._require_workspace(metadata, workspace_id)
        if metadata.owner_type == "quote_api_result":
            raise ObjectStorageContractError("Private result deletion requires maintenance.")
        if metadata.owner_type == "quote_api_upload":
            if not self.private_upload_exists(metadata, workspace_id=workspace_id):
                return False
        elif not self.verify_metadata(metadata, workspace_id=workspace_id):
            raise ObjectStorageContractError("Artifact metadata verification failed.")
        try:
            self.client.delete_object(Bucket=self.bucket, Key=metadata.storage_key)
        except Exception as exc:
            raise ObjectStorageContractError("Artifact could not be deleted.") from exc
        return True

    def verify_metadata(self, metadata: ObjectArtifactMetadata, *, workspace_id: str) -> bool:
        if metadata.owner_type == "quote_api_result":
            return False
        try:
            self._require_workspace(metadata, workspace_id)
            response = self.client.head_object(Bucket=self.bucket, Key=metadata.storage_key)
            self._validate_remote_metadata(metadata, response)
            content_length = int(response.get("ContentLength") or 0)
            return content_length == metadata.size_bytes
        except Exception:
            return False


def object_artifact_key(
    *,
    workspace_id: str,
    owner_type: str,
    owner_id: str,
    artifact_kind: str,
    filename: str,
    checksum_sha256: str,
) -> str:
    safe_workspace = identity_segment(workspace_id, "")
    safe_owner_type = normalize_owner_type(owner_type)
    safe_owner_id = identity_segment(owner_id, "")
    safe_kind = safe_segment(artifact_kind, "")
    safe_filename = safe_segment(filename, "artifact.bin")
    safe_checksum = checksum_sha256 if re.fullmatch(r"[a-f0-9]{64}", checksum_sha256) else ""
    if not all((safe_workspace, safe_owner_id, safe_kind, safe_checksum)):
        raise ObjectStorageContractError("Artifact metadata is incomplete.")
    return "/".join(
        (
            "workspaces",
            safe_workspace,
            safe_owner_type,
            safe_owner_id,
            safe_kind,
            f"{safe_checksum[:16]}-{safe_filename}",
        )
    )


class InMemoryObjectStorageBackend:
    """Synthetic backend for tests and readiness evidence only."""

    backend_name = "synthetic-in-memory"

    def __init__(self) -> None:
        self._objects: dict[str, bytes] = {}
        self._metadata: dict[str, ObjectArtifactMetadata] = {}

    def readiness_probe(self) -> bool:
        return True

    def store_artifact(
        self,
        *,
        workspace_id: str,
        owner_type: str,
        owner_id: str,
        artifact_kind: str,
        filename: str,
        content_type: str,
        content: bytes,
    ) -> ObjectArtifactMetadata:
        if not content:
            raise ObjectStorageContractError("Artifact content is required.")
        checksum = artifact_checksum(content)
        key = object_artifact_key(
            workspace_id=workspace_id,
            owner_type=owner_type,
            owner_id=owner_id,
            artifact_kind=artifact_kind,
            filename=filename,
            checksum_sha256=checksum,
        )
        now = utc_timestamp()
        metadata = ObjectArtifactMetadata(
            workspace_id=canonical_identity(workspace_id),
            owner_type=normalize_owner_type(owner_type),
            owner_id=canonical_identity(owner_id),
            artifact_kind=safe_segment(artifact_kind, ""),
            filename=safe_segment(filename, "artifact.bin"),
            content_type=str(content_type or "application/octet-stream").strip() or "application/octet-stream",
            size_bytes=len(content),
            checksum_sha256=checksum,
            storage_key=key,
            created_at=now,
            updated_at=now,
        )
        if metadata.owner_type in PRIVATE_OWNER_TYPES and key in self._objects:
            raise ObjectStorageContractError("Artifact could not be stored.")
        self._objects[key] = bytes(content)
        self._metadata[key] = metadata
        return metadata

    def _require_workspace(self, metadata: ObjectArtifactMetadata, workspace_id: str) -> None:
        if metadata.workspace_id != canonical_identity(workspace_id):
            raise ObjectStorageContractError("Artifact is not available for this workspace.")

    def retrieve_artifact(self, metadata: ObjectArtifactMetadata, *, workspace_id: str) -> bytes:
        if metadata.owner_type == "quote_api_result":
            raise ObjectStorageContractError("Private artifact retrieval requires a private reader.")
        return self._retrieve_artifact(metadata, workspace_id)

    def retrieve_private_artifact(self, metadata: ObjectArtifactMetadata, *, workspace_id: str) -> bytes:
        if metadata.owner_type not in PRIVATE_OWNER_TYPES:
            raise ObjectStorageContractError("Private artifact retrieval is not available.")
        return self._retrieve_artifact(metadata, workspace_id)

    def _retrieve_artifact(self, metadata, workspace_id):
        self._require_workspace(metadata, workspace_id)
        content = self._objects.get(metadata.storage_key)
        if content is None:
            raise ObjectStorageNotFoundError("Artifact is not available.")
        if metadata.owner_type in PRIVATE_OWNER_TYPES:
            self._private_exists(metadata, workspace_id)
        if len(content) != metadata.size_bytes or artifact_checksum(content) != metadata.checksum_sha256:
            raise ObjectStorageIntegrityError("Artifact integrity check failed.")
        return bytes(content)

    def private_upload_exists(self, metadata: ObjectArtifactMetadata, *, workspace_id: str) -> bool:
        if metadata.owner_type != "quote_api_upload":
            raise ObjectStorageContractError("Private upload metadata is required.")
        return self._private_exists(metadata, workspace_id)

    def private_result_exists(self, metadata: ObjectArtifactMetadata, *, workspace_id: str) -> bool:
        if metadata.owner_type != "quote_api_result":
            raise ObjectStorageContractError("Private result metadata is required.")
        return self._private_exists(metadata, workspace_id)

    def _private_exists(self, metadata, workspace_id):
        self._require_workspace(metadata, workspace_id)
        observed = self._metadata.get(metadata.storage_key)
        if observed is None and metadata.storage_key not in self._objects:
            return False
        if observed is None or replace(observed, created_at=metadata.created_at,
                                       updated_at=metadata.updated_at) != metadata:
            raise ObjectStorageIntegrityError("Artifact metadata verification failed.")
        return True

    def delete_artifact(self, metadata: ObjectArtifactMetadata, *, workspace_id: str) -> bool:
        self._require_workspace(metadata, workspace_id)
        if metadata.owner_type == "quote_api_result":
            raise ObjectStorageContractError("Private result deletion requires maintenance.")
        if metadata.owner_type == "quote_api_upload" and not self.private_upload_exists(
                metadata, workspace_id=workspace_id):
            return False
        existed = metadata.storage_key in self._objects
        self._objects.pop(metadata.storage_key, None)
        self._metadata.pop(metadata.storage_key, None)
        return existed

    def delete_private_result(self, metadata: ObjectArtifactMetadata, *, workspace_id: str) -> None:
        if self.private_result_exists(metadata, workspace_id=workspace_id):
            self._objects.pop(metadata.storage_key)
            self._metadata.pop(metadata.storage_key)

    def verify_metadata(self, metadata: ObjectArtifactMetadata, *, workspace_id: str) -> bool:
        try:
            self.retrieve_artifact(metadata, workspace_id=workspace_id)
        except ObjectStorageContractError:
            return False
        return True
