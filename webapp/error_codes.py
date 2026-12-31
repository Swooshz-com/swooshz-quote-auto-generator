"""Every error code a person or a caller can be shown: the one list behind the API contract and the staff page.

A code names the kind of failure; the `ERR-` reference beside it names one occurrence. The same kind of failure
always carries the same code, in the v1 API and on the staff page. `docs/error-codes.md` lists where each shows.

Codes are chosen from typed causes only (a reason the server set itself, the job type, the HTTP status), never from
message text, an exception or anything a provider sent.
"""

from dataclasses import dataclass
from types import MappingProxyType
from typing import Any


@dataclass(frozen=True, slots=True)
class ErrorCode:
    """One published code. Its name and status never change once published."""

    name: str
    status: int | None  # None: no HTTP answer exists (the browser never got one).
    meaning: str
    in_api: bool = True


# API codes first, in the order the API spec shows them. The codes after them belong to the staff page only: the v1 API
# cannot return them, so they are not in its spec.
ERROR_CODES = MappingProxyType({code.name: code for code in (
    ErrorCode("INVALID_REQUEST", 400, "The request was not accepted as it was sent."),
    ErrorCode("AUTH_REQUIRED", 401, "Nobody is signed in, or the sign-in was not accepted or has ended."),
    ErrorCode("SCOPE_DENIED", 403, "The signed-in person or caller may not do this."),
    ErrorCode("CSRF_INVALID", 403, "The request could not be tied to this signed-in page."),
    ErrorCode("NOT_FOUND", 404, "The item does not exist, or is not visible to this person or caller."),
    ErrorCode("BASIS_STALE", 409, "The quote changed since this page or caller read it."),
    ErrorCode("IDEMPOTENCY_CONFLICT", 409, "The same request was already accepted."),
    ErrorCode("RESULT_NOT_READY", 409, "The work is done or running, but its result cannot be read yet."),
    ErrorCode("STATE_CONFLICT", 409, "The item is in a state that does not allow this now."),
    ErrorCode("RESULT_EXPIRED", 410, "The result was kept for its agreed time and is gone."),
    ErrorCode("UPLOAD_LIMIT_EXCEEDED", 413, "A file, or all files together, is over a size, count or page limit."),
    ErrorCode("UNSUPPORTED_MEDIA", 415, "The file is of a type that is not accepted here."),
    ErrorCode("DESIGN_REQUIRED", 422, "There is no booth design to quote from."),
    ErrorCode("NEEDS_INPUT", 422, "A detail or decision from a person is missing or not usable."),
    ErrorCode("PRICING_REFERENCE_UNAVAILABLE", 422, "The quote's pricing reference is missing, changed or needs review."),
    ErrorCode("RATE_LIMITED", 429, "Too many requests in a short time."),
    ErrorCode("QUOTA_EXCEEDED", 429, "The agreed amount of use is spent."),
    ErrorCode("ANALYSIS_FAILED", 502, "The AI did not give a usable answer."),
    ErrorCode("CAPACITY_UNAVAILABLE", 503, "Storage or another part of the service is not available now."),
    ErrorCode("RECOVERY_REQUIRED", 503, "Saved work must be recovered by support before this can go on."),
    ErrorCode("CONNECTION_LOST", None, "The browser got no answer: offline, or the connection dropped.", in_api=False),
    ErrorCode("FILE_UNREADABLE", 422, "The chosen file could not be read.", in_api=False),
    ErrorCode("PROFILE_UNAVAILABLE", 404, "The quote's company profile was deleted or is not available.", in_api=False),
    ErrorCode("EXPORT_FAILED", 500, "The Excel or PDF could not be made.", in_api=False),
    ErrorCode("INTERNAL_ERROR", 500, "An unexpected failure in the app; the reference finds it in the log.", in_api=False),
)})

