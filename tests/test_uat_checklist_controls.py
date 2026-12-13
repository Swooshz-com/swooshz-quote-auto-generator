"""The release UAT checklist control check (scripts/check_uat_checklist_controls.py).

The check itself runs on the repository in the fast `Release UAT checklist controls` CI job;
these tests run it on small synthetic pages.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = PROJECT_ROOT / "scripts" / "check_uat_checklist_controls.py"

sys.path.insert(0, str(PROJECT_ROOT / "scripts"))
import check_uat_checklist_controls as checker  # noqa: E402

HEADER = "| Line | Do | Expect | Who | Width | Eye | Controls |\n| --- | --- | --- | --- | --- | --- | --- |\n"

# A small page modelled on the app: a step rail, a feedback form and a Dashboard panel template.
PAGE = """<nav>
  <button class="rail-button" type="button" data-side-panel="images">Upload</button>
  <button class="rail-button" type="button" id="customerDetailsButton" data-side-panel="customer">Customer</button>
</nav>
<form id="feedbackForm">
  <input id="feedbackShortTitle" type="text">
  <button class="primary-button" type="submit">Send feedback</button>
</form>
<a href="/privacy">Privacy Notice</a>
"""
SCRIPT_JS = """function panel(session) {
  return `<button class="secondary-button" type="button" data-dashboard-panel-action="duplicate-session" data-quote-session-id="${session.id}">Duplicate Quote</button>
    <article class="dashboard-session-card" data-quote-session-id="${session.id}" role="button" tabindex="0"></article>`;
}
function editorButtons(draft) {
  return [qtNode("button", { type: "button", id: "qtAddColumn", class: "secondary-button", onclick: () => draft.add() }, ["Add column"])];
}
"""
LINES = (
    ("UP-01", "`[data-side-panel=\"images\"]`, `#customerDetailsButton`"),
    ("FB-01", "`#feedbackForm`, `#feedbackShortTitle`"),
    ("DB-08", "`[data-quote-session-id]`, `[data-dashboard-panel-action=\"duplicate-session\"]`"),
    ("QT-04", "`#qtAddColumn`"),
    ("SI-06", "`/privacy`"),
)


# The feedback form's submit button has no id, data attribute or own class: only its form names it,
# so it is pinned by kind like the app's own form-only controls.
FORM_KIND = "<button> named only by its form #feedbackForm in webapp/static/index.html"
BASE_ALLOWLIST = {"unnamed": {FORM_KIND: {"count": 1, "reason": "The feedback form's submit button."}}}


def checklist(*rows: tuple[str, str]) -> str:
    return HEADER + "".join(f"| {line_id} | Do it. | It works. | B | D | | {controls} |\n" for line_id, controls in rows)


class SyntheticRepo:
    """A throwaway repository root with the files the check reads."""

    def __init__(self, html: str, js: str, uat: str, allowlist: dict | None = None):
        self._dir = tempfile.TemporaryDirectory()
        self.root = Path(self._dir.name)
        (self.root / "webapp" / "static").mkdir(parents=True)
        (self.root / "docs").mkdir()
        (self.root / "webapp" / "static" / "index.html").write_text(html, encoding="utf-8")
        (self.root / "webapp" / "static" / "app.js").write_text(js, encoding="utf-8")
        (self.root / "docs" / "internal-uat.md").write_text(uat, encoding="utf-8")
        if allowlist is not None:
            (self.root / "docs" / "internal-uat-controls-allowlist.json").write_text(json.dumps(allowlist), encoding="utf-8")

    def run(self) -> subprocess.CompletedProcess[str]:
        return subprocess.run([sys.executable, "-I", str(SCRIPT), "--root", str(self.root)], capture_output=True, text=True, check=False)

    def close(self) -> None:
        self._dir.cleanup()


class CheckTestCase(unittest.TestCase):
    def run_check(self, html: str = PAGE, js: str = SCRIPT_JS, uat: str | None = None, allowlist: dict | None = None):
        merged = {section: dict(entries) for section, entries in BASE_ALLOWLIST.items()}
        for section, entries in (allowlist or {}).items():
            merged.setdefault(section, {}).update(entries)
        repo = SyntheticRepo(html, js, checklist(*LINES) if uat is None else uat, merged)
        self.addCleanup(repo.close)
        return repo.run()

    def assertFailsNaming(self, result: subprocess.CompletedProcess[str], text: str) -> None:
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(text, result.stdout)


class BaselineTests(CheckTestCase):
    def test_synthetic_page_with_every_control_listed_passes(self):
        result = self.run_check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        # Review R2-L2: pinned controls are counted apart from named ones.
        self.assertIn("names all 7 app controls the check can name; 1 more is pinned by kind", result.stdout)

    def test_unlisted_button_on_a_synthetic_page_fails(self):
        html = PAGE + '<button type="button" id="exportButton">Export</button>\n'
        self.assertFailsNaming(self.run_check(html=html), "Unlisted control #exportButton (webapp/static/index.html:10)")

    def test_checklist_name_the_app_no_longer_has_fails(self):
        uat = checklist(*LINES, ("XX-01", "`#oldButton`, `[data-gone-action]`"))
        result = self.run_check(uat=uat)
        self.assertFailsNaming(result, "Stale control #oldButton on line XX-01")
        self.assertIn("Stale control [data-gone-action] on line XX-01", result.stdout)
        # A name the app no longer has is stale, not also a listing that names no control.
        self.assertNotIn("is no control's name", result.stdout)


class MostSpecificNameTests(CheckTestCase):
    """Review probes A to C: a name a control merely carries never covers it."""

    def test_probe_a_new_panel_action_carrying_a_listed_quote_id_fails(self):
        js = SCRIPT_JS.replace(
            ">Duplicate Quote</button>",
            '>Duplicate Quote</button>\n    <button type="button" data-dashboard-panel-action="archive-session" data-quote-session-id="${session.id}">Archive quote</button>',
        )
        self.assertFailsNaming(self.run_check(js=js), 'Unlisted control [data-dashboard-panel-action="archive-session"]')

    def test_probe_b_new_field_with_an_id_inside_a_listed_form_fails(self):
        html = PAGE.replace('<input id="feedbackShortTitle" type="text">', '<input id="feedbackShortTitle" type="text">\n  <input id="feedbackPhoneNumber" type="tel">')
        self.assertFailsNaming(self.run_check(html=html), "Unlisted control #feedbackPhoneNumber")

    def test_probe_c_new_step_button_with_its_own_id_fails(self):
        html = PAGE.replace("</nav>", '  <button class="rail-button" type="button" id="approvalButton" data-side-panel="approval">Approval</button>\n</nav>')
        self.assertFailsNaming(self.run_check(html=html), "Unlisted control #approvalButton")

    def test_action_value_needs_its_own_listing(self):
        uat = checklist(*LINES[:2], ("DB-08", "`[data-quote-session-id]`, `[data-dashboard-panel-action]`"), *LINES[3:])
        self.assertFailsNaming(self.run_check(uat=uat), 'Unlisted control [data-dashboard-panel-action="duplicate-session"]')

    def test_shared_style_class_does_not_name_a_control(self):
        # A control in a form is never named by its class or by its form: the submit button is pinned by kind,
        # and .primary-button names no control even where no better-named control wears it.
        controls = checker.app_controls({"index.html": PAGE})
        self.assertNotIn((".primary-button",), [c.names for c in controls])
        self.assertNotIn(("#feedbackForm",), [c.names for c in controls])
        self.assertIn("<button> named only by its form #feedbackForm in index.html", [c.kind for c in controls])


class SharedNameTests(CheckTestCase):
    """Review round 2 R2-M1 (probes N1 to N7) and R2-L1 (probe N8): a shared name never covers a new control."""

    def test_n1_editor_field_with_a_new_fixed_value_fails(self):
        js = SCRIPT_JS.replace(
            '["Add column"])];',
            '["Add column"]), qtNode("input", { type: "checkbox", "data-fk": "cbold", onchange: () => draft.bold() })];',
        )
        uat = checklist(*LINES, ("QT-04", '`[data-fk="chid"]`'))
        js = js + 'const hidden = qtNode("input", { type: "checkbox", "data-fk": "chid" });\n'
        result = self.run_check(js=js, uat=uat)
        self.assertFailsNaming(result, 'Unlisted control [data-fk="cbold"]')
        self.assertNotIn('[data-fk="chid"]', result.stdout)

    def test_n2_new_step_button_without_an_id_fails(self):
        html = PAGE.replace("</nav>", '  <button class="rail-button" type="button" data-side-panel="approval">Approval</button>\n</nav>')
        self.assertFailsNaming(self.run_check(html=html), 'Unlisted control [data-side-panel="approval"]')

    def test_valueless_listing_does_not_cover_a_fixed_value(self):
        uat = checklist(("UP-01", "`button[data-side-panel]`, `#customerDetailsButton`"), *LINES[1:])
        self.assertFailsNaming(self.run_check(uat=uat), 'Unlisted control [data-side-panel="images"]')

    def test_n3_n7_new_value_beside_listed_values_fails(self):
        js = SCRIPT_JS + (
            'const tags = `<button type="button" data-basis-tag="Include">Include</button>'
            '<button type="button" data-basis-tag="Later">Later</button>`;\n'
        )
        uat = checklist(*LINES, ("QB-02", '`[data-basis-tag="Include"]`'))
        self.assertFailsNaming(self.run_check(js=js, uat=uat), 'Unlisted control [data-basis-tag="Later"]')

    def test_n6_computed_action_value_needs_a_valueless_listing(self):
        js = SCRIPT_JS.replace(
            ">Duplicate Quote</button>",
            '>Duplicate Quote</button>\n    <button type="button" data-dashboard-panel-action="${extraAction}">More</button>',
        )
        self.assertFailsNaming(self.run_check(js=js), "Unlisted control [data-dashboard-panel-action] (webapp/static/app.js:")
        uat = checklist(*LINES, ("DB-10", "`[data-dashboard-panel-action]`"))
        self.assertEqual(self.run_check(js=js, uat=uat).returncode, 0)

    def test_n4_nameless_button_inside_a_listed_form_fails(self):
        html = PAGE.replace("</form>", '  <button type="button">Skip questions</button>\n</form>')
        self.assertFailsNaming(self.run_check(html=html), f"Control the check cannot name: {FORM_KIND} (the allow-list counts 1, the app has 2")

    def test_n8_qtnode_button_with_no_attributes_fails(self):
        js = SCRIPT_JS + 'function reset() { const button = qtNode("button"); button.textContent = "Reset columns"; return button; }\n'
        self.assertFailsNaming(self.run_check(js=js), 'Control the check cannot name: qtNode("button") with no name in webapp/static/app.js')


class NoControlListingTests(CheckTestCase):
    """PR 503 review L4: a data attribute listing that is no control's name fails, so it cannot cover a new control."""

    def test_valueless_listing_that_names_no_control_fails(self):
        # Every step button has a fixed value, so `[data-side-panel]` alone names none of them.
        uat = checklist(*LINES, ("RO-08", "`[data-side-panel]`"))
        result = self.run_check(uat=uat)
        self.assertFailsNaming(result, "Listing [data-side-panel] on line RO-08 of docs/internal-uat.md is no control's name")
        self.assertNotIn("Stale control [data-side-panel]", result.stdout)

    def test_listing_on_two_lines_names_both(self):
        uat = checklist(*LINES, ("RO-08", "`[data-side-panel]`"), ("RU-06", "`[data-side-panel]`"))
        self.assertFailsNaming(self.run_check(uat=uat), "Listing [data-side-panel] on lines RO-08, RU-06 of")

    def test_fixed_value_listing_that_names_no_control_fails(self):
        # The step button with its own id is named by the id, so its data value names no control.
        uat = checklist(*LINES, ("RO-08", '`[data-side-panel="customer"]`'))
        self.assertFailsNaming(self.run_check(uat=uat), 'Listing [data-side-panel="customer"] on line RO-08')

    def test_allow_listed_listing_fails_once_a_control_takes_it(self):
        html = PAGE + '<div class="backdrop" data-side-panel></div>\n'
        uat = checklist(*LINES, ("RO-08", "`[data-side-panel]`"))
        allowed = {"no_control": {"[data-side-panel]": "The rail's backdrop; clicking it closes the rail."}}
        result = self.run_check(html=html, uat=uat, allowlist=allowed)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        # Review probe: a computed step button would otherwise be covered by the listing without anyone looking.
        js = SCRIPT_JS + 'const more = `<button type="button" data-side-panel="${extraStep}">More</button>`;\n'
        self.assertFailsNaming(
            self.run_check(html=html, js=js, uat=uat, allowlist=allowed),
            "Allow-list entry no_control [data-side-panel] is no longer needed",
        )

    def test_no_control_entry_needs_a_reason(self):
        uat = checklist(*LINES, ("RO-08", "`[data-side-panel]`"))
        result = self.run_check(uat=uat, allowlist={"no_control": {"[data-side-panel]": ""}})
        self.assertFailsNaming(result, "no_control entry [data-side-panel] has no reason")


