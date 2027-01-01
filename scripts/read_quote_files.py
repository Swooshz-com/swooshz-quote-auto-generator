"""Print what a customer reads in a quote's Excel or PDF file, as JSON, for the end-to-end quote check.

usage: read_quote_files.py xlsx|xlsx-cells|pdf PATH

xlsx and pdf give the same fields, read from the Standard quote template's columns (Pos., Quantity, Service, Estimate):
header          the lines at the left above the table, in order: customer, "Attention:" and names, date, project
project_number  after "Project No:", one piece for each line it runs over
terms           [[number, pieces]] under "Terms & Conditions:"
pages           printed pages
sections        [{"position", "title"}], the headings ("1.0" and its title)
rows            [{"position", "quantity", "unit", "description" (pieces), "amount"}], each cell on its own
totals          [{"label", "amount", "currency"}]
closing         what stands below the totals but the payment terms, from left to right and down: exclusions, notes, names
other           every other word in the file
paper           "A4 portrait", or what it is instead
unexpected      whatever else the file holds that the app never puts there, so that nothing can be in it unseen

In the Excel an amount is the cell's own number, or its words ("Included"), and each total also has "covers", the rows and
totals its formula reads, and "recalculated", what the formula gives; "logos" has the fingerprint of each picture, and
"logo_places" where each page shows it: {"page", "column", "row" (counted from the page's first), "shift" (from the cell's
corner) and "size"}, the last two [across, down] in points.
The PDF also has "lines", the words of each printed line, for a file made with any other template, "printer", the program that
printed it, "table", the price table's [left, right] edges, "lines_down", how far down page 1 the customer's name and the
table's headings stand, and "logo_places", where each page shows the logo: {"page", "box": [left, top, width, height]}, all in points
on the paper.
xlsx-cells, for an Excel made with any quote template: {"columns": {"A": [each cell's words or number, top to bottom]},
"formulas": [{"formula", "value"}], "places": {"A16": that cell's words or number}}.
"""
from __future__ import annotations

import hashlib
import io
import json
import re
import sys
import xml.etree.ElementTree as ET
import zipfile
from decimal import ROUND_HALF_UP, Decimal

NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
HEADINGS = ["Pos.", "Quantity", "Service", "Estimate"]
TERMS, NOTES, PROJECT_NUMBER = "Terms & Conditions:", "Note:", "Project No:"
MAKER = "Swooshz Quote Generator"
SHEET, STYLES, DRAWING = "xl/worksheets/sheet1.xml", "xl/styles.xml", "xl/drawings/drawing1.xml"
EMU_PER_POINT = 12700
A4 = (595.3, 841.9)  # points
LOGO = re.compile(r"xl/media/header_logo\.(png|jpeg)")

# Everything a right workbook holds: each part's elements, as parent/element, with their attributes and "#", their text.
# After "=" stands the pattern a value must match whole; without it an attribute is a number, a place in the sheet or an id,
# and the text is words that read_xlsx reads. Anything not listed here is unexpected.
PLAIN = r"-?\d+(\.\d+)?|[A-Z]{1,2}\d+(:[A-Z]{1,2}\d+)?|rId\d+"
RELATIONSHIPS = r"""/Relationships Relationships/Relationship Id
  Type=http://schemas\.openxmlformats\.org/(officeDocument|package)/2006/relationships/(officeDocument|worksheet|styles|drawing|image|metadata/core-properties)
  Target=xl/workbook\.xml|docProps/core\.xml|worksheets/sheet1\.xml|styles\.xml|\.\./drawings/drawing1\.xml|\.\./media/header_logo\.(png|jpeg)"""
