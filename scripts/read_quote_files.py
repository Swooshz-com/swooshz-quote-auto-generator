"""Print what a customer reads in a quote's Excel or PDF file, as JSON, for the end-to-end quote check.

usage: read_quote_files.py xlsx|pdf PATH

Both kinds give the same fields, read from the Standard quote template's columns (Pos., Quantity, Service, Estimate):
customer        the lines above "Attention:"
project_number  after "Project No:"
terms           [[number, words]] under "Terms & Conditions:"
pages           printed pages
sections        [{"position", "title"}], the headings ("1.0" and its title)
rows            [{"position", "quantity", "unit", "description", "amount"}], each cell on its own
totals          [{"label", "amount", "currency"}]
other           everything else in the file, so that nothing can be in it unseen

In the Excel an amount is the cell's own number, or its words ("Included"), and each total also has "covers", the rows and
totals its formula reads, and "recalculated", what the formula gives. Its "other" holds every other cell of every sheet,
hidden ones included, and the words of every other part of the workbook (text boxes, notes, properties).
"""
from __future__ import annotations

import json
import re
import sys
import xml.etree.ElementTree as ET
import zipfile
from decimal import ROUND_HALF_UP, Decimal

NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
HEADINGS = ["Pos.", "Quantity", "Service", "Estimate"]
TERMS, NOTES, PROJECT_NUMBER = "Terms & Conditions:", "Note:", "Project No:"
# Not words: where a drawing sits, and Excel's own names for the ranges that print.
DRAWING_PLACE = "{http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing}"
PRINT_NAMES = {"_xlnm.Print_Area", "_xlnm.Print_Titles"}


def quantity_and_unit(text: str) -> dict:
    number, _space, unit = (text or "").partition(" ")
    return {"quantity": number, "unit": unit}


def xlsx_cells(sheet: ET.Element, shared: list[str]) -> dict[tuple[str, int], dict]:
    cells = {}
    for cell in sheet.findall(".//m:sheetData/m:row/m:c", NS):
        kind, value = cell.get("t", ""), cell.findtext("m:v", None, NS)
        if kind == "s" and value is not None:
            value = shared[int(value)]
        elif kind == "inlineStr":
            value = "".join(cell.find("m:is", NS).itertext())
        elif value is not None and kind not in {"str", "e"}:
            value = float(value)
        column, row = re.fullmatch(r"([A-Z]+)(\d+)", cell.get("r")).groups()
        if value not in (None, ""):
            cells[column, int(row)] = {"value": value, "formula": cell.findtext("m:f", "", NS)}
    return cells


def formula_reads(formula: str, names: dict[int, str], amounts: dict[int, object]) -> dict:
    """What a total's formula reads and gives: SUM(E22:E46,E60) or ROUND(E47*0.090000,2), the only two kinds allowed."""
    rate = Decimal(1)
    if match := re.fullmatch(r"ROUND\(E(\d+)\*(\d+(?:\.\d+)?),2\)", formula):
        ranges, rate = [(int(match[1]), int(match[1]))], Decimal(match[2])
    elif re.fullmatch(r"SUM\(E\d+(:E\d+)?(,E\d+(:E\d+)?)*\)", formula):
        ranges = [(int(first), int(last or first)) for first, last in re.findall(r"E(\d+)(?::E(\d+))?", formula)]
    else:
        return {"covers": "not read: " + (formula or "no formula"), "recalculated": None}
    read = [row for first, last in ranges for row in range(first, last + 1) if row in names]
    total = sum((Decimal(str(amounts[row])) for row in read if isinstance(amounts[row], float)), Decimal(0))
    return {"covers": [names[row] for row in read],
            "recalculated": float((total * rate).quantize(Decimal("0.01"), ROUND_HALF_UP))}


