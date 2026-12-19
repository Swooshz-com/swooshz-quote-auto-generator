"""Print what a customer reads in a quote's Excel or PDF file, as JSON, for the end-to-end quote check.

usage: read_quote_files.py xlsx|xlsx-cells|pdf PATH

xlsx: {"rows": [{"quantity", "description", "amount"}], "sections": [{"position", "title"}],
"totals": [{"label", "amount", "currency", "formula"}]} from the Standard quote template's columns (Pos., Quantity,
Service, Estimate), in sheet order. A section heading ("1.0" and its title, no quantity) is in sections, not rows. An
amount is the cell's own number, or its words ("Included").
xlsx-cells, for any quote template: {"columns": {"A": [each cell's words or number, top to bottom]},
"formulas": [{"formula", "value"}]}.
pdf: {"pages", "lines"}, the words of each printed line from left to right.
"""
from __future__ import annotations

import json
import re
import sys
import xml.etree.ElementTree as ET
import zipfile

NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


def xlsx_cells(path: str) -> dict[tuple[str, int], dict]:
    with zipfile.ZipFile(path) as archive:
        if archive.testzip():
            raise SystemExit("the workbook is damaged")
        shared = []
        if "xl/sharedStrings.xml" in archive.namelist():
            shared = ["".join(node.itertext()) for node in ET.fromstring(archive.read("xl/sharedStrings.xml")).findall("m:si", NS)]
        sheet = ET.fromstring(archive.read("xl/worksheets/sheet1.xml"))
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


def read_xlsx(path: str) -> dict:
    cells = xlsx_cells(path)

    def get(column: str, row: int, key: str = "value"):
        return cells.get((column, row), {}).get(key)

    used = sorted({row for _column, row in cells})
    heading = next(row for row in used if [get(column, row) for column in "ABC"] == ["Pos.", "Quantity", "Service"])
    first_total = next(row for row in used if row > heading and get("D", row) == "Total")
    rows, sections = [], []
    for row in (row for row in used if heading < row < first_total):
        position = get("A", row)
        if get("B", row) is None:
            if isinstance(position, str) and re.fullmatch(r"\d+\.0", position):
                sections.append({"position": position, "title": get("C", row)})
            continue
        if get("C", row) is None and get("E", row) is None and rows:
            rows[-1]["quantity"] += " " + get("B", row)  # a wide quantity wraps into the row below
        else:
            rows.append({"quantity": get("B", row), "description": get("C", row), "amount": get("E", row)})
    totals = []
    for row in (row for row in used if row >= first_total):
        if get("D", row) is None or get("E", row) is None:
            break
        totals.append({"label": get("D", row), "amount": get("E", row), "currency": get("F", row), "formula": get("E", row, "formula")})
    return {"rows": rows, "sections": sections, "totals": totals}


def read_xlsx_cells(path: str) -> dict:
    columns: dict[str, list] = {}
    formulas = []
    for (column, _row), cell in sorted(xlsx_cells(path).items(), key=lambda item: item[0][1]):
        columns.setdefault(column, []).append(cell["value"] if isinstance(cell["value"], str) else str(cell["value"]))
        if cell["formula"]:
            formulas.append({"formula": cell["formula"], "value": cell["value"]})
    return {"columns": columns, "formulas": formulas}


def read_pdf(path: str) -> dict:
    import pypdfium2 as pdfium

    document = pdfium.PdfDocument(path)
    lines = []
    for page in document:
        text = page.get_textpage()
        words = []
        for index in range(text.count_rects()):
            left, bottom, right, top = text.get_rect(index)
            words.append(((bottom + top) / 2, left, text.get_text_bounded(left, bottom, right, top).strip()))
        printed: list[list] = []
        for middle, left, word in sorted((word for word in words if word[2]), key=lambda word: (-word[0], word[1])):
            if printed and abs(printed[-1][0] - middle) < 3:
                printed[-1][1].append((left, word))
            else:
                printed.append([middle, [(left, word)]])
        lines += [" ".join(word for _left, word in sorted(line)) for _middle, line in printed]
    return {"pages": len(document), "lines": lines}


if __name__ == "__main__":
    kind, file_path = sys.argv[1:3]
    print(json.dumps({"xlsx": read_xlsx, "xlsx-cells": read_xlsx_cells, "pdf": read_pdf}[kind](file_path)))