class EveryTopNameTests(CheckTestCase):
    """PR 503 review L4: a control with several most specific names needs every one listed."""

    PRICE_CELL = 'const cell = `<td data-output-edit-field="unit_price_override" data-output-price-entry="reference" tabindex="0">0.00</td>`;\n'

    def test_new_value_beside_a_listed_name_fails(self):
        uat = checklist(*LINES, ("OUT-03", '`[data-output-edit-field="unit_price_override"]`'))
        self.assertFailsNaming(
            self.run_check(js=SCRIPT_JS + self.PRICE_CELL, uat=uat),
            'Unlisted control [data-output-edit-field="unit_price_override"] [data-output-price-entry="reference"] '
            '(webapp/static/app.js:8): no line lists [data-output-price-entry="reference"]: name it',
        )

    def test_every_name_listed_passes(self):
        uat = checklist(*LINES, ("OUT-03", '`[data-output-edit-field="unit_price_override"]`, `[data-output-price-entry="reference"]`'))
        result = self.run_check(js=SCRIPT_JS + self.PRICE_CELL, uat=uat)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_allow_list_excuses_one_of_the_names(self):
        uat = checklist(*LINES, ("OUT-03", '`[data-output-edit-field="unit_price_override"]`'))
        allowed = {"unlisted": {'[data-output-price-entry="reference"]': "Set on every price cell; the edit field names it."}}
        result = self.run_check(js=SCRIPT_JS + self.PRICE_CELL, uat=uat, allowlist=allowed)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


