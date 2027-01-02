"""The one list of what a purchased plan could change: every limit with its value, range and meaning, and every switch (#884).

To change a number, change it here and run `python scripts/build_plan_limits_page.py`, which writes `docs/plan-limits.md`.
The code that keeps to a limit takes its number from here. Limits that keep the app safe or working, which no plan may
change, stay with the code that owns them. No plan names, prices or credits: the Swooshz Platform owns those.

Standard library only, and nothing of the app, so any part of the app can read it.
"""
from __future__ import annotations

from dataclasses import dataclass


PER = frozenset({
    "workspace", "workspace each month", "workspace each day (UTC)", "workspace each minute",
    "API key each minute", "quote", "pricing reference",
})


@dataclass(frozen=True)
class PlanLimit:
    """One limit. It cannot be made with a number outside its range, or with one that nothing would keep to."""

    key: str
    name: str
    meaning: str
    per: str
    unit: str
    value: int | None  # None: no maximum
    least: int
    most: int | None = None  # the safe maximum no plan may pass; None: none is known
    why_most: str = ""
    setting: str = ""  # the server setting that changes it for the whole server, if any
    kept: bool = True  # False: recorded only, nothing in the app keeps to it yet

    def __post_init__(self) -> None:
        if self.per not in PER:
            raise ValueError(f"{self.key}: {self.per!r} is not something a limit counts for")
        if self.value is None:
            if self.most is not None:
                raise ValueError(f"{self.key}: has a safe maximum, so it needs a number")
            return
        if not self.kept:
            raise ValueError(f"{self.key}: cannot be given a number while nothing in the app keeps to it")
        if type(self.value) is not int or self.value < self.least or (self.most is not None and self.value > self.most):
            raise ValueError(f"{self.key}: {self.value!r} is outside its range")


@dataclass(frozen=True)
class PlanSwitch:
    """Something a plan could have on or off. Recorded only: no workspace has a switch of its own."""

    key: str
    name: str
    meaning: str
    today: str
    switched_by: str


_API_MOST = "The database refuses more, so a higher number needs a database change."

LIMITS = (
    PlanLimit(
        "quote_templates", "Saved quote templates",
        "All templates a workspace keeps at one time; the built-in Standard is not counted. Deleting one makes room. "
        "At the limit, only adding or copying a template is refused.",
        "workspace", "templates", 10, 0, 100, "The server refuses a setting above it.",
        setting="SQAG_QUOTE_TEMPLATE_LIMIT"),
    PlanLimit(
        "files_per_quote", "Reference files", "Pictures and PDFs on one quote, and its 3D file.",
        "quote", "files", 8, 1, 8, "What the AI can read in one analysis is worked out from it."),
    PlanLimit(
        "pdf_pages_per_quote", "PDF pages", "The pages of all PDFs on one quote, added up.",
        "quote", "pages", 96, 1, 96, "One analysis may send only so much to the AI."),
    PlanLimit(
        "upload_mib_per_quote", "Size of all reference files", "All reference files on one quote, added up.",
        "quote", "MiB", 128, 1, 128, "The server holds them in memory while it works."),
    PlanLimit(
        "price_list_rows", "Rows in a pricing reference",
        "All rows of one pricing reference. An import leaves out the rows above the limit and lists them as skipped.",
        "pricing reference", "rows", 500, 1, 500, "Every analysis reads the whole pricing reference."),
    PlanLimit(
        "api_requests_per_day", "Quotation API requests a day",
        "New quotes and new drafts asked for through the Quotation API. It counts for each API customer, and each of "
        "those belongs to one workspace.",
        "workspace each day (UTC)", "requests", 100, 1, 100, _API_MOST),
    PlanLimit(
        "api_requests_per_minute", "New Quotation API quotes a minute",
        "New quotes asked for through the Quotation API, counted the same way.",
        "workspace each minute", "requests", 15, 1, 15, _API_MOST),
    PlanLimit(
        "api_jobs_at_once", "Quotation API jobs at once",
        "Jobs of the Quotation API that wait or run at the same time, counted the same way.",
        "workspace", "jobs", 2, 1, 2, "The owner has approved no more so far."),
    PlanLimit(
        "api_reads_per_minute", "Quotation API reads a minute",
        "How often one API key may ask for a status, a result or a file.",
        "API key each minute", "reads", 120, 1, 120, _API_MOST),
    PlanLimit(
        "saved_quotes", "Saved quotes",
        "All quotes a workspace keeps at one time, not new quotes a month. Deleting one makes room.",
        "workspace", "quotes", None, 1, kept=False),
    PlanLimit(
        "company_profiles", "Company profiles", "All company profiles a workspace keeps at one time, shared and private.",
        "workspace", "profiles", None, 1, kept=False),
    PlanLimit(
        "price_lists", "Pricing references", "All pricing references a workspace keeps at one time.",
        "workspace", "pricing references", None, 1, kept=False),
    PlanLimit(
        "ai_uses", "AI uses",
        "One press that uses the AI is one use, big or small. An uploaded quote template counts only when the upload "
        "works. The Swooshz Platform decides what happens when they run out.",
        "workspace each month", "uses", None, 0, kept=False),
    PlanLimit(
        "storage_mib", "Space for stored files", "All files a workspace has stored, added up.",
        "workspace", "MiB", None, 1, kept=False),
)

SWITCHES = (
    PlanSwitch("quotation_api", "Quotation API", "Other systems ask for quotes without the app's screens.", "off",
               "a server setting, then one entry for each workspace"),
    PlanSwitch("design_files", "3D files on a quote", "Staff add a 3D file beside pictures and PDFs.",
               "on; the kinds that must be converted first only where the converter is set up", "server settings"),
    PlanSwitch("price_list_ai_import", "AI reading of an imported pricing reference",
               "The AI sorts an imported file into rows and adds the words lines are matched by.",
               "on where the AI is set up", "server settings"),
    PlanSwitch("template_upload", "Quote template from an uploaded Excel",
               "The AI makes a quote template from a customer's own Excel file.", "not built yet", "nothing yet"),
)

_BY_KEY = {limit.key: limit for limit in LIMITS}


def limit(key: str) -> PlanLimit:
    return _BY_KEY[key]