WORKBOOK = {
    "[Content_Types].xml": r"""/Types Types/Default Extension=rels|xml|png|jpeg ContentType=application/xml|image/(png|jpeg)|application/vnd\.openxmlformats-package\.relationships\+xml
  Types/Override PartName=/(docProps/core|xl/(workbook|styles|worksheets/sheet1|drawings/drawing1))\.xml
  ContentType=application/vnd\.openxmlformats-(package\.core-properties|officedocument\.(drawing|spreadsheetml\.(sheet\.main|worksheet|styles)))\+xml""",
    "_rels/.rels": RELATIONSHIPS, "xl/_rels/workbook.xml.rels": RELATIONSHIPS,
    "xl/worksheets/_rels/sheet1.xml.rels": RELATIONSHIPS, "xl/drawings/_rels/drawing1.xml.rels": RELATIONSHIPS,
    "docProps/core.xml": "/coreProperties coreProperties/creator # coreProperties/lastModifiedBy #",
    "xl/workbook.xml": r"""/workbook workbook/bookViews bookViews/workbookView workbook/sheets sheets/sheet name=Quotation sheetId id
  workbook/definedNames definedNames/definedName name=_xlnm\.Print_Area localSheetId #=Quotation!\$A\$1:\$[A-Z]\$\d+
  workbook/calcPr calcMode=auto fullCalcOnLoad forceFullCalc""",
    STYLES: r"""/styleSheet styleSheet/numFmts count numFmts/numFmt numFmtId=164 formatCode=dd\\\smmmm\\\syyyy
  styleSheet/fonts count fonts/font font/b font/i font/sz val font/color rgb=FF(000000|FF0000) font/name val=Calibri font/family val
  styleSheet/fills count fills/fill fill/patternFill patternType=none|gray125
  styleSheet/borders count borders/border border/left border/right border/top style=thin border/bottom style=double|thin border/diagonal top/color auto bottom/color auto
  styleSheet/cellStyleXfs count cellStyleXfs/xf numFmtId fontId fillId borderId
  styleSheet/cellXfs count cellXfs/xf numFmtId=0|4|164 fontId fillId borderId xfId applyNumberFormat applyFont applyBorder applyAlignment
  xf/alignment vertical=center|top horizontal=left|center|right wrapText
  styleSheet/cellStyles count cellStyles/cellStyle name=Normal xfId builtinId""",
    SHEET: r"""/worksheet worksheet/sheetPr sheetPr/pageSetUpPr fitToPage worksheet/dimension ref
  worksheet/sheetViews sheetViews/sheetView tabSelected workbookViewId sheetView/selection activeCell sqref
  worksheet/sheetFormatPr defaultColWidth defaultRowHeight worksheet/cols cols/col min max width style customWidth hidden
  worksheet/sheetData sheetData/row r ht customHeight hidden row/c r s t=inlineStr c/v # c/f # c/is is/t space=preserve # is/r
  r/rPr rPr/rFont val=Calibri rPr/family val rPr/b val rPr/i rPr/u rPr/color rgb=FF(000000|FF0000) rPr/sz val r/t space=preserve #
  worksheet/mergeCells count mergeCells/mergeCell ref worksheet/pageMargins left right top bottom header footer
  worksheet/pageSetup paperSize orientation=portrait fitToWidth fitToHeight
  worksheet/rowBreaks count manualBreakCount rowBreaks/brk id max man worksheet/drawing id""",
    DRAWING: r"""/wsDr wsDr/twoCellAnchor wsDr/oneCellAnchor twoCellAnchor/from twoCellAnchor/to oneCellAnchor/from
  from/col #=\d+ from/colOff #=\d+ from/row #=\d+ from/rowOff #=\d+ to/col #=\d+ to/colOff #=\d+ to/row #=\d+ to/rowOff #=\d+
  twoCellAnchor/clientData oneCellAnchor/clientData oneCellAnchor/ext cx cy
  oneCellAnchor/pic pic/nvPicPr nvPicPr/cNvPr id name=Header\sLogo(\s-\sPage\s\d+)? nvPicPr/cNvPicPr cNvPicPr/picLocks noChangeAspect
  pic/blipFill blipFill/blip embed blipFill/stretch stretch/fillRect pic/spPr spPr/xfrm xfrm/off x y xfrm/ext cx cy
  twoCellAnchor/sp macro= textlink= sp/nvSpPr nvSpPr/cNvPr id name=Company\sDetails nvSpPr/cNvSpPr txBox sp/spPr
  spPr/prstGeom prst=rect prstGeom/avLst spPr/noFill spPr/ln ln/noFill
  sp/txBody txBody/bodyPr vertOverflow=clip wrap=square lIns tIns rIns bIns anchor=t txBody/lstStyle txBody/p p/pPr algn=l p/r
  r/rPr lang=en-US sz b i rPr/solidFill solidFill/srgbClr val rPr/latin typeface=Calibri r/t #""",
}
# The namespaces each part's own words come in; a name from any other is not shortened, so it is not found in the list.
NAMESPACE = re.compile(r"\{http://(schemas\.openxmlformats\.org/(spreadsheetml/2006/main|drawingml/2006/(main|spreadsheetDrawing)"
                       r"|officeDocument/2006/relationships|package/2006/(relationships|content-types|metadata/core-properties))"
                       r"|purl\.org/dc/elements/1\.1/|www\.w3\.org/XML/1998/namespace)\}")


