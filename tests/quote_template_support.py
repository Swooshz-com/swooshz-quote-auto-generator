"""The built-in Standard template as it was while its sheet font was Calibri 13, for tests of the numbers that rest on that.

It is also what an admin's copy of Standard saved before then holds, and its grid and pages are the bundled workbook's."""
import copy
import json

from scripts import quote_template as qt

# quote_template_fingerprint of the Standard template on main before its print size changed (#167).
CALIBRI_13_FINGERPRINT = "966818194a47a3e401162ec089b41234b0e169429a8e21527488b9a71b2267ee"


def standard_in_calibri_13():
    """Every difference between the two is named here; the fingerprint test proves there is no other."""
    definition = json.loads(qt.STANDARD_TEMPLATE_PATH.read_text(encoding="utf-8"))
    definition["theme"]["size_pt"] = 13
    definition["page"].update(first_page_rows=55, page_rows=61)
    columns = definition["grid"]["columns"]
    columns[5]["width"], columns[8]["width"] = 7.625, 26.875
    for block in definition["blocks"]:
        if block["type"] == "company_details":
            block["box"]["right_mm"] = 3.22
        elif block["type"] in {"client_details", "quote_details", "item_table", "totals"}:
            del block["style"]
    return definition


def in_calibri_13(change):
    """A changed copy of it."""
    definition = copy.deepcopy(standard_in_calibri_13())
    change(definition)
    return definition