# What the v1 contract publishes: code to HTTP status, in display order.
API_ERROR_STATUS = MappingProxyType({code.name: code.status for code in ERROR_CODES.values() if code.in_api})

# Reasons the server sets itself (a storage reason, a refusal category, a result's reason), by the code staff see.
REASON_CODES = MappingProxyType({
    "images_missing": "DESIGN_REQUIRED",
    "stored_files_missing": "DESIGN_REQUIRED",
    "no_quote_basis": "DESIGN_REQUIRED",
    # model_intake's codes for the 3D file of a staff quote.
    "staff_model_not_held": "DESIGN_REQUIRED",
    "staff_file_unsupported": "UNSUPPORTED_MEDIA",
    "staff_model_page_only": "UNSUPPORTED_MEDIA",
    "staff_model_no_pictures": "DESIGN_REQUIRED",
    "staff_one_model": "UPLOAD_LIMIT_EXCEEDED",
    "staff_model_too_large": "UPLOAD_LIMIT_EXCEEDED",
    "converter_busy": "CAPACITY_UNAVAILABLE",
    "converter_failed": "CAPACITY_UNAVAILABLE",
    "converter_missing": "UNSUPPORTED_MEDIA",
    "model_unsupported": "UNSUPPORTED_MEDIA",
    "model_needs_converter": "UNSUPPORTED_MEDIA",
    "model_too_large": "UPLOAD_LIMIT_EXCEEDED",
    "model_too_complex": "UPLOAD_LIMIT_EXCEEDED",
    "package_too_large": "UPLOAD_LIMIT_EXCEEDED",
    "model_incomplete": "FILE_UNREADABLE",
    "model_mismatch": "FILE_UNREADABLE",
    "model_unreadable": "FILE_UNREADABLE",
    "model_scale": "FILE_UNREADABLE",
    "package_unsafe": "FILE_UNREADABLE",
    "package_unreadable": "FILE_UNREADABLE",
    "package_mismatch": "FILE_UNREADABLE",
    "package_units": "FILE_UNREADABLE",
    "package_ambiguous": "FILE_UNREADABLE",
    "package_duplicate_pictures": "FILE_UNREADABLE",
    "image_limit": "UPLOAD_LIMIT_EXCEEDED",
    "quote_details_missing": "NEEDS_INPUT",
    "known_details_invalid": "NEEDS_INPUT",
    "exchange_rate_invalid": "NEEDS_INPUT",
    "quote_too_long": "NEEDS_INPUT",
    "pricing_selection_invalid": "NEEDS_INPUT",
    "generation_validation_failed": "NEEDS_INPUT",
    "quote_line_does_not_fit": "NEEDS_INPUT",
    "pricing_reference_name_taken": "NEEDS_INPUT",
    "profile_logo_refused": "NEEDS_INPUT",
    "pricing_reference_invalid": "PRICING_REFERENCE_UNAVAILABLE",
    "pricing_reference_unavailable": "PRICING_REFERENCE_UNAVAILABLE",
    "commercial_review_required": "PRICING_REFERENCE_UNAVAILABLE",
    "pricing_reference_missing": "PRICING_REFERENCE_UNAVAILABLE",
    "quote_draft_stale": "BASIS_STALE",
    "superseded_generation": "STATE_CONFLICT",
    "job_resume_invalid": "STATE_CONFLICT",
    "profile_invalid": "PROFILE_UNAVAILABLE",
    "profile_unavailable": "PROFILE_UNAVAILABLE",
    "profile_layout_unavailable": "PROFILE_UNAVAILABLE",
    "workspace_profile_missing_or_unavailable": "PROFILE_UNAVAILABLE",
    "object_draft_recovery_required": "RECOVERY_REQUIRED",
    "basis_chat_reply_unusable": "ANALYSIS_FAILED",
})

# The code a failed job has when nothing more exact is known.
JOB_CODES = MappingProxyType({
    "draft": "ANALYSIS_FAILED",
    "basis_chat": "ANALYSIS_FAILED",
    "generate": "EXPORT_FAILED",
    "generate_pdf": "EXPORT_FAILED",
})