def quantity_and_unit(text: str) -> dict:
    number, _space, unit = (text or "").partition(" ")
    return {"quantity": number, "unit": unit}


def short(name: str) -> str:
    return NAMESPACE.sub("", name)


def listed(part: str) -> dict[str, dict[str, str]]:
    """A part's list in WORKBOOK as {element: {attribute or "#": pattern}}."""
    elements: dict[str, dict[str, str]] = {}
    for entry in WORKBOOK[part].split():
        name, equals, pattern = entry.partition("=")
        if "/" in name:
            attributes = elements.setdefault(entry, {})
        else:
            attributes[name] = pattern if equals else ".*" if name == "#" else PLAIN
    return elements


def part_extras(part: str, content: bytes) -> tuple[list[str], list[str]]:
    """What a part holds that is not in its list, and the words it may hold, which a caller compares."""
    elements, extras, words = listed(part), [], []
    if re.search(rb"<!|<\?(?!xml )", content):
        extras.append("a hidden note in the file's code")

    def look(node: ET.Element, parent: str) -> None:
        name = short(node.tag)
        allowed = elements.get(f"{parent}/{name}")
        text = (node.text or "").strip()
        if allowed is None:
            extras.append(" ".join([f"{parent}/{name}", *(f"{short(key)}={value}" for key, value in node.items()), *"".join(node.itertext()).split()]))
            return
        for key, value in [(short(key), value) for key, value in node.items()] + ([("#", text)] if text else []):
            if key not in allowed or not re.fullmatch(allowed[key], value, re.S):
                extras.append(f"{parent}/{name} {key}={value}")
            elif key == "#" and allowed[key] == ".*":
                words.append(text)
        for child in node:
            look(child, name)
            if (child.tail or "").strip():
                extras.append(f"{parent}/{name} #={child.tail.strip()}")

    look(ET.fromstring(content), "")
    return extras, words


def cell_extras(sheet: ET.Element, styles: ET.Element, totals: set[str]) -> list[str]:
    """What the sheet's cells hold beyond the value read: a formula outside the totals, a second value, another number format
    or a value in a hidden row or column."""
    main = "{" + NS["m"] + "}"
    formats = [style.get("numFmtId") for style in styles.findall("m:cellXfs/m:xf", NS)]
    hidden = {column.get("min") for column in sheet.findall("m:cols/m:col", NS) if column.get("hidden")}
    extras, seen = [], set()
    for row in sheet.findall("m:sheetData/m:row", NS):
        for cell in row:
            place, held = cell.get("r"), [child.tag.replace(main, "") for child in cell]
            column = re.sub(r"\d", "", place)
            if place in seen or place != column + row.get("r"):
                extras.append(f"a second {place}")
            seen.add(place)
            if "f" in held and place not in totals:
                extras.append(f"a formula in {place}: {cell.findtext('m:f', '', NS)}")
            if held not in ([["is"]] if cell.get("t") else [[], ["v"], ["f", "v"]]):
                extras.append(f"{place} holds {' and '.join(held) or 'nothing'}")
            if "v" in held and formats[int(cell.get("s", 0))] != ("4" if column == "E" else "164"):
                extras.append(f"{place} has another number format")
            if held and (row.get("hidden") or str(ord(column[-1]) - 64) in hidden):
                extras.append(f"{place} is hidden")
    return extras


def logo_places(drawing: bytes | None, page_ends: list[int]) -> tuple[list[dict], list[str]]:
    """Where each page shows the logo, and the pictures whose own size is not the size they are shown in."""
    root = ET.fromstring(drawing) if drawing else ET.Element("none")
    for node in root.iter():
        node.tag = short(node.tag)
    places, extras = [], []
    for anchor in root.findall("oneCellAnchor"):
        column, column_shift, row, row_shift = (int(anchor.findtext(f"from/{name}")) for name in ("col", "colOff", "row", "rowOff"))
        size, own = ([int(node.get(side)) for side in ("cx", "cy")] for node in (anchor.find("ext"), anchor.find("pic/spPr/xfrm/ext")))
        above = [end for end in page_ends if end <= row]
        places.append({"page": len(above) + 1, "column": column + 1, "row": row + 1 - max(above, default=0),
                       "shift": [round(value / EMU_PER_POINT, 1) for value in (column_shift, row_shift)],
                       "size": [round(value / EMU_PER_POINT, 1) for value in size]})
        if own != size:
            extras.append(f"a logo of {own} shown as {size}")
    return places, extras


