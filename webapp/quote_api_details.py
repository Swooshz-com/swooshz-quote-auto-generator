"""Quote details for a Quotation API request: who the estimate is from and who it is for.

The company name, header, signature and quote text come from the client's captured profile (the
request's own `profile_id`, read from the request's own workspace; never a default or another
workspace). The client and project come from the create call's optional `client` and `project`
fields; a detail the caller left out shows as "To be confirmed". The quote date is the day the
request was admitted (Singapore time) and the project number is the request id (owner decision
INT-SQAG-202612140018 Q4 A).

A profile that is gone, not readable by the service, or short of a detail every quote needs raises
QuoteDetailsUnavailable, which the feature steps turn into PRICING_REFERENCE_UNAVAILABLE before any
paid call. A database that cannot be read raises its own error, so an outage is never taken for a
missing profile.
"""
from __future__ import annotations

import datetime as dt
from typing import Any, Callable

from webapp.api_catalogue import CREATE_DETAILS
from webapp.quote_service import RequestRecord, ServiceError
from webapp.quote_steps import QuoteDetailsUnavailable, service_session_view

TO_BE_CONFIRMED = "To be confirmed"
_MULTILINE = frozenset({("client", "address")})
_FROM_PROFILE = ("company", "quote_text", "signature")


def create_details(body: dict[str, Any]) -> dict[str, dict[str, str]] | None:
    """The client and project details a create body gave, checked; None when it gave none.

    The body already passed the create schema, so every value is text. INVALID_REQUEST refuses blank
    or over-long text and characters a workbook cannot hold (an address may have line breaks)."""
    given = {}
    for section, limits in CREATE_DETAILS.items():
        values = {}
        for name, text in (body.get(section) or {}).items():
            lines = (section, name) in _MULTILINE
            if (not text.strip() or len(text) > limits[name]
                    or any((ord(char) < 32 and not (lines and char == "\n")) or ord(char) == 127
                           or 0xD800 <= ord(char) <= 0xDFFF or ord(char) in (0xFFFE, 0xFFFF) for char in text)):
                raise ServiceError("INVALID_REQUEST")
            values[name] = text
        if values:
            given[section] = values
    return given or None


class ServiceQuoteDetails:
    """The `quote_details` source `FeatureSteps` calls for each step of a service request."""

    def __init__(self, *, read_profile: Callable[[RequestRecord], dict[str, Any] | None],
                 with_profile: Callable[[dict[str, Any], dict[str, Any]], dict[str, Any]],
                 missing: Callable[[dict[str, Any]], list[str]], timezone: dt.tzinfo):
        self._read_profile = read_profile
        self._with_profile = with_profile
        self._missing = missing
        self._timezone = timezone

    @classmethod
    def from_server(cls, server) -> "ServiceQuoteDetails":
        def read_profile(request):
            storage = server.app_storage_for_auth_session(service_session_view(request))
            return storage.profile_detail(request.profile_id, source="company")

        return cls(read_profile=read_profile, with_profile=server.payload_with_profile_defaults,
                   missing=server.quote_detail_missing_fields, timezone=server.SGT)

    def __call__(self, request: RequestRecord) -> dict[str, Any]:
        if request.auth_mode != "service":
            raise QuoteDetailsUnavailable()
        profile = self._read_profile(request)
        if profile is None:
            raise QuoteDetailsUnavailable()
        given = (request.json("inputs_json") or {}).get("quote_details") or {}
        details = {section: {name: (given.get(section) or {}).get(name) or TO_BE_CONFIRMED for name in limits}
                   for section, limits in CREATE_DETAILS.items()}
        details["quote_date"] = dt.datetime.fromtimestamp(request.created_at, self._timezone).date().isoformat()
        details["project_number"] = request.request_id
        resolved = self._with_profile(details, profile)
        details.update({section: resolved[section] for section in _FROM_PROFILE
                        if isinstance(resolved.get(section), dict)})
        # Everything else is filled above, so a gap here is the profile's.
        if self._missing({**details, "pricing_reference_id": request.pricing_reference_id,
                          "pricing_reference_source": "company"}):
            raise QuoteDetailsUnavailable()
        return details
