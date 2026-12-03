"""Quote request and job states and the moves allowed between them.

The quote application service (`webapp/quote_service.py`) owns these transitions; the API
spec and the contract tests read them from here. Keys are in display order.
REQUEST_TRANSITIONS is the confirm-first table (the staff app's rule, published in v1).
A straight-through caller is priced without a confirm call (owner decision
INT-SQAG-202611270009): it never enters awaiting_confirmation.
"""
from types import MappingProxyType


REQUEST_TRANSITIONS = MappingProxyType({
    "drafting": ("awaiting_confirmation", "needs_input", "failed", "expired"),
    "awaiting_confirmation": ("drafting", "pricing", "generating", "expired"),
    "pricing": ("awaiting_confirmation", "needs_input", "failed", "expired"),
    "generating": ("completed", "needs_input", "failed", "expired"),
    "completed": ("drafting", "expired"),
    "needs_input": ("drafting", "expired"),
    "failed": ("drafting", "expired"),
    "expired": (),
})
JOB_TRANSITIONS = MappingProxyType({
    "queued": ("running", "failed"),
    "running": ("completed", "failed"),
    "completed": (),
    "failed": (),
})
STRAIGHT_THROUGH_TRANSITIONS = MappingProxyType({
    "drafting": ("pricing", "needs_input", "failed", "expired"),
    "awaiting_confirmation": (),
    "pricing": ("generating", "needs_input", "failed", "expired"),
    "generating": ("completed", "needs_input", "failed", "expired"),
    "completed": ("drafting", "expired"),
    "needs_input": ("drafting", "expired"),
    "failed": ("drafting", "expired"),
    "expired": (),
})
POLICY_TRANSITIONS = MappingProxyType({
    "confirm_first": REQUEST_TRANSITIONS,
    "straight_through": STRAIGHT_THROUGH_TRANSITIONS,
})
REQUEST_STATES = tuple(REQUEST_TRANSITIONS)
JOB_STATES = tuple(JOB_TRANSITIONS)