def xlsx_cells(path: str) -> dict[tuple[str, int], dict]:
    with zipfile.ZipFile(path) as archive:
        sheet = ET.fromstring(archive.read(SHEET))
    cells = {}
    for cell in sheet.findall(".//m:sheetData/m:row/m:c", NS):
        if cell.get("t") == "inlineStr":
            value = "".join(cell.find("m:is", NS).itertext())
        else:
            value = cell.findtext("m:v", None, NS)
            value = value if cell.get("t") or not value else float(value)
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
        names = archive.namelist()
        parts = {name: archive.read(name) for name in names}
        notes = [archive.comment, *(entry.comment for entry in archive.infolist())]
    cells, used = xlsx_cells(path), set()

    def get(column: str, row: int, key: str = "value"):
        used.add((column, row))
        return cells.get((column, row), {}).get(key)

    numbers = sorted({row for _column, row in cells})
    headings = [row for row in numbers if [cells.get((column, row), {}).get("value") for column in "ABCE"] == HEADINGS]
    first_total = next(row for row in numbers if row > headings[0] and cells.get(("D", row), {}).get("value") == "Total")
    header = [value for row in numbers if row < headings[0] for value in (get("A", row), get("B", row)) if value is not None]
    rows, sections, totals = [], [], []
    names_read, amounts = {}, {}  # by sheet row: what a formula that reads this row's amount covers
    for row in (row for row in numbers if headings[0] <= row < first_total):
        if row in headings:
            used.update((column, row) for column in "ABCE")
        elif isinstance(position := cells.get(("A", row), {}).get("value"), str) and re.fullmatch(r"\d+\.0", position) and ("B", row) not in cells:
            sections.append({"position": get("A", row), "title": get("C", row)})
        elif position is not None and ("B", row) in cells:
            rows.append({"position": get("A", row), "quantity": get("B", row), "description": [get("C", row)], "amount": get("E", row)})
            names_read[row], amounts[row] = str(position), rows[-1]["amount"]
        elif rows and position is None and ("E", row) not in cells:  # wide words and quantities wrap into the rows below
            if ("B", row) in cells:
                rows[-1]["quantity"] += " " + get("B", row)
            if ("C", row) in cells:
                rows[-1]["description"].append(get("C", row))
    total_cells = set()
    for row in (row for row in numbers if row >= first_total):
        if any((column, row) not in cells for column in "DEF"):
            break
        total = {"label": get("D", row), "amount": get("E", row), "currency": get("F", row)}
        totals.append(total | formula_reads(get("E", row, "formula"), names_read, amounts))
        names_read[row], amounts[row] = total["label"], total["amount"]
        total_cells.add(f"E{row}")
    terms, in_terms = [], False
    for row in (row for row in numbers if row > first_total):
        value = cells.get(("A", row), {}).get("value")
        if value in {TERMS, NOTES}:
            in_terms = value == TERMS
            in_terms and used.add(("A", row))
        elif in_terms and value is not None:
            terms.append([get("A", row), [get("B", row) or ""]])
        elif in_terms and ("B", row) in cells and terms:
            terms[-1][1].append(get("B", row))
    left = [key for key in sorted(cells, key=lambda key: (key[1], key[0])) if key not in used]
    closing = [cells[key]["value"] for key in left if key[1] > first_total]
    other = [cells[key]["value"] for key in left if key[1] <= first_total]
    unexpected = [f"{name} twice" for name in set(names) if names.count(name) > 1]
    unexpected += ["a note on the file: " + note.decode("utf-8", "replace") for note in notes if note]
    for name, content in parts.items():
        if name in WORKBOOK:
            extras, words = part_extras(name, content)
            unexpected += [f"{name}: {extra}" for extra in extras]
            other += words if name != SHEET else []
        elif not LOGO.fullmatch(name):
            unexpected.append(f"{name}: not a part of a quote")
    sheet = ET.fromstring(parts[SHEET])
    unexpected += cell_extras(sheet, ET.fromstring(parts[STYLES]), total_cells)
    page_ends = [int(end.get("id")) for end in sheet.findall("m:rowBreaks/m:brk", NS)]
    places, resized = logo_places(parts.get(DRAWING), page_ends)
    unexpected += resized
    setup = sheet.find("m:pageSetup", NS)
    paper = f"{ {'9': 'A4'}.get(setup.get('paperSize'), 'paper ' + str(setup.get('paperSize'))) } {setup.get('orientation')}"
    project_numbers = [text for text in other if isinstance(text, str) and text.startswith(PROJECT_NUMBER)]
    return {
        "header": header, "project_number": [text[len(PROJECT_NUMBER):].strip() for text in project_numbers], "terms": terms,
        "pages": len(page_ends) + 1, "sections": sections, "closing": closing, "paper": paper, "logo_places": places,
        "rows": [row | quantity_and_unit(row["quantity"]) for row in rows], "totals": totals,
        "other": [value for value in other if value not in project_numbers], "unexpected": unexpected,
        "logos": [hashlib.sha256(content).hexdigest() for name, content in parts.items() if LOGO.fullmatch(name)],
    }