# The code an HTTP status has when nothing more exact is known.
STATUS_CODES = MappingProxyType({
    400: "INVALID_REQUEST", 401: "AUTH_REQUIRED", 403: "SCOPE_DENIED", 404: "NOT_FOUND", 409: "STATE_CONFLICT",
    410: "RESULT_EXPIRED", 413: "UPLOAD_LIMIT_EXCEEDED", 415: "UNSUPPORTED_MEDIA", 422: "NEEDS_INPUT",
    429: "RATE_LIMITED", 502: "CAPACITY_UNAVAILABLE", 503: "CAPACITY_UNAVAILABLE",
})

_FAILED_STATUSES = MappingProxyType({
    "failed": "INTERNAL_ERROR", "blocked": "INVALID_REQUEST", "conflict": "STATE_CONFLICT",
})


def known_code(value: Any) -> str:
    """The code when it is on the list, else nothing: an unlisted value is never passed on."""
    return value if isinstance(value, str) and value in ERROR_CODES else ""


def status_code(status: int) -> str:
    """The code for an HTTP failure status; every 5xx without its own line is an unexpected failure."""
    return STATUS_CODES.get(status) or ("INTERNAL_ERROR" if status >= 500 else "INVALID_REQUEST")


def reason_code(*reasons: Any) -> str:
    """The code for the first reason on the list, else nothing."""
    return next((REASON_CODES[reason] for reason in reasons if isinstance(reason, str) and reason in REASON_CODES), "")


def is_failure(payload: Any, status: int = 200) -> bool:
    """True for a staff answer that tells a person something failed (the v1 API has its own `error` object)."""
    if not isinstance(payload, dict):
        return False
    says_why = bool(payload.get("errors")) or (isinstance(payload.get("error"), str) and bool(payload["error"]))
    return says_why and (status >= 400 or payload.get("status") in _FAILED_STATUSES)


def failure_code(payload: dict[str, Any], status: int = 200, job_type: Any = "") -> str:
    """The listed code for one failing staff answer, from its typed cause outwards."""
    cause = (
        known_code(payload.get("error_code"))
        or reason_code(payload.get("reason_code"), payload.get("reason"), payload.get("failure_code"),
                       payload.get("error_code"))
        or ("PRICING_REFERENCE_UNAVAILABLE" if payload.get("quoteCommercialReview") else "")
        or ("UPLOAD_LIMIT_EXCEEDED" if payload.get("limit_message") else "")
        or ("IDEMPOTENCY_CONFLICT" if payload.get("idempotent_replay") is True else "")
    )
    if cause:
        return cause
    if payload.get("status") == "failed" and status in {200, 500, 502}:
        job_code = JOB_CODES.get(job_type if isinstance(job_type, str) else "")
        if job_code:
            return job_code
    if status >= 400:
        return status_code(status)
    return _FAILED_STATUSES.get(payload.get("status"), "INTERNAL_ERROR")


def coded_answer(payload: Any, status: int = 200, operation: str = "") -> Any:
    """The staff answer with its `error_code`, on a failing job's nested result too; anything else unchanged.

    `operation` is the job type a direct route runs, for an answer that does not name one.
    """
    if not isinstance(payload, dict):
        return payload
    job_type = payload.get("type") if payload.get("type") in JOB_CODES else operation
    nested = payload.get("result")
    coded = payload
    nested_code = ""
    if is_failure(nested):
        nested_code = failure_code(nested, 200, job_type)
        coded = {**payload, "result": {**nested, "error_code": nested_code}}
    if not is_failure(payload, status):
        return coded
    # A job and its result are one failure, so they carry one code: the result knows the cause.
    return {**coded, "error_code": known_code(payload.get("error_code")) or nested_code or failure_code(payload, status, job_type)}
