"""Immutable, server-derived quote authority; never a client payload or session."""

from dataclasses import dataclass, field
from typing import Callable

from webapp.api_catalogue import CALLER_POLICIES, CATALOGUE


QUOTE_OPERATIONS = CATALOGUE.names()
QUOTE_READ_OPERATIONS = CATALOGUE.names(scope="quote.read")


@dataclass(frozen=True, slots=True)
class QuoteContext:
    auth_mode: str
    owner_subject: str
    tenant_id: str
    workspace_id: str
    caller_id: str
    auth_revision: str
    operations: frozenset[str]
    projection: str
    authority_revision: str
    authority_snapshot: tuple[tuple[str, str], ...]
    request_reference: str
    # The caller key's fixed policy (sqag_quote_api_caller_grants); staff always confirm first.
    caller_policy: str = "confirm_first"
    # Takes this service call off its address's admission count, once. The quote service calls it when the
    # caller's own quota bounds the call; uncalled or None (staff), the call stays counted.
    uncount: Callable[[], None] | None = field(default=None, compare=False, repr=False)

    def __post_init__(self):
        if self.auth_mode not in {"staff", "service"}:
            raise ValueError("Invalid quote authority")
        for value in (self.owner_subject, self.tenant_id, self.workspace_id, self.caller_id,
                      self.auth_revision, self.authority_revision, self.request_reference):
            if type(value) is not str or not value or len(value) > 512:
                raise ValueError("Incomplete quote authority")
        # Copy collections so a caller cannot mutate authority after admission.
        operations = frozenset(self.operations)
        snapshot = tuple(tuple(pair) for pair in self.authority_snapshot)
        if not operations <= QUOTE_OPERATIONS or any(
            len(pair) != 2 or any(type(v) is not str or not v or len(v) > 512 for v in pair)
            for pair in snapshot
        ):
            raise ValueError("Invalid quote authority")
        if self.caller_policy not in CALLER_POLICIES or (
                self.auth_mode == "staff" and self.caller_policy != "confirm_first"):
            raise ValueError("Invalid quote authority")
        expected = "CustomerEstimateView" if self.auth_mode == "service" else "staff_internal"
        if self.projection != expected:
            raise ValueError("Invalid quote projection")
        object.__setattr__(self, "operations", operations)
        object.__setattr__(self, "authority_snapshot", snapshot)

    def owns(self, *, auth_mode: str, tenant_id: str, workspace_id: str,
             owner_subject: str, caller_id: str) -> bool:
        """Exact conjunctive boundary for future context-required repositories.

        This predicate does not load a resource, validate expiry or grant access.
        Repositories must include these keys AND resource ID in their lookup.
        """
        return (self.auth_mode, self.tenant_id, self.workspace_id, self.owner_subject, self.caller_id) == (
            auth_mode, tenant_id, workspace_id, owner_subject, caller_id)