def read_xlsx_cells(path: str) -> dict:
    with zipfile.ZipFile(path) as archive:
        if archive.testzip():
            raise SystemExit("the workbook is damaged")
    columns: dict[str, list] = {}
    formulas = []
    places = {}
    for (column, row), cell in sorted(xlsx_cells(path).items(), key=lambda item: item[0][1]):
        columns.setdefault(column, []).append(str(cell["value"]))
        places[f"{column}{row}"] = str(cell["value"])
        if cell["formula"]:
            formulas.append({"formula": cell["formula"], "value": cell["value"]})
    return {"columns": columns, "formulas": formulas, "places": places}


# Share of the letter size, which Excel and LibreOffice state alike; the height they give a letter is not: LibreOffice's is 1.2 of
# its size. Measured: a space prints up to 0.31 of the size, and Standard's closest headings stand 0.47 apart.
FIELD_GAP = 0.4


class PrintedLine:
    """One printed line of a PDF page: its characters with their left and right edges, in points."""

    def __init__(self, middle: float, height: float, size: float):
        self.middle, self.height, self.size, self.chars = middle, height, size, []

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
        """The line's separate pieces (left, right, words) from left: a gap wider than a space ends one."""
        pieces: list[list[float]] = []
        for start, stop, _char in self.in_order():
            if start < left:
                continue
            if pieces and start - pieces[-1][1] <= FIELD_GAP * self.size:
                pieces[-1][1] = max(stop, pieces[-1][1])
            else:
                pieces.append([start, stop])
        return [(start, stop, self.words(start, stop)) for start, stop in pieces]


def printed_lines(page) -> list[PrintedLine]:
    import pypdfium2 as pdfium

    text = page.get_textpage()
    lines: list[PrintedLine] = []
    chars = []
    for index in range(text.count_chars()):
        char = text.get_text_range(index, 1).replace("\ufffe", "-")  # PDFium's mark for a hyphen that ends a line
        if char.strip():
            left, bottom, right, top = text.get_charbox(index, loose=True)  # the font's own height, the same for every letter
            chars.append(((bottom + top) / 2, top - bottom, pdfium.raw.FPDFText_GetFontSize(text, index), left, right, char))
    for middle, height, size, left, right, char in sorted(chars, key=lambda char: -char[0]):
        if not lines or lines[-1].middle - middle > 0.4 * lines[-1].height:
            lines.append(PrintedLine(middle, height, size))
        lines[-1].chars.append((left, right, char))
    return lines


def pdf_extras(document) -> list[str]:
    """What a PDF holds outside its printed words: its properties, attached files, bookmarks, and notes or links on a page."""
    allowed = {"Author": MAKER, "Creator": r"Calc|Microsoft\W+Excel\W.*", "Producer": r"LibreOffice\W.*|Microsoft\W+Excel\W.*",
               "CreationDate": r"D:[\d+\-'Z]+", "ModDate": r"D:[\d+\-'Z]+"}
    extras = [f"property {name}: {value}" for name, value in document.get_metadata_dict().items()
              if value and not re.fullmatch(allowed.get(name, ""), value)]
    extras += ["attached file: " + document.get_attachment(index).get_name() for index in range(document.count_attachments())]
    extras += ["bookmark: " + bookmark.get_title() for bookmark in document.get_toc() if bookmark.get_title() != "Quotation"]
    document.save(copy := io.BytesIO())  # in this copy each page's own list of notes and links is plain, where the file may pack it
    return extras + ["a note or link on a page"] * (b"/Annots" in copy.getvalue())


