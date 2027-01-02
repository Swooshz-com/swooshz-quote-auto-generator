"""Write docs/plan-limits.md from the list of plan limits, or check it is current.

    python scripts/build_plan_limits_page.py           # rewrite the page
    python scripts/build_plan_limits_page.py --check   # exit 1 if the committed page is stale

Edit webapp/plan_limits.py, or the code that owns a safety limit, never the page. Its reader is the owner, on a phone:
plain names first, short lists, no tables.
"""
import argparse
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import quote_template  # noqa: E402
from webapp import (  # noqa: E402
    api_spec, draft_input_budget, internal_password_auth, model_intake, plan_limits, quote_api_composition, server,
)

PAGE_PATH = ROOT / "docs" / "plan-limits.md"

INTRO = """# Plan limits

<!-- Made by scripts/build_plan_limits_page.py from webapp/plan_limits.py and the code that owns each safety limit.
Do not edit by hand: change the source and run python scripts/build_plan_limits_page.py. -->

Everything a purchased plan could change in this app, with what it is today.

- There are no plans yet: every workspace has the values below.
- "Can be" is how far a plan could go. The higher end is the safe maximum, and no plan may pass it.
- To change a value, ask for it by its name here. It is changed in one place in the code, and this page follows.
"""


def whole(number: int, size: int, unit: str) -> str:
    """`number` counted in `size`; refuses to round, as the page would then state another limit."""
    if number % size:
        raise ValueError(f"{number} is no whole number of {unit}")
    return f"{number // size:,} {unit}"


def mib(number: int) -> str:
    return whole(number, 1024 * 1024, "MiB")


def limit_lines(limit: plan_limits.PlanLimit) -> list[str]:
    if limit.kept:
        lines = [f"- **Today:** {limit.value:,} {limit.unit} for each {limit.per}",
                 f"- **Can be:** {limit.least:,} to {limit.most:,}"]
    else:
        lines = ["- **Today:** no maximum, and nothing in the app keeps to one yet",
                 f"- **Would count for:** each {limit.per}, in {limit.unit}"]
    lines.append(f"- **What counts:** {limit.meaning}")
    if limit.why_most:
        lines.append(f"- **Why no more:** {limit.why_most}")
    if limit.setting:
        lines.append(f"- **Server setting:** `{limit.setting}` changes it for the whole server")
    return [f"### {limit.name}", "", *lines, f"- **Key:** `{limit.key}`", ""]


def switch_lines(switch: plan_limits.PlanSwitch) -> list[str]:
    return [f"### {switch.name}", "", f"- **Today:** {switch.today}", f"- **What it is:** {switch.meaning}",
            f"- **Switched by:** {switch.switched_by}", f"- **Key:** `{switch.key}`", ""]


def safety_lines() -> list[str]:
    """Each limit as its owner has it now, so a changed constant reaches the page."""
    rates = server.POST_RATE_LIMITS
    api = api_spec.current_limits()
    design = max(kind.max_bytes for kind in model_intake.STAFF_DESIGN_FORMATS.values())
    groups = {
        "Size of one file": [
            f"Picture: {mib(server.MAX_IMAGE_BYTES)}",
            f"PDF: {mib(server.MAX_PDF_BYTES)}",
            f"3D file: {mib(design)}, and one on a quote",
            f"Pricing reference file: {mib(server.MAX_PRICING_REFERENCE_BYTES)}",
            f"Logo on a quote: {mib(server.MAX_QUOTE_LOGO_BYTES)}",
            f"Logo of a company profile: {mib(server.MAX_PROFILE_LOGO_BYTES)}",
            f"Sent through the Quotation API: picture {mib(api['image_bytes'])}, PDF {mib(api['pdf_bytes'])}, "
            f"3D file {mib(api['design_model_bytes'])}",
        ],
        "Inside one quote, template or pricing reference": [
            f"Text of a Quote Basis: {mib(server.AUTHORITATIVE_BASIS_MAX_TEXT_BYTES)}",
            f"Blocks in a quote template: {quote_template.MAX_BLOCKS}",
            f"Columns in a template's item table: {quote_template.MAX_TABLE_COLUMNS}",
            f"Pictures in a pricing reference: {server.MAX_PRICING_REFERENCE_VISUALS}, and "
            f"{server.MAX_PRICING_REFERENCE_VISUALS_PER_ITEM} for one item",
        ],
        "Requests a minute, against abuse": [
            f"Sign-in tries: {rates['/login']}",
            f"Analyses, chat messages and Excel runs together: {rates['/api/jobs']}",
            f"Quote saves: {rates['/api/quote-sessions']}, counted for each person",
            f"Pricing reference imports: {rates['/api/settings/pricing-references/import-preview']}",
            f"Quote template previews: {rates['/api/settings/quote-templates/preview']}",
            f"Everything else: its own number, from {min(rates.values())} to {max(rates.values())}",
            "All but the quote saves count for each internet address, so an office shares them",
        ],
        "Work on the server": [
            f"Times one analysis may send to the AI: {draft_input_budget.MAX_DRAFT_BATCH_CALLS}",
            f"Quotation API jobs running at once on the server: 1 to {quote_api_composition.MAX_RUNNING_LIMIT}, "
            "by a server setting",
        ],
        "Signing in": [
            "With a staff password: signed out after "
            f"{whole(internal_password_auth.INTERNAL_SESSION_IDLE_SECONDS, 86400, 'days')} without use",
            f"Through the Swooshz Platform: {whole(server.SESSION_COOKIE_MAX_AGE_SECONDS, 3600, 'hours')} at most",
            f"People with a staff password: {internal_password_auth.MAX_INTERNAL_IDENTITIES}",
        ],
    }
    return [line for name, items in groups.items()
            for line in (f"### {name}", "", *(f"- {item}" for item in items), "")]


def render() -> str:
    kept = [line for limit in plan_limits.LIMITS if limit.kept for line in limit_lines(limit)]
    unkept = [line for limit in plan_limits.LIMITS if not limit.kept for line in limit_lines(limit)]
    lines = [
        INTRO,
        "## Limits the app keeps to", "", *kept,
        "## No maximum yet", "",
        "These can be limited one day, each when a plan first needs it. Until the app can keep to a maximum, the list "
        "refuses a number here, so that no plan promises one that does not hold.", "", *unkept,
        "## On or off", "",
        "A plan could have these or not. No workspace has a switch of its own yet.", "",
        *(line for switch in plan_limits.SWITCHES for line in switch_lines(switch)),
        "## Safety limits no plan changes", "",
        "These keep the app safe or working. They are here because staff, or a system that uses the Quotation API, can "
        "meet them.", "", *safety_lines(),
        "## Not on this list", "",
        "- **Number of staff:** the Swooshz Platform decides who belongs to a workspace.",
        "- **How long quotes are kept:** the app deletes no saved quote because of its age, and no plan should.",
        "- **Plan names, prices and credits:** they belong to the Swooshz Platform.",
    ]
    return "\n".join(lines) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="fail if the committed page differs")
    args = parser.parse_args(argv)
    text = render()
    if args.check:
        if not PAGE_PATH.exists() or PAGE_PATH.read_text(encoding="utf-8") != text:
            print("Stale: docs/plan-limits.md differs from the list. Run: python scripts/build_plan_limits_page.py",
                  file=sys.stderr)
            return 1
        print("Plan limits page is current.")
        return 0
    PAGE_PATH.write_text(text, encoding="utf-8", newline="\n")
    print("Wrote docs/plan-limits.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