def read_xlsx(path: str) -> dict:
    with zipfile.ZipFile(path) as archive:
        if archive.testzip():
            raise SystemExit("the workbook is damaged")
        parts = {name: ET.fromstring(archive.read(name)) for name in archive.namelist() if name.endswith((".xml", ".rels", ".vml"))}
    first = "xl/worksheets/sheet1.xml"
    strings = parts.pop("xl/sharedStrings.xml", None)
    shared = [] if strings is None else ["".join(node.itertext()) for node in strings.findall("m:si", NS)]
    sheets = {name: xlsx_cells(part, shared) for name, part in parts.items() if name.startswith("xl/worksheets/") and name.endswith(".xml")}
    cells, used = sheets.pop(first), set()

    def get(column: str, row: int, key: str = "value"):
        used.add((column, row))
        return cells.get((column, row), {}).get(key)

    numbers = sorted({row for _column, row in cells})
    headings = [row for row in numbers if [cells.get((column, row), {}).get("value") for column in "ABCE"] == HEADINGS]
    first_total = next(row for row in numbers if row > headings[0] and cells.get(("D", row), {}).get("value") == "Total")
    customer, rows, sections, totals = [], [], [], []
    for row in range(1, next(row for row in numbers if cells.get(("A", row), {}).get("value") == "Attention:")):
        customer += [value for value in [get("A", row)] if value is not None]
    names, amounts = {}, {}  # by sheet row: what a formula that reads this row's amount covers
    for row in (row for row in numbers if headings[0] <= row < first_total):
        if row in headings:
            used.update((column, row) for column in "ABCE")
        elif isinstance(position := cells.get(("A", row), {}).get("value"), str) and re.fullmatch(r"\d+\.0", position) and ("B", row) not in cells:
            sections.append({"position": get("A", row), "title": get("C", row)})
        elif position is not None and ("B", row) in cells:
            rows.append({"position": get("A", row), "quantity": get("B", row), "description": get("C", row), "amount": get("E", row)})
            names[row], amounts[row] = str(position), rows[-1]["amount"]
        elif rows and position is None and ("E", row) not in cells:  # wide words and quantities wrap into the rows below
            for column, key in (("B", "quantity"), ("C", "description")):
                if (column, row) in cells:
                    rows[-1][key] += " " + get(column, row)
    for row in (row for row in numbers if row >= first_total):
        if any((column, row) not in cells for column in "DEF"):
            break
        total = {"label": get("D", row), "amount": get("E", row), "currency": get("F", row)}
        totals.append(total | formula_reads(get("E", row, "formula"), names, amounts))
        names[row], amounts[row] = total["label"], total["amount"]
    terms, in_terms = [], False
    for row in (row for row in numbers if row > first_total):
        value = cells.get(("A", row), {}).get("value")
        if value in {TERMS, NOTES}:
            in_terms = value == TERMS
            in_terms and used.add(("A", row))
        elif in_terms and value is not None:
            terms.append([get("A", row), get("B", row) or ""])
        elif in_terms and ("B", row) in cells and terms:
            terms[-1][1] += " " + get("B", row)
    other = [cells[key]["value"] for key in sorted(cells, key=lambda key: (key[1], key[0])) if key not in used]
    other += [cell["value"] for sheet in sheets.values() for cell in sheet.values()]
    for name, part in parts.items():
        if name == first or name in sheets:
            continue
        for node in part.iter():
            if node.text and node.text.strip() and not node.tag.startswith(DRAWING_PLACE) and node.get("name") not in PRINT_NAMES:
                other.append(node.text.strip())
    other += [text for index, text in enumerate(shared) if text and text not in {cell["value"] for cell in cells.values()}]
    project_numbers = [text for text in other if isinstance(text, str) and text.startswith(PROJECT_NUMBER)]
    breaks = parts[first].findall("m:rowBreaks/m:brk", NS)
    return {
        "customer": customer, "project_number": [text[len(PROJECT_NUMBER):].strip() for text in project_numbers], "terms": terms,
        "pages": len(breaks) + 1, "sections": sections,
        "rows": [row | quantity_and_unit(row["quantity"]) for row in rows], "totals": totals,
        "other": [value for value in other if value not in project_numbers],
    }


class PrintedLine:
    """One printed line of a PDF page: its characters with their left and right edges, in points."""

    def __init__(self, middle: float, height: float):
        self.middle, self.height, self.chars = middle, height, []

    def in_order(self) -> list[tuple[float, float, str]]:
        """From left to right. Letters printed as one joined shape ("ti") share a place, and keep the file's own order."""
        return sorted(self.chars, key=lambda char: char[0])

    def words(self, left: float = float("-inf"), right: float = float("inf")) -> str:
        """The characters that start from left up to right, with a space where the print leaves one."""
        text, end = "", None
        for start, stop, char in self.in_order():
            if left <= start < right:
                text += (" " if end is not None and start - end > 0.1 * self.height else "") + char
                end = stop
        return text

    def fields(self, left: float = float("-inf")) -> list[tuple[float, float, str]]:
        """The line's separate pieces (left, right, words) from left: a gap wider than a few spaces ends one."""
        pieces: list[list[float]] = []
        for start, stop, _char in self.in_order():
            if start < left:
                continue
            if pieces and start - pieces[-1][1] <= 0.7 * self.height:
                pieces[-1][1] = max(stop, pieces[-1][1])
            else:
                pieces.append([start, stop])
        return [(start, stop, self.words(start, stop)) for start, stop in pieces]