class UnnamedControlTests(CheckTestCase):
    """Review probes H, K and L: controls the scan finds but cannot name fail."""

    def test_probe_h_new_quote_template_editor_button_fails(self):
        js = SCRIPT_JS.replace(
            '["Add column"])]',
            '["Add column"]), qtNode("button", { type: "button", id: "qtResetColumns", class: "secondary-button", onclick: () => draft.reset() }, ["Reset columns"])]',
        )
        self.assertFailsNaming(self.run_check(js=js), "Unlisted control #qtResetColumns (webapp/static/app.js:6)")

    def test_probe_k_bare_button_fails(self):
        html = PAGE + '<button type="button">Export all</button>\n'
        self.assertFailsNaming(self.run_check(html=html), "Control the check cannot name: <button> with no name in webapp/static/index.html")

    def test_probe_l_bare_external_link_fails(self):
        html = PAGE + '<a href="https://example.com/help" target="_blank">Help</a>\n'
        self.assertFailsNaming(self.run_check(html=html), "Control the check cannot name: <a> with no name in webapp/static/index.html (no allow-list entry; at webapp/static/index.html:10)")

    def test_id_joined_in_a_javascript_string_is_not_a_name(self):
        js = SCRIPT_JS + "function help() { return '<button type=\"button\" id=\"' + helpId + '\">Help</button>'; }\n"
        self.assertFailsNaming(self.run_check(js=js), "Control the check cannot name: <button> with no name in webapp/static/app.js")

    def test_created_element_kind_is_pinned_to_its_count(self):
        js = SCRIPT_JS + 'function save(url) { const link = document.createElement("a"); link.href = url; link.click(); }\n'
        kind = 'document.createElement("a") in webapp/static/app.js'
        self.assertFailsNaming(self.run_check(js=js), f"Control the check cannot name: {kind} (no allow-list entry")
        allowed = {"unnamed": {kind: {"count": 1, "reason": "A hidden link clicked to save a file."}}}
        self.assertEqual(self.run_check(js=js, allowlist=allowed).returncode, 0)
        js_two = js + 'function open(url) { const link = document.createElement("a"); link.href = url; link.click(); }\n'
        self.assertFailsNaming(self.run_check(js=js_two, allowlist=allowed), "the allow-list counts 1, the app has 2")

    def test_focusable_cell_counts_as_a_control(self):
        js = SCRIPT_JS + 'const cell = `<td data-output-edit-field="${field}" data-output-row="${i}" tabindex="0">x</td>`;\n'
        self.assertFailsNaming(self.run_check(js=js), "Unlisted control [data-output-edit-field] [data-output-row]")