def read_pdf(path: str) -> dict:
    import pypdfium2 as pdfium

    document = pdfium.PdfDocument(path)
    read: dict = {"header": [], "project_number": [], "terms": [], "pages": len(document), "sections": [], "rows": [], "totals": [],
                  "closing": [], "other": [], "unexpected": pdf_extras(document), "lines": [], "lines_down": [], "paper": "", "logo_places": [],
                  "printer": "Excel" if "Excel" in document.get_metadata_dict()["Producer"] else "LibreOffice"}
    edge = None  # the columns' edges, from the table's printed headings
    place = "top"  # then "table", "totals", "terms" and "end"
    margin = 0.0  # where the payment terms' numbers stand
    above = []  # the pieces above the table, each with its left edge and how far down the page it stands
    heading_down = 0.0  # how far down page 1 the table's headings stand
    number_line = None  # where the project number's last line stands: its left edge and height on the page
    for page_number, page in enumerate(document, 1):
        width, height = page.get_size()
        paper = "A4 portrait" if abs(width - A4[0]) < 1 and abs(height - A4[1]) < 1 else f"{width:.0f} x {height:.0f} points"
        read["paper"] = paper if read["paper"] in {"", paper} else f"{read['paper']}, then {paper}"
        for picture in page.get_objects():
            if isinstance(picture, pdfium.PdfImage):
                left, bottom, right, top = picture.get_bounds()
                box = [round(value, 1) for value in (left, height - top, right - left, top - bottom)]
                read["logo_places"].append({"page": page_number, "box": box})
        table = False  # on this page, below the table's headings
        for line in printed_lines(page):
            fields = line.fields()
            words = [field[2] for field in fields]
            read["lines"].append(" ".join(words))
            if words == HEADINGS:
                heading_down = heading_down or height - line.middle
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
                    read["rows"].append({"position": position, "quantity": quantity, "description": [description], "amount": amount})
                    continue
                if read["rows"] and not amount and (quantity or description):  # wide words and quantities wrap onto the lines below
                    read["rows"][-1]["quantity"] = " ".join(filter(None, [read["rows"][-1]["quantity"], quantity]))
                    read["rows"][-1]["description"] += [description] if description else []
                    continue
            if words == [TERMS] or words == [NOTES]:
                place = "terms" if words == [TERMS] else "end"
                if place == "terms":
                    margin = fields[0][0]
                    continue
            elif place == "terms" and abs(fields[0][0] - margin) < 3:
                read["terms"].append([words[0], [" ".join(words[1:])]])
                continue
            elif place == "terms" and read["terms"]:  # a long term wraps onto the lines below, beside no number
                read["terms"][-1][1].append(" ".join(words))
                continue
            for start, _right, text in fields:
                if text.startswith(PROJECT_NUMBER):
                    read["project_number"].append(text[len(PROJECT_NUMBER):].strip())
                    number_line = (start, line.middle)
                elif number_line and abs(start - number_line[0]) < 1 and 0 < number_line[1] - line.middle < 1.6 * line.height:
                    read["project_number"].append(text)  # right below it: a long number runs over more lines
                    number_line = (start, line.middle)
                elif place == "top":
                    above.append((start, text, height - line.middle))
                else:
                    read["other" if place == "table" else "closing"].append(text)
    # The header stands at the left, up to the table's words column; the company's own details stand beside it.
    for start, text, down in above:
        at_left = edge and start < edge["service"]
        read["header" if at_left else "other"].append(text)
        if at_left and not read["lines_down"]:
            read["lines_down"] = [round(down, 1), round(heading_down, 1)]
    read["rows"] = [row | quantity_and_unit(row["quantity"]) for row in read["rows"]]
    read["table"] = [round(edge["left"], 1), round(edge["right"], 1)] if edge else None
    return read


if __name__ == "__main__":
    kind, file_path = sys.argv[1:3]
    print(json.dumps({"xlsx": read_xlsx, "xlsx-cells": read_xlsx_cells, "pdf": read_pdf}[kind](file_path)))