def printed_lines(page) -> list[PrintedLine]:
    text = page.get_textpage()
    lines: list[PrintedLine] = []
    chars = []
    for index in range(text.count_chars()):
        char = text.get_text_range(index, 1)
        if char.strip():
            left, bottom, right, top = text.get_charbox(index, loose=True)  # the font's own height, the same for every letter
            chars.append(((bottom + top) / 2, top - bottom, left, right, char))
    for middle, height, left, right, char in sorted(chars, key=lambda char: -char[0]):
        if not lines or lines[-1].middle - middle > 0.4 * lines[-1].height:
            lines.append(PrintedLine(middle, height))
        lines[-1].chars.append((left, right, char))
    return lines


def read_pdf(path: str) -> dict:
    import pypdfium2 as pdfium

    document = pdfium.PdfDocument(path)
    read: dict = {"customer": [], "project_number": [], "terms": [], "pages": len(document), "sections": [], "rows": [], "totals": [], "other": []}
    edge = None  # the columns' edges, from the table's printed headings
    place = "top"  # then "table", "totals", "terms" and "end"
    for number, page in enumerate(document):
        table = False  # on this page, below the table's headings
        for line in printed_lines(page):
            fields = line.fields()
            words = [field[2] for field in fields]
            if words == HEADINGS:
                (left, pos_right, _), (quantity, _, _), (service, _, _), (_, right, _) = fields
                edge = {"left": left, "quantity": (pos_right + quantity) / 2, "service": service - 1, "right": right}
                place, table = "table", True
                continue
            if place == "table" and len(fields) == 3 and words[0] == "Total":
                place = "totals"
            if place == "totals" and len(fields) == 3:
                read["totals"].append({"label": words[0], "amount": words[1], "currency": words[2]})
                continue
            if place == "table" and table:
                position, quantity = line.words(right=edge["quantity"]), line.words(edge["quantity"], edge["service"])
                cells = line.fields(edge["service"])
                amount = cells.pop()[2] if cells and abs(cells[-1][1] - edge["right"]) < 3 and cells[-1][0] > edge["service"] + 2 else ""
                description = " ".join(cell[2] for cell in cells)
                if re.fullmatch(r"\d+\.0", position) and not quantity:
                    read["sections"].append({"position": position, "title": " ".join(filter(None, [description, amount]))})
                    continue
                if position:
                    read["rows"].append({"position": position, "quantity": quantity, "description": description, "amount": amount})
                    continue
                if read["rows"] and not amount and (quantity or description):  # wide words and quantities wrap onto the lines below
                    for key, more in (("quantity", quantity), ("description", description)):
                        read["rows"][-1][key] = " ".join(filter(None, [read["rows"][-1][key], more]))
                    continue
            if words == [TERMS] or words == [NOTES]:
                place = "terms" if words == [TERMS] else "end"
                if place == "terms":
                    continue
            elif place == "terms":
                read["terms"].append([words[0], " ".join(words[1:])])
                continue
            for start, _right, text in fields:
                if text.startswith(PROJECT_NUMBER):
                    read["project_number"].append(text[len(PROJECT_NUMBER):].strip())
                else:
                    read["other"].append((number, start, text))
    # The customer stands at the left margin above "Attention:", beside the company's own details.
    attention = next(index for index, (_page, _left, text) in enumerate(read["other"]) if text == "Attention:")
    margin = read["other"][attention][1]
    customer = [index for index in range(attention) if abs(read["other"][index][1] - margin) < 3]
    read["customer"] = [read["other"][index][2] for index in customer]
    read["other"] = [text for index, (_page, _left, text) in enumerate(read["other"]) if index not in customer]
    read["rows"] = [row | quantity_and_unit(row["quantity"]) for row in read["rows"]]
    return read


if __name__ == "__main__":
    kind, file_path = sys.argv[1:3]
    print(json.dumps({"xlsx": read_xlsx, "pdf": read_pdf}[kind](file_path)))