class ChecklistTokenTests(CheckTestCase):
    def test_unread_token_fails(self):
        uat = checklist(*LINES, ("QT-08", "`qtMore-*`"))
        self.assertFailsNaming(self.run_check(uat=uat), "Unread name `qtMore-*` on line QT-08")

    def test_prefix_id_names_a_run_time_id(self):
        js = SCRIPT_JS + 'const more = qtNode("button", { type: "button", id: `qtMore-${template.id}` }, ["More"]);\n'
        self.assertFailsNaming(self.run_check(js=js), "Unlisted control #qtMore-*")
        uat = checklist(*LINES, ("QT-08", "`#qtMore-*`"))
        self.assertEqual(self.run_check(js=js, uat=uat).returncode, 0)


class AllowListTests(CheckTestCase):
    def test_allow_list_entry_excuses_a_control_and_needs_a_reason(self):
        html = PAGE + '<button type="button" id="debugButton">Debug</button>\n'
        allowed = self.run_check(html=html, allowlist={"unlisted": {"#debugButton": "Shown only in local debug builds."}})
        self.assertEqual(allowed.returncode, 0, allowed.stdout)
        self.assertFailsNaming(self.run_check(html=html, allowlist={"unlisted": {"#debugButton": " "}}), "unlisted entry #debugButton has no reason")

    def test_allow_list_entry_no_longer_needed_fails(self):
        allowlist = {
            "unlisted": {"#removedButton": "Was a test-only control."},
            "stale": {"#customerDetailsButton": "Built at run time."},
            "unnamed": {'<button> with no name in webapp/static/index.html': {"count": 1, "reason": "Gone."}},
        }
        result = self.run_check(allowlist=allowlist)
        self.assertFailsNaming(result, "Allow-list entry unlisted #removedButton is no longer needed")
        self.assertIn("Allow-list entry stale #customerDetailsButton is no longer needed", result.stdout)
        self.assertIn("Allow-list entry unnamed <button> with no name in webapp/static/index.html is no longer needed", result.stdout)

    def test_repository_allow_list_is_well_formed(self):
        allowlist, problems = checker.load_allowlist(PROJECT_ROOT / checker.ALLOWLIST)
        self.assertEqual(problems, [])
        for kind, entry in allowlist["unnamed"].items():
            self.assertGreater(entry["count"], 0, kind)


if __name__ == "__main__":
    unittest.main()
