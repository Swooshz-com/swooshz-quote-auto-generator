import base64
import csv
import copy
import hashlib
import html
import io
import json
import os
import re
import shutil
import sys
import subprocess
import tempfile
import unittest
import unicodedata
from unittest import mock
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET


ROOT = Path(__file__).resolve().parents[1]
QUOTE_GENERATOR_FIXTURE_ROOT = ROOT / "tests" / "fixtures" / "quote-generator"
KONCEPT_PROFILE = QUOTE_GENERATOR_FIXTURE_ROOT / "profiles" / "synthetic-exhibition-fixture-template"
KONCEPT_CATALOG = QUOTE_GENERATOR_FIXTURE_ROOT / "pricing-references" / "synthetic-exhibition-fixture-pricing" / "pricing-catalog.json"
KONCEPT_LAYOUT = KONCEPT_PROFILE / "quotation-layout.xlsx"
REPO_DEFAULT_LAYOUT = ROOT / "templates" / "quote-layout" / "quotation-layout.xlsx"
SANITIZED_LOGO_PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/p9sAAAAASUVORK5CYII="
)
SANITIZED_LOGO_DATA_URL = "data:image/png;base64," + base64.b64encode(SANITIZED_LOGO_PNG_BYTES).decode("ascii")
sys.path.insert(0, str(ROOT / "scripts"))

import generate_quote as quote
import build_pricing_catalog as pricing_catalog


NS_MAIN = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
NS_DRAWING = "{http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing}"
NS_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
NS_REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
NS_PACKAGE_REL = "{http://schemas.openxmlformats.org/package/2006/relationships}"
NS_CONTENT_TYPES = "{http://schemas.openxmlformats.org/package/2006/content-types}"
NS_CP = "{http://schemas.openxmlformats.org/package/2006/metadata/core-properties}"
NS_DC = "{http://purl.org/dc/elements/1.1/}"
NS_MC_IGNORABLE = "{http://schemas.openxmlformats.org/markup-compatibility/2006}Ignorable"
COL_SECTION_NO = 0
COL_DEFAULT_QUANTITY = 1
COL_DESCRIPTION = 2
COL_DEFAULT_ESTIMATE = 5
COL_COST = 7
COL_GST = 8
COL_MARKUP = 9
COL_REMARKS = 11


def cell_value(root, ref):
    for cell in root.iter(f"{NS_MAIN}c"):
        if cell.attrib.get("r") != ref:
            continue
        inline = cell.find(f"{NS_MAIN}is")
        if inline is not None:
            return "".join(t.text or "" for t in inline.iter(f"{NS_MAIN}t"))
        value = cell.find(f"{NS_MAIN}v")
        return value.text if value is not None else ""
    return ""


def find_cell_ref(root, expected):
    for cell in root.iter(f"{NS_MAIN}c"):
        if cell_value(root, cell.attrib.get("r", "")) == expected:
            return cell.attrib.get("r", "")
    return ""


def find_acceptance_sequence_ref(root, expected):
    """Find complete acceptance text across its explicitly reflowed right-column rows."""
    cells = sorted(
        [(quote.parse_cell_ref(c.attrib["r"])[0], c.attrib["r"])
         for c in root.iter(f"{NS_MAIN}c") if re.fullmatch(r"E\d+", c.attrib.get("r", ""))],
    )
    for index, (_, ref) in enumerate(cells):
        text = ""
        for _, next_ref in cells[index:]:
            text += cell_value(root, next_ref)
            if text == expected:
                return ref
            if not expected.startswith(text):
                break
    return ""


def find_cell_refs(root, expected):
    return [
        cell.attrib.get("r", "")
        for cell in root.iter(f"{NS_MAIN}c")
        if cell_value(root, cell.attrib.get("r", "")) == expected
    ]


def cell(root, ref):
    for item in root.iter(f"{NS_MAIN}c"):
        if item.attrib.get("r") == ref:
            return item
    raise AssertionError(f"Cell {ref} was not written")


def cell_inline_runs(root, ref):
    inline = cell(root, ref).find(f"{NS_MAIN}is")
    if inline is None:
        return []
    runs = inline.findall(f"{NS_MAIN}r")
    if not runs:
        text = inline.find(f"{NS_MAIN}t")
        return [((text.text if text is not None else ""), False, False, False)]
    result = []
    for run in runs:
        text = "".join(text_node.text or "" for text_node in run.findall(f"{NS_MAIN}t"))
        run_props = run.find(f"{NS_MAIN}rPr")
        bold = run_props.find(f"{NS_MAIN}b") if run_props is not None else None
        result.append(
            (
                text,
                bold is not None and bold.attrib.get("val", "1") not in {"0", "false", "False"},
                run_props is not None and run_props.find(f"{NS_MAIN}i") is not None,
                run_props is not None and run_props.find(f"{NS_MAIN}u") is not None,
            )
        )
    return result


def cell_inline_run_fonts(root, ref):
    inline = cell(root, ref).find(f"{NS_MAIN}is")
    if inline is None:
        return []
    result = []
    for run in inline.findall(f"{NS_MAIN}r"):
        text = "".join(text_node.text or "" for text_node in run.findall(f"{NS_MAIN}t"))
        run_props = run.find(f"{NS_MAIN}rPr")
        font = run_props.find(f"{NS_MAIN}rFont") if run_props is not None else None
        size = run_props.find(f"{NS_MAIN}sz") if run_props is not None else None
        result.append((
            text,
            font.attrib.get("val") if font is not None else "",
            size.attrib.get("val") if size is not None else "",
        ))
    return result


def drawing_paragraph_runs(root):
    paragraphs = []
    for paragraph in root.findall(f".//{NS_A}p"):
        runs = []
        for run in paragraph.findall(f"{NS_A}r"):
            text = "".join(text_node.text or "" for text_node in run.findall(f"{NS_A}t"))
            run_props = run.find(f"{NS_A}rPr")
            runs.append(
                (
                    text,
                    run_props is not None and run_props.attrib.get("b") == "1",
                    run_props is not None and run_props.attrib.get("i") == "1",
                    run_props is not None and run_props.attrib.get("u") == "sng",
                )
            )
        if runs:
            paragraphs.append(runs)
    return paragraphs


def drawing_with_picture_xml(name="Product Screenshot", rel_id="rId5"):
    root = ET.Element(f"{NS_DRAWING}wsDr")
    anchor = ET.SubElement(root, f"{NS_DRAWING}twoCellAnchor")
    from_marker = ET.SubElement(anchor, f"{NS_DRAWING}from")
    for tag, value in (("col", "0"), ("colOff", "0"), ("row", "0"), ("rowOff", "0")):
        ET.SubElement(from_marker, f"{NS_DRAWING}{tag}").text = value
    to_marker = ET.SubElement(anchor, f"{NS_DRAWING}to")
    for tag, value in (("col", "1"), ("colOff", "0"), ("row", "1"), ("rowOff", "0")):
        ET.SubElement(to_marker, f"{NS_DRAWING}{tag}").text = value
    pic = ET.SubElement(anchor, f"{NS_DRAWING}pic")
    nv_pic_pr = ET.SubElement(pic, f"{NS_DRAWING}nvPicPr")
    ET.SubElement(nv_pic_pr, f"{NS_DRAWING}cNvPr", {"id": "9", "name": name})
    ET.SubElement(nv_pic_pr, f"{NS_DRAWING}cNvPicPr")
    blip_fill = ET.SubElement(pic, f"{NS_DRAWING}blipFill")
    ET.SubElement(blip_fill, f"{NS_A}blip", {f"{NS_REL}embed": rel_id})
    ET.SubElement(pic, f"{NS_DRAWING}spPr")
    ET.SubElement(anchor, f"{NS_DRAWING}clientData")
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def empty_drawing_xml():
    return ET.tostring(ET.Element(f"{NS_DRAWING}wsDr"), encoding="utf-8", xml_declaration=True)


def drawing_rels_xml(*relationships):
    root = ET.Element(f"{NS_PACKAGE_REL}Relationships")
    for rel_id, target in relationships:
        ET.SubElement(
            root,
            f"{NS_PACKAGE_REL}Relationship",
            {
                "Id": rel_id,
                "Type": "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image",
                "Target": target,
            },
        )
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def empty_content_types_xml():
    return (
        b'<?xml version="1.0" encoding="UTF-8"?>'
        b'<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types" />'
    )


def content_type_overrides(root):
    return {
        child.attrib.get("PartName"): child.attrib.get("ContentType")
        for child in root.findall(f"{NS_CONTENT_TYPES}Override")
    }


def cell_style(root, ref):
    for cell in root.iter(f"{NS_MAIN}c"):
        if cell.attrib.get("r") == ref:
            return int(cell.attrib["s"])
    raise AssertionError(f"Cell {ref} was not written")


def border_for_style(styles_root, style_id):
    cell_xfs = styles_root.find(f"{NS_MAIN}cellXfs")
    borders = styles_root.find(f"{NS_MAIN}borders")
    border_id = int(cell_xfs[style_id].attrib.get("borderId", "0"))
    return borders[border_id]


def font_for_style(styles_root, style_id):
    cell_xfs = styles_root.find(f"{NS_MAIN}cellXfs")
    fonts = styles_root.find(f"{NS_MAIN}fonts")
    font_id = int(cell_xfs[style_id].attrib.get("fontId", "0"))
    return fonts[font_id]


def alignment_for_style(styles_root, style_id):
    cell_xfs = styles_root.find(f"{NS_MAIN}cellXfs")
    return cell_xfs[style_id].find(f"{NS_MAIN}alignment")


def num_fmt_for_style(styles_root, style_id):
    cell_xfs = styles_root.find(f"{NS_MAIN}cellXfs")
    return cell_xfs[style_id].attrib.get("numFmtId")


def num_fmt_code_for_style(styles_root, style_id):
    num_fmt_id = num_fmt_for_style(styles_root, style_id)
    num_fmts = styles_root.find(f"{NS_MAIN}numFmts")
    if num_fmts is not None:
        for num_fmt in num_fmts.findall(f"{NS_MAIN}numFmt"):
            if num_fmt.attrib.get("numFmtId") == num_fmt_id:
                return num_fmt.attrib.get("formatCode")
    return num_fmt_id


def font_color(font):
    color = font.find(f"{NS_MAIN}color")
    return color.attrib if color is not None else {}


def font_name(font):
    name = font.find(f"{NS_MAIN}name")
    return name.attrib.get("val") if name is not None else ""


def font_size(font):
    size = font.find(f"{NS_MAIN}sz")
    return size.attrib.get("val") if size is not None else ""


def worksheet_formulas(root):
    return [formula.text or "" for formula in root.iter(f"{NS_MAIN}f")]


def defined_name_text(workbook, name):
    defined_name = workbook.find(f"{NS_MAIN}definedNames/{NS_MAIN}definedName[@name='{name}']")
    return defined_name.text if defined_name is not None else ""


def drawing_anchor_geometry(anchor, shape_name):
    def marker_values(marker_name):
        marker = anchor.find(f"{NS_DRAWING}{marker_name}")
        return tuple(
            (tag, marker.find(f"{NS_DRAWING}{tag}").text)
            for tag in ("col", "colOff", "row", "rowOff")
        )

    shape = anchor.find(f"{NS_DRAWING}{shape_name}")
    shape_pr = shape.find(f"{NS_DRAWING}spPr") if shape is not None else None
    xfrm = shape_pr.find(f"{NS_A}xfrm") if shape_pr is not None else None
    body_pr = shape.find(f"{NS_DRAWING}txBody/{NS_A}bodyPr") if shape is not None else None
    return {
        "from": marker_values("from"),
        "to": marker_values("to"),
        "off": tuple(sorted((xfrm.find(f"{NS_A}off").attrib if xfrm is not None and xfrm.find(f"{NS_A}off") is not None else {}).items())),
        "ext": tuple(sorted((xfrm.find(f"{NS_A}ext").attrib if xfrm is not None and xfrm.find(f"{NS_A}ext") is not None else {}).items())),
        "body_pr": tuple(sorted((body_pr.attrib if body_pr is not None else {}).items())),
    }


def row_break_ids(sheet):
    row_breaks = sheet.find(f"{NS_MAIN}rowBreaks")
    if row_breaks is None:
        return []
    return [int(brk.attrib["id"]) for brk in row_breaks.findall(f"{NS_MAIN}brk")]


def payload_row_numbers(sheet):
    rows = set()
    for cell in sheet.iter(f"{NS_MAIN}c"):
        has_payload = cell.find(f"{NS_MAIN}f") is not None
        value = cell.find(f"{NS_MAIN}v")
        if value is not None and (value.text or "").strip():
            has_payload = True
        inline = cell.find(f"{NS_MAIN}is")
        if inline is not None and any((text.text or "").strip() for text in inline.iter(f"{NS_MAIN}t")):
            has_payload = True
        if has_payload:
            rows.add(quote.parse_cell_ref(cell.attrib.get("r", "A1"))[0])
    return rows


def no_trailing_blank_print_page(sheet, workbook):
    payload_rows = payload_row_numbers(sheet)
    if not payload_rows:
        return True
    breaks = row_break_ids(sheet)
    last_print = int(defined_name_text(workbook, "_xlnm.Print_Area").rsplit("$", 1)[-1])
    page_starts = [1] + [break_id + 1 for break_id in breaks]
    page_ends = breaks + [last_print]
    last_start, last_end = list(zip(page_starts, page_ends))[-1]
    return any(last_start <= row <= last_end for row in payload_rows)


def column_widths(sheet):
    widths = {}
    cols = sheet.find(f"{NS_MAIN}cols")
    if cols is None:
        return widths
    for col in cols.findall(f"{NS_MAIN}col"):
        min_col = int(col.attrib["min"])
        max_col = int(col.attrib["max"])
        for col_number in range(min_col, max_col + 1):
            widths[col_number] = col.attrib.get("width")
    return widths


def merge_refs(sheet):
    merge_cells = sheet.find(f"{NS_MAIN}mergeCells")
    if merge_cells is None:
        return []
    return [merge_cell.attrib.get("ref") for merge_cell in merge_cells.findall(f"{NS_MAIN}mergeCell")]


def dimension_last_row(sheet):
    dimension = sheet.find(f"{NS_MAIN}dimension")
    ref = dimension.attrib.get("ref", "") if dimension is not None else ""
    match = re.search(r"([0-9]+)$", ref)
    return int(match.group(1)) if match else 0


def style_counts(styles_root):
    counts = {}
    for name in ("cellXfs", "fonts", "fills", "borders", "numFmts"):
        node = styles_root.find(f"{NS_MAIN}{name}")
        counts[name] = int(node.attrib.get("count", len(node))) if node is not None else 0
    return counts


def xml_local_name(node):
    return node.tag.rsplit("}", 1)[-1]


def empty_addressed_cell_refs(path):
    refs = []
    with zipfile.ZipFile(path) as zf:
        for name in sorted(item for item in zf.namelist() if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", item)):
            sheet = ET.fromstring(zf.read(name))
            for cell_node in sheet.iter(f"{NS_MAIN}c"):
                has_content = (
                    cell_node.find(f"{NS_MAIN}v") is not None
                    or cell_node.find(f"{NS_MAIN}is") is not None
                    or cell_node.find(f"{NS_MAIN}f") is not None
                )
                if cell_node.attrib.get("r") and not has_content:
                    refs.append(f"{name}!{cell_node.attrib['r']}")
    return refs


def excel_col(index):
    result = ""
    index += 1
    while index:
        index, rem = divmod(index - 1, 26)
        result = chr(65 + rem) + result
    return result


def synthetic_sectioned_pricing_workbook_bytes(include_visuals=True):
    catalog = json.loads(KONCEPT_CATALOG.read_text(encoding="utf-8"))
    rows = []
    price_row_numbers = []
    current_section = ""

    for item in catalog["items"]:
        section = item["section"]
        if section != current_section:
            rows.append([item.get("category_order"), None, section])
            current_section = section
        row = [None] * 12
        row[COL_DEFAULT_QUANTITY] = item.get("default_quantity")
        row[COL_DESCRIPTION] = item["description"]
        row[COL_DEFAULT_ESTIMATE] = item.get("default_quote_amount")
        row[COL_COST] = item["internal_cost"]
        row[COL_GST] = item.get("gst_multiplier")
        row[COL_MARKUP] = item["markup_multiplier"]
        row[COL_REMARKS] = "; ".join(item.get("remarks") or [])
        rows.append(row)
        price_row_numbers.append(len(rows))

    def cell_xml(row_number, col_number, value):
        if value in (None, ""):
            return ""
        ref = f"{excel_col(col_number)}{row_number}"
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return f'<c r="{ref}"><v>{value}</v></c>'
        return f'<c r="{ref}" t="inlineStr"><is><t>{html.escape(str(value))}</t></is></c>'

    sheet_rows = []
    for row_number, row in enumerate(rows, start=1):
        cells = "".join(cell_xml(row_number, col_number, value) for col_number, value in enumerate(row))
        sheet_rows.append(f'<row r="{row_number}">{cells}</row>')
    drawing = '<drawing r:id="rId1"/>' if include_visuals else ""
    worksheet = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        "<sheetData>"
        + "".join(sheet_rows)
        + f"</sheetData>{drawing}</worksheet>"
    )

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Default Extension="png" ContentType="image/png"/>
<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>
<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>
<Override PartName="/xl/drawings/drawing1.xml" ContentType="application/vnd.openxmlformats-officedocument.drawing+xml"/>
</Types>""")
        zf.writestr("_rels/.rels", """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>
</Relationships>""")
        zf.writestr("xl/workbook.xml", """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
<sheets><sheet name="Pricing" sheetId="1" r:id="rId1"/></sheets>
</workbook>""")
        zf.writestr("xl/_rels/workbook.xml.rels", """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>
</Relationships>""")
        zf.writestr("xl/worksheets/sheet1.xml", worksheet)
        if include_visuals:
            zf.writestr("xl/worksheets/_rels/sheet1.xml.rels", """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/drawing" Target="../drawings/drawing1.xml"/>
</Relationships>""")
            anchors = []
            rels = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
                    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">']
            for index, row_number in enumerate(price_row_numbers[:6], start=1):
                rel_id = f"rId{index}"
                zero_based_row = row_number - 1
                anchors.append(f"""
<xdr:twoCellAnchor>
  <xdr:from><xdr:col>3</xdr:col><xdr:colOff>0</xdr:colOff><xdr:row>{zero_based_row}</xdr:row><xdr:rowOff>0</xdr:rowOff></xdr:from>
  <xdr:to><xdr:col>4</xdr:col><xdr:colOff>0</xdr:colOff><xdr:row>{zero_based_row + 1}</xdr:row><xdr:rowOff>0</xdr:rowOff></xdr:to>
  <xdr:pic><xdr:nvPicPr><xdr:cNvPr id="{index}" name="Synthetic visual {index}"/><xdr:cNvPicPr/></xdr:nvPicPr><xdr:blipFill><a:blip r:embed="{rel_id}"/><a:stretch><a:fillRect/></a:stretch></xdr:blipFill><xdr:spPr/></xdr:pic>
  <xdr:clientData/>
</xdr:twoCellAnchor>""")
                rels.append(
                    f'<Relationship Id="{rel_id}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="../media/image{index}.png"/>'
                )
                zf.writestr(f"xl/media/image{index}.png", SANITIZED_LOGO_PNG_BYTES)
            rels.append("</Relationships>")
            zf.writestr("xl/drawings/drawing1.xml", """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<xdr:wsDr xmlns:xdr="http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">"""
                + "".join(anchors)
                + "</xdr:wsDr>")
            zf.writestr("xl/drawings/_rels/drawing1.xml.rels", "\n".join(rels))
    return buffer.getvalue()


def manual_print_page_for_row(row_number):
    if row_number <= quote.FIRST_PRINT_PAGE_END_ROW:
        return 1
    return 2 + ((row_number - quote.CONTINUATION_PAGE_START_ROW) // quote.CONTINUATION_PAGE_HEIGHT)


def declared_xml_prefixes(xml_text, root_name):
    match = re.search(rf"<(?:[A-Za-z0-9_.-]+:)?{re.escape(root_name)}\b[^>]*>", xml_text)
    if not match:
        raise AssertionError(f"Could not find <{root_name}> start tag")
    return set(re.findall(r"\sxmlns:([A-Za-z0-9_.-]+)=", match.group(0)))


def logo_data_url():
    return SANITIZED_LOGO_DATA_URL


def non_square_logo_data_url():
    from PIL import Image, ImageDraw

    image = Image.new("RGB", (640, 160), "white")
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, 319, 159), fill="#16324f")
    draw.rectangle((320, 0, 639, 159), fill="#f28f3b")
    draw.rectangle((24, 24, 616, 136), outline="#ffffff", width=8)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


LOGO_EDGE_COLORS = {
    "left": (230, 15, 35),
    "right": (15, 210, 40),
    "top": (20, 60, 240),
    "bottom": (240, 20, 220),
}


def edge_marked_logo_data_url():
    from PIL import Image, ImageDraw

    image = Image.open(io.BytesIO(base64.b64decode(non_square_logo_data_url().split(",", 1)[1]))).convert("RGB")
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 16, 15, 143), fill=LOGO_EDGE_COLORS["left"])
    draw.rectangle((624, 16, 639, 143), fill=LOGO_EDGE_COLORS["right"])
    draw.rectangle((0, 0, 639, 15), fill=LOGO_EDGE_COLORS["top"])
    draw.rectangle((0, 144, 639, 159), fill=LOGO_EDGE_COLORS["bottom"])
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


def logo_edge_bbox(image, edge, near=None):
    """Bounding box of one logo edge marker; `near` limits the search to the drawn logo's pixel box.

    The quotation itself prints red text (the exclusions), so a whole-page search for the red
    left-edge marker would also find that text.
    """
    color = LOGO_EDGE_COLORS[edge]
    matches = lambda pixel: all(abs(pixel[i] - color[i]) < 30 for i in range(3))
    if near is None:
        return raster_bbox(image, matches)
    margin = 8
    left, top = max(0, int(near[0]) - margin), max(0, int(near[1]) - margin)
    right, bottom = min(image.width, int(near[2]) + margin + 1), min(image.height, int(near[3]) + margin + 1)
    found = raster_bbox(image.crop((left, top, right, bottom)), matches)
    return None if found is None else (found[0] + left, found[1] + top, found[2] + left, found[3] + top)


def header_fidelity_case():
    brief = commercial_test_brief({
        "company": {
            "name": "Boundary Header Co",
            "header_lines": ["Boundary Header Co", "1 Boundary Road"],
            "logo_data_url": edge_marked_logo_data_url(),
        },
        "project_number": "HEADER-FIDELITY-001",
        "project": {"title": "Header V2 Fidelity"},
    })
    price = quote.PriceRow(1, "Graphics", "Boundary component", "sqm", 120, 1, 1, "")
    lines = [
        quote.QuoteLine(
            section=f"Layout Section {index}", quantity=2, unit="sqm",
            description=f"Boundary component {index:02d}", pricing_keyword="Boundary component",
            display_price="", matched_price=price, amount=240,
            match_status="matched", match_candidates=[],
        )
        for index in range(1, 46)
    ]
    return brief, lines


def continuation_acceptance_fidelity_case():
    brief, lines = header_fidelity_case()
    brief["standard_notes"].append("Final continuation note")
    return brief, lines[:22]


def run016_optional_text_pagination_case():
    brief, lines = header_fidelity_case()
    lines = lines[:19]
    lines[-1].description = (
        "Run-016 synthetic render and print clearance detail "
        + "with repeated measurements and documentation " * 2
    )
    notes = [
        f"Run-016 note {index:02d}: long optional text requires controlled horizontal reflow and continuation admission across the print page boundary."
        for index in range(1, 11)
    ]
    brief.update({
        "payment_terms": [],
        "terms_heading": "",
        "notes_heading": "Notes",
        "standard_notes": notes,
    })
    return brief, lines


def long_optional_text_pagination_case():
    brief, lines = run016_optional_text_pagination_case()
    payment_terms = [
        "PAYMENT MILESTONE: 50% deposit becomes due after the approved quotation and scope are received in writing by the project team before fabrication begins.",
        "FINAL MILESTONE: Remaining 50% is due before delivery after the completed exhibit has been reviewed and approved by the client at the venue.",
    ]
    notes = [
        f"Standard note {index:02d}: the client must confirm dimensions, surface finishes, electrical details, delivery windows, and site access in writing before fabrication starts; later changes require a written scope review."
        for index in range(1, 7)
    ]
    rich_payment_terms = [
        "<div>PAYMENT MILESTONE: <strong>50% deposit</strong> becomes due after the approved quotation and scope are received in writing by the project team before fabrication begins.</div>",
        "<div>FINAL MILESTONE: <em>Remaining 50%</em> is due before delivery after the completed exhibit has been reviewed and approved by the client at the venue.</div>",
    ]
    rich_notes = [
        "<div>Standard note 01: the client must confirm dimensions, surface finishes, electrical details, delivery windows, and <u>site access</u> in writing before fabrication starts; later changes require a written scope review.</div>",
        *[f"<div>{html.escape(note)}</div>" for note in notes[1:]],
    ]
    brief.update({
        "terms_heading": "Payment Terms",
        "payment_terms": payment_terms,
        "notes_heading": "Standard Notes",
        "standard_notes": notes,
        "rich_text": {
            "termsHeading": "<div><strong>Payment Terms</strong></div>",
            "paymentTerms": "".join(rich_payment_terms),
            "notesHeading": "<div><strong>Standard Notes</strong></div>",
            "standardNotes": "".join(rich_notes),
        },
    })
    return brief, lines


def optional_text_capacity_case(entry_kind, row_count):
    brief, lines = header_fidelity_case()
    # Room on page 1 for the totals and the red exclusions block, so the text starts a fresh page.
    lines = lines[:11]
    for line in lines:
        line.section = "Capacity Boundary"
    row_texts = ["BOLDITALICUNDERLINE" + "x" * (quote.OPTIONAL_TEXT_LINE_MAX_WIDTH_EM - 19)]
    row_texts.extend(f"R{index:03d}" + "x" * (quote.OPTIONAL_TEXT_LINE_MAX_WIDTH_EM - 4) for index in range(1, row_count))
    full_text = "".join(row_texts)
    rich_html = (
        "<div><strong>"
        + row_texts[0][:4]
        + "</strong><em>"
        + row_texts[0][4:10]
        + "</em><u>"
        + row_texts[0][10:19]
        + "</u>"
        + html.escape(row_texts[0][19:] + "".join(row_texts[1:]))
        + "</div>"
    )
    brief.update({
        "terms_heading": "",
        "payment_terms": [full_text] if entry_kind == "payment_terms" else [],
        "notes_heading": "",
        "standard_notes": [full_text] if entry_kind == "standard_notes" else [],
        "rich_text": {
            "paymentTerms": rich_html if entry_kind == "payment_terms" else "",
            "standardNotes": rich_html if entry_kind == "standard_notes" else "",
        },
    })
    return brief, lines, full_text, row_texts


def pdf_text_bbox(textpage, phrase):
    text = textpage.get_text_range() or ""
    start = text.find(phrase)
    if start < 0:
        raise AssertionError(f"PDF text does not contain {phrase!r}: {text[:400]!r}")
    boxes = [
        textpage.get_charbox(index)
        for index in range(start, start + len(phrase))
        if not text[index].isspace()
    ]
    if not boxes:
        raise AssertionError(f"PDF text phrase has no measurable characters: {phrase!r}")
    return (
        min(box[0] for box in boxes),
        min(box[1] for box in boxes),
        max(box[2] for box in boxes),
        max(box[3] for box in boxes),
    )


def normalized_pdf_phrase_bbox(textpage, phrase):
    text = textpage.get_text_range() or ""
    normalized_characters = []
    source_indexes = []
    previous_space = False
    for index, character in enumerate(text):
        if character.isspace():
            if normalized_characters and not previous_space:
                normalized_characters.append(" ")
                source_indexes.append(index)
            previous_space = True
        else:
            normalized_characters.append(character)
            source_indexes.append(index)
            previous_space = False

    normalized = "".join(normalized_characters).strip()
    expected = re.sub(r"\s+", " ", phrase).strip()
    start = normalized.find(expected)
    if start < 0:
        raise AssertionError(f"PDF text does not contain {expected!r}: {normalized[:400]!r}")
    boxes = [
        textpage.get_charbox(source_indexes[index])
        for index in range(start, start + len(expected))
        if not normalized[index].isspace()
    ]
    if not boxes:
        raise AssertionError(f"PDF text phrase has no measurable characters: {expected!r}")
    return (
        min(box[0] for box in boxes),
        min(box[1] for box in boxes),
        max(box[2] for box in boxes),
        max(box[3] for box in boxes),
    )


def pdf_phrase_font_weights(textpage, phrase):
    text = textpage.get_text_range() or ""
    start = text.find(phrase)
    if start < 0:
        raise AssertionError(f"PDF text does not contain {phrase!r}")
    weights = []
    for index in range(start, start + len(phrase)):
        if text[index].isspace():
            continue
        text_object = textpage.get_textobj(index)
        if text_object is None:
            continue
        font = text_object.get_font()
        if font is not None:
            weights.append(font.get_weight())
    return weights


def is_regular_carlito_font_name(name):
    return name in ("Carlito", "Carlito-Regular")


def pdf_phrase_font_names(textpage, phrase):
    text = textpage.get_text_range() or ""
    start = text.find(phrase)
    if start < 0:
        raise AssertionError(f"PDF text does not contain {phrase!r}")
    names = []
    for index in range(start, start + len(phrase)):
        if text[index].isspace():
            continue
        text_object = textpage.get_textobj(index)
        if text_object is None:
            continue
        font = text_object.get_font()
        if font is not None:
            names.append(font.get_base_name())
    return names


def raster_bbox(image, pixel_predicate):
    pixels = image.load()
    coordinates = [
        (x, y)
        for y in range(image.height)
        for x in range(image.width)
        if pixel_predicate(pixels[x, y])
    ]
    if not coordinates:
        return None
    return (
        min(x for x, _ in coordinates),
        min(y for _, y in coordinates),
        max(x for x, _ in coordinates) + 1,
        max(y for _, y in coordinates) + 1,
    )


def synthetic_logo_bbox(image):
    def is_logo_pixel(pixel):
        red, green, blue = pixel[:3]
        blue_panel = red < 100 and green < 135 and blue < 175 and blue - red >= 20 and blue - green >= 10
        orange_panel = red > 160 and green > 70 and blue < 130 and red - green >= 35 and green - blue >= 15
        return blue_panel or orange_panel

    return raster_bbox(image, is_logo_pixel)


def raster_ink_score(image, bbox, padding=4):
    left, top, right, bottom = bbox
    left = max(0, left - padding)
    top = max(0, top - padding)
    right = min(image.width, right + padding)
    bottom = min(image.height, bottom + padding)
    pixels = image.load()
    score = 0
    for y in range(top, bottom):
        for x in range(left, right):
            score += max(0, 255 - min(pixels[x, y][:3]))
    return score


def pdf_bbox_to_pixels(bbox, page_size, scale):
    left, bottom, right, top = bbox
    page_width, page_height = page_size
    return (
        round(left * scale),
        round((page_height - top) * scale),
        round(right * scale),
        round((page_height - bottom) * scale),
    )


def make_nonbold_header_control(source_path, target_path):
    with zipfile.ZipFile(source_path) as source_zip:
        parts = {name: source_zip.read(name) for name in source_zip.namelist()}

    sheet = ET.fromstring(parts["xl/worksheets/sheet1.xml"])
    styles = ET.fromstring(parts["xl/styles.xml"])
    cell_xfs = styles.find(f"{NS_MAIN}cellXfs")
    fonts = styles.find(f"{NS_MAIN}fonts")
    font_ids = {
        int(cell_xfs[cell_style(sheet, ref)].attrib.get("fontId", "0"))
        for ref in ("A20", "B20", "C20", "E20")
    }
    for font_id in font_ids:
        font = fonts[font_id]
        for child in list(font):
            if child.tag == f"{NS_MAIN}b":
                font.remove(child)
    parts["xl/styles.xml"] = ET.tostring(styles, encoding="utf-8", xml_declaration=True)

    with zipfile.ZipFile(target_path, "w", zipfile.ZIP_DEFLATED) as target_zip:
        for name, content in parts.items():
            target_zip.writestr(name, content)


def commercial_test_brief(updates=None):
    brief = {
        "company_identity": "Saved Quotation Co",
        "quote_date": "2026-06-06",
        "project_number": "SQAG-453-001",
        "client": {
            "name": "Saved Client",
            "attention": "Saved Contact",
            "title": "Director",
            "address": ["1 Saved Road"],
        },
        "project": {"title": "Convergence Booth"},
        "currency": "USD",
        "exchange_rate": 1.37,
        "tax": {"label": "GST", "rate": 0.09},
        "company": {
            "name": "Saved Quotation Co",
            "header_lines": ["Saved Quotation Co", "1 Saved Road"],
            "logo_data_url": logo_data_url(),
        },
        "acceptance": {
            "company_name": "Saved Quotation Co",
            "text": "Saved acceptance",
            "person_label": "Saved person",
            "stamp_label": "Saved stamp",
            "date_label": "Saved date",
        },
        "signature": {
            "company_signatory": "Saved Signatory",
            "company_title": "Saved Title",
            "company_date_label": "Saved date",
        },
        "terms_heading": "Saved Terms",
        "payment_terms": ["Saved payment term"],
        "notes_heading": "Saved Notes",
        "standard_notes": ["Saved note"],
        "line_items": [],
    }
    if updates:
        brief.update(updates)
    return brief


def generate_layout_workbook(brief_updates=None, layout_template=KONCEPT_LAYOUT):
    brief = {
        "company_identity": "Koncept Image",
        "quote_date": "2026-06-04",
        "project_number": "KI-TEST-001",
        "client": {
            "name": "Sample Client",
            "attention": "Alex Tan",
            "address": ["10 Sample Street", "#02-03 Sample Building"],
        },
        "project": {
            "title": "Sample Project",
        },
        "line_items": [],
        "payment_terms": [],
        "company": {
            "name": "Koncept Image Pte Ltd",
            "header_lines": ["Koncept Image Pte Limited", "61 Kaki Bukit Ave 1"],
            "logo_data_url": logo_data_url(),
        },
        "acceptance": {
            "company_name": "Koncept Image Pte Ltd",
            "text": "We accept the quotation amount and the terms",
            "person_label": "Person in charge",
            "stamp_label": "Company name & stamp",
            "date_label": "Date:",
        },
        "signature": {
            "company_signatory": "Francies Cheng",
            "company_title": "Director",
            "company_date_label": "Date:",
        },
    }
    if brief_updates:
        brief.update(brief_updates)
    price = quote.PriceRow(
        row_number=1,
        section="Graphics",
        description="m2 of vinyl printed graphics",
        unit_hint="sqm",
        cost=100,
        gst_multiplier=1.09,
        markup=1,
        remark="",
    )
    line = quote.QuoteLine(
        section="Graphics",
        quantity=24,
        unit="sqm",
        description="Vinyl printed graphics for a long booth fascia",
        pricing_keyword="vinyl printed graphics",
        display_price="",
        matched_price=price,
        amount=2400,
        match_status="matched",
        match_candidates=[],
    )
    tmp = tempfile.TemporaryDirectory()
    path = Path(tmp.name) / "quotation.xlsx"
    quote.write_quote_layout_xlsx(layout_template, path, brief, [line])
    return tmp, path


class GenerateQuoteRowsTest(unittest.TestCase):
    def test_pdf_generation_is_opt_in_by_default(self):
        with mock.patch.object(sys, "argv", [
            "generate_quote.py",
            "--brief",
            "brief.json",
            "--template",
            str(KONCEPT_CATALOG),
            "--layout-template",
            str(KONCEPT_LAYOUT),
        ]):
            args = quote.parse_args()

        self.assertEqual(args.pdf_mode, "none")

    def test_pricing_catalog_and_layout_paths_are_explicit_cli_inputs(self):
        with self.assertRaises(SystemExit):
            with mock.patch.object(sys, "argv", ["generate_quote.py", "--brief", "brief.json"]):
                quote.parse_args()

        with mock.patch.object(sys, "argv", [
            "generate_quote.py",
            "--brief",
            "brief.json",
            "--template",
            str(KONCEPT_CATALOG),
            "--layout-template",
            str(KONCEPT_LAYOUT),
        ]):
            args = quote.parse_args()

        self.assertEqual(args.template, KONCEPT_CATALOG)
        self.assertEqual(args.layout_template, KONCEPT_LAYOUT)

    def test_workbook_reader_stops_at_the_last_spreadsheet_column(self):
        def read(reference):
            with tempfile.TemporaryDirectory() as temporary:
                workbook = Path(temporary) / "synthetic.xlsx"
                with zipfile.ZipFile(workbook, "w") as archive:
                    archive.writestr("xl/worksheets/sheet1.xml", (
                        f'<worksheet xmlns="{NS_MAIN[1:-1]}"><sheetData><row r="1"><c r="{reference}"><v>7</v></c>'
                        "</row></sheetData></worksheet>"
                    ))
                return quote.read_first_sheet_rows_with_numbers(workbook)

        # XFD is the last column a spreadsheet has (16,384).
        [(row_number, values)] = read("XFD1")
        self.assertEqual((row_number, len(values), values[-1]), (1, 16_384, 7))
        for reference in ("XFE1", "ZZZ1"):
            with self.subTest(reference=reference), self.assertRaisesRegex(ValueError, "exceeds XLSX limits"):
                read(reference)

    def test_xlsx_catalog_builder_collapses_continuation_rows(self):
        rows = [
            [1, None, "Booth Structure"],
            [None, None, "m length single side partition wall at height 2.4m", None, None, 0, None, 180, None, 1.5, None, "Backwall or any partition"],
            [None, None, "wooden construct in painted finished as per design proposal", None, None, None, None, None, None, None, None, "PAINTED"],
            [None, None, "sets of 3D backlit lettering", None, None, 0, None, 400, 1.09, 1.5, None, "Backlit Lettering"],
            [None, None, None, None, None, None, None, None, None, None, None, "NOTE: Per set max 2m long"],
        ]
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "source.xlsx"
            quote.write_minimal_xlsx(source, rows)

            catalog = pricing_catalog.build_catalog(source, source_label="source.xlsx")

        self.assertEqual(catalog["schema_version"], 1)
        self.assertNotIn("source", catalog)
        self.assertEqual(len(catalog["items"]), 2)

        wall = catalog["items"][0]
        self.assertEqual(wall["id"], "booth-structure-single-side-partition-wall-at-height-2-4m-wooden-construct-in-painted-finished-as-per-design-proposal")
        self.assertNotIn("source_row", wall)
        self.assertEqual(wall["section"], "Booth Structure")
        self.assertEqual(wall["description"], "m length single side partition wall at height 2.4m; wooden construct in painted finished as per design proposal")
        self.assertEqual(wall["remarks"], ["Backwall or any partition", "PAINTED"])
        self.assertEqual(wall["unit_hint"], "m length")
        self.assertIn("single side partition wall at height 2.4m", wall["aliases"])

        lettering = catalog["items"][1]
        self.assertEqual(lettering["id"], "booth-structure-3d-backlit-lettering")
        self.assertEqual(lettering["remarks"], ["Backlit Lettering", "NOTE: Per set max 2m long"])

        ai_reference_markdown = pricing_catalog.catalog_to_ai_reference_markdown(catalog)
        self.assertNotIn("source row", ai_reference_markdown)
        self.assertIn("Pricing Catalog AI Reference", ai_reference_markdown)
        self.assertIn("m length single side partition wall at height 2.4m; wooden construct in painted finished as per design proposal", ai_reference_markdown)
        self.assertIn("Backwall or any partition; PAINTED", ai_reference_markdown)

    def test_xlsx_catalog_builder_stores_visual_references_next_to_catalog(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "synthetic-sectioned-pricing.xlsx"
            out = Path(tmp) / "pricing-catalog.json"
            source.write_bytes(synthetic_sectioned_pricing_workbook_bytes())

            catalog = pricing_catalog.build_catalog(
                source,
                source_label="synthetic-sectioned-pricing.xlsx",
                out=out,
            )

            visual_items = [item for item in catalog["items"] if item.get("visual_references")]
            self.assertGreaterEqual(len(visual_items), 5)
            broken_refs = [
                (item["id"], ref)
                for item in visual_items
                for ref in item["visual_references"]
                if not ref.get("source")
                or not ref.get("path")
                or ref.get("data_url")
                or not (out.parent / ref["path"]).is_file()
            ]
            self.assertEqual(broken_refs, [])
            first_ref = visual_items[0]["visual_references"][0]
            self.assertIn("source", first_ref)
            self.assertIn("path", first_ref)
            self.assertNotIn("data_url", first_ref)
            self.assertTrue((out.parent / first_ref["path"]).is_file())

            ai_reference_markdown = pricing_catalog.catalog_to_ai_reference_markdown(catalog)
            self.assertIn("Visual references:", ai_reference_markdown)

    def test_v11_pricing_workbook_has_no_empty_addressed_cells(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "synthetic-sectioned-pricing.xlsx"
            source.write_bytes(synthetic_sectioned_pricing_workbook_bytes())

            self.assertEqual(empty_addressed_cell_refs(source), [])

    def test_extract_price_rows_reads_json_catalog(self):
        catalog_path = KONCEPT_CATALOG
        rows = quote.extract_price_rows(catalog_path)

        self.assertGreaterEqual(len(rows), 20)
        self.assertEqual(rows[0].pricing_id, "synthetic-floors-synthetic-carpet-tile")
        self.assertEqual(rows[0].section, "Synthetic Floors")
        self.assertEqual(rows[0].description, "sqm synthetic carpet tile")
        self.assertEqual(rows[0].unit_hint, "sqm")
        first_catalog_item = json.loads(catalog_path.read_text(encoding="utf-8"))["items"][0]
        self.assertEqual(rows[0].cost, first_catalog_item["internal_cost"])
        self.assertEqual(rows[0].gst_multiplier, 1.0)
        self.assertEqual(rows[0].markup, 1.2)
        self.assertIn("synthetic carpet", rows[0].aliases)

        wall_row = next(row for row in rows if row.pricing_id == "synthetic-structures-synthetic-wall-rail")
        self.assertEqual(wall_row.description, "m length synthetic wall rail")
        self.assertEqual(wall_row.remark, "synthetic wall rail")

        graphics_row = next(row for row in rows if row.pricing_id == "synthetic-graphics-synthetic-printed-wall-graphic")
        self.assertEqual(graphics_row.description, "sqm synthetic printed wall graphic")
        self.assertIn("synthetic print", graphics_row.remark.lower())

        self.assertFalse([row.pricing_id for row in rows if not row.unit_hint])
        truss_row = next(row for row in rows if row.pricing_id == "synthetic-structures-m-synthetic-box-truss")
        self.assertEqual(truss_row.unit_hint, "m")

    def test_catalog_id_pricing_keyword_matches_exact_catalog_item(self):
        rows = quote.extract_price_rows(KONCEPT_CATALOG)

        status, match, _ = quote.find_price_match("synthetic-graphics-synthetic-printed-wall-graphic", rows)

        self.assertEqual(status, "matched")
        self.assertIsNotNone(match)
        self.assertEqual(match.pricing_id, "synthetic-graphics-synthetic-printed-wall-graphic")

    def test_catalog_matching_uses_numeric_size_and_explicit_unit_context(self):
        rows = quote.extract_price_rows(KONCEPT_CATALOG)

        status, match, _ = quote.find_price_match(
            "synthetic spotlight 6 inch",
            rows,
            section="Synthetic Lighting And AV",
            unit="nos",
        )

        self.assertEqual(status, "matched")
        self.assertIsNotNone(match)
        self.assertEqual(
            match.pricing_id,
            "synthetic-lighting-and-av-synthetic-spotlight-6-inch",
        )

        sqm_status, sqm_match, _ = quote.find_price_match(
            "synthetic printed graphic panels",
            rows,
            section="Synthetic Graphics",
            unit="sqm",
        )
        nos_status, nos_match, _ = quote.find_price_match(
            "synthetic printed graphic panels",
            rows,
            section="Synthetic Graphics",
            unit="nos",
        )

        self.assertEqual(sqm_status, "matched")
        self.assertEqual(sqm_match.pricing_id, "synthetic-graphics-synthetic-printed-wall-graphic")
        self.assertEqual(nos_status, "matched")
        self.assertEqual(
            nos_match.pricing_id,
            "synthetic-graphics-synthetic-printed-system-panel",
        )

    def test_generated_styles_declares_ignorable_prefixes_without_excel_repair(self):
        tmp, path = generate_layout_workbook()
        self.addCleanup(tmp.cleanup)

        with zipfile.ZipFile(path) as zf:
            styles_xml = zf.read("xl/styles.xml").decode("utf-8")
            styles = ET.fromstring(styles_xml)

        declared = declared_xml_prefixes(styles_xml, "styleSheet")
        ignorable = styles.attrib.get(NS_MC_IGNORABLE, "").split()

        self.assertTrue(ignorable)
        self.assertEqual([prefix for prefix in ignorable if prefix not in declared], [])

    def test_generated_worksheet_parts_are_schema_ordered_for_excel(self):
        tmp, path = generate_layout_workbook()
        self.addCleanup(tmp.cleanup)

        with zipfile.ZipFile(path) as zf:
            sheet = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))

        order = {name: index for index, name in enumerate(quote.WORKSHEET_CHILD_ORDER)}
        child_names = [xml_local_name(child) for child in list(sheet)]
        child_order = [order[name] for name in child_names if name in order]

        self.assertEqual(child_order, sorted(child_order))
        self.assertLess(child_names.index("dimension"), child_names.index("cols"))
        self.assertLess(child_names.index("cols"), child_names.index("sheetData"))
        if "rowBreaks" in child_names and "drawing" in child_names:
            self.assertLess(child_names.index("rowBreaks"), child_names.index("drawing"))

    def test_test_only_layout_template_keeps_quote_formatting_shell(self):
        with zipfile.ZipFile(KONCEPT_LAYOUT) as zf:
            sheet = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
            styles = ET.fromstring(zf.read("xl/styles.xml"))
            names = set(zf.namelist())

        widths = column_widths(sheet)
        rows = sheet.findall(f"{NS_MAIN}sheetData/{NS_MAIN}row")
        counts = style_counts(styles)

        self.assertGreaterEqual(len(rows), 100)
        self.assertEqual(
            sum(1 for row in rows if row.attrib.get("customHeight") == "1"),
            99,
        )
        self.assertEqual(sum(len(row.findall(f"{NS_MAIN}c")) for row in rows), 0)
        self.assertEqual(widths[1], "6.125")
        self.assertEqual(widths[2], "10.5")
        self.assertEqual(widths[3], "49.375")
        self.assertEqual(widths[4], "14")
        self.assertEqual(widths[5], "15.5")
        self.assertIn("A16:C16", merge_refs(sheet))
        self.assertIsNotNone(sheet.find(f"{NS_MAIN}pageMargins"))
        self.assertIsNotNone(sheet.find(f"{NS_MAIN}pageSetup"))
        self.assertIsNone(sheet.find(f"{NS_MAIN}headerFooter"))
        self.assertEqual(counts["cellXfs"], 99)
        self.assertEqual(counts["fonts"], 22)
        self.assertEqual(counts["numFmts"], 8)
        self.assertFalse(any(name.startswith("docProps/") for name in names))
        self.assertNotIn("xl/sharedStrings.xml", names)
        self.assertNotIn("xl/calcChain.xml", names)

    def test_generated_layout_preserves_template_presentation_formatting(self):
        tmp, path = generate_layout_workbook()
        self.addCleanup(tmp.cleanup)

        with zipfile.ZipFile(path) as zf:
            sheet = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
            styles = ET.fromstring(zf.read("xl/styles.xml"))

        widths = column_widths(sheet)
        rows_by_number = {
            int(row.attrib["r"]): row
            for row in sheet.findall(f"{NS_MAIN}sheetData/{NS_MAIN}row")
        }
        last_row = dimension_last_row(sheet)
        page_setup = sheet.find(f"{NS_MAIN}pageSetup")
        page_margins = sheet.find(f"{NS_MAIN}pageMargins")
        header_footer = sheet.find(f"{NS_MAIN}headerFooter")
        counts = style_counts(styles)

        self.assertIsNotNone(sheet.find(f"{NS_MAIN}sheetPr"))
        self.assertEqual(sheet.find(f"{NS_MAIN}sheetFormatPr").attrib.get("defaultRowHeight"), "17")
        self.assertEqual(widths[1], "6.125")
        self.assertEqual(widths[2], "10.5")
        self.assertEqual(widths[3], "49.375")
        self.assertEqual(widths[4], "14")
        self.assertEqual(widths[5], "15.5")
        self.assertEqual(widths[6], "7.625")
        self.assertEqual(widths[7], "15")
        self.assertEqual(widths[8], "16.375")
        self.assertEqual(widths[9], "26.875")
        self.assertIn("A16:C16", merge_refs(sheet))
        self.assertEqual(page_setup.attrib.get("scale"), "70")
        self.assertEqual(page_setup.attrib.get("orientation"), "portrait")
        self.assertEqual(page_margins.attrib.get("top"), "0.74803149606299213")
        self.assertEqual(header_footer.attrib.get("alignWithMargins"), "0")
        # Two red cell styles and fonts for the exclusions block.
        self.assertEqual(counts["cellXfs"], 125)
        self.assertEqual(counts["fonts"], 39)
        self.assertEqual(counts["numFmts"], 8)
        self.assertGreaterEqual(last_row, 40)
        self.assertEqual(
            [
                row_number
                for row_number in range(1, last_row + 1)
                if rows_by_number.get(row_number) is None
                or rows_by_number[row_number].attrib.get("ht") != quote.QUOTE_LAYOUT_DEFAULT_ROW_HEIGHT
                or rows_by_number[row_number].attrib.get("customHeight") != "1"
            ],
            [],
        )

    def test_existing_inherited_row_height_is_preserved_and_new_rows_use_layout_height(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            inherited_template = root / "inherited-layout.xlsx"
            with zipfile.ZipFile(KONCEPT_LAYOUT) as source_zip:
                parts = {name: source_zip.read(name) for name in source_zip.namelist()}
            source_sheet = ET.fromstring(parts["xl/worksheets/sheet1.xml"])
            source_rows = source_sheet.findall(f"{NS_MAIN}sheetData/{NS_MAIN}row")
            source_row_numbers = {int(row.attrib["r"]) for row in source_rows}
            inherited_row = next(row for row in source_rows if row.attrib.get("r") == "24")
            inherited_row.attrib.pop("ht", None)
            inherited_row.attrib.pop("customHeight", None)
            parts["xl/worksheets/sheet1.xml"] = ET.tostring(source_sheet, encoding="utf-8", xml_declaration=True)
            with zipfile.ZipFile(inherited_template, "w", zipfile.ZIP_DEFLATED) as target_zip:
                for name, content in parts.items():
                    target_zip.writestr(name, content)

            price = quote.PriceRow(1, "Synthetic", "synthetic component", "lot", 100, 1, 1, "")
            lines = [
                quote.QuoteLine(
                    section=f"Synthetic Section {index}",
                    quantity=1,
                    unit="lot",
                    description=f"Synthetic component {index}",
                    pricing_keyword="synthetic component",
                    display_price="",
                    matched_price=price,
                    amount=100,
                    match_status="matched",
                    match_candidates=[],
                )
                for index in range(1, 46)
            ]
            output = root / "quotation.xlsx"
            quote.write_quote_layout_xlsx(inherited_template, output, commercial_test_brief(), lines)

            with zipfile.ZipFile(output) as output_zip:
                output_sheet = ET.fromstring(output_zip.read("xl/worksheets/sheet1.xml"))

        output_rows = {
            int(row.attrib["r"]): row
            for row in output_sheet.findall(f"{NS_MAIN}sheetData/{NS_MAIN}row")
        }
        self.assertNotIn("ht", output_rows[24].attrib)
        self.assertNotIn("customHeight", output_rows[24].attrib)
        dynamic_rows = [
            row
            for row_number, row in output_rows.items()
            if row_number not in source_row_numbers and row.findall(f"{NS_MAIN}c")
        ]
        self.assertTrue(dynamic_rows)
        self.assertTrue(
            all(
                row.attrib.get("ht") == quote.QUOTE_LAYOUT_DEFAULT_ROW_HEIGHT
                and row.attrib.get("customHeight") == "1"
                for row in dynamic_rows
            )
        )

    def test_repo_default_layout_template_generates_complete_quote_workbook(self):
        tmp, path = generate_layout_workbook(layout_template=REPO_DEFAULT_LAYOUT)
        self.addCleanup(tmp.cleanup)

        with zipfile.ZipFile(path) as zf:
            sheet = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))

        self.assertEqual(cell_value(sheet, "A6"), "Sample Client")
        self.assertEqual(cell_value(sheet, "B12"), "Alex Tan")
        self.assertEqual(cell_value(sheet, "A18"), "Sample Project")
        self.assertEqual(cell_value(sheet, "A20"), "Pos.")
        self.assertEqual(cell_value(sheet, "B20"), "Quantity")
        self.assertEqual(cell_value(sheet, "C20"), "Service")
        self.assertEqual(cell_value(sheet, "E20"), "Estimate")
        self.assertEqual(cell_value(sheet, "E21"), "SGD")
        self.assertEqual(cell_value(sheet, "D27"), "Total")
        self.assertEqual(cell_value(sheet, "D28"), "GST 9%")
        self.assertEqual(cell_value(sheet, "D29"), "Total including GST")
        self.assertEqual(cell_value(sheet, "A32"), quote.QUOTE_EXCLUSIONS_HEADING)
        self.assertEqual([cell_value(sheet, f"B{row}") for row in (33, 34, 35)], list(quote.QUOTE_EXCLUSIONS))
        self.assertEqual(cell_value(sheet, "B38"), "Koncept Image Pte Ltd")
        self.assertEqual(cell_value(sheet, "B45"), "Director")

    def test_generated_workbook_preserves_template_style_fonts(self):
        tmp, path = generate_layout_workbook()
        self.addCleanup(tmp.cleanup)

        with zipfile.ZipFile(KONCEPT_LAYOUT) as template_zf, zipfile.ZipFile(path) as output_zf:
            template_styles = ET.fromstring(template_zf.read("xl/styles.xml"))
            output_styles = ET.fromstring(output_zf.read("xl/styles.xml"))

        template_fonts = template_styles.find(f"{NS_MAIN}fonts")
        output_fonts = output_styles.find(f"{NS_MAIN}fonts")
        self.assertIsNotNone(template_fonts)
        self.assertIsNotNone(output_fonts)
        self.assertEqual(
            [ET.tostring(font, encoding="unicode") for font in output_fonts[:len(template_fonts)]],
            [ET.tostring(font, encoding="unicode") for font in template_fonts],
        )
        self.assertTrue(any(font_name(font) == "Arial" for font in output_fonts))

    def test_layout_workbook_scrubs_customer_visible_template_metadata(self):
        tmp, path = generate_layout_workbook(layout_template=REPO_DEFAULT_LAYOUT)
        self.addCleanup(tmp.cleanup)

        with zipfile.ZipFile(path) as zf:
            package_names = set(zf.namelist())
            core_xml = zf.read("docProps/core.xml").decode("utf-8")
            core = ET.fromstring(core_xml)
            root_rels = ET.fromstring(zf.read("_rels/.rels"))
            content_types = ET.fromstring(zf.read("[Content_Types].xml"))
            workbook_xml = zf.read("xl/workbook.xml").decode("utf-8")

        creator = core.find(f"{NS_DC}creator")
        last_modified_by = core.find(f"{NS_CP}lastModifiedBy")
        root_relationships = [
            (rel.attrib.get("Type"), rel.attrib.get("Target"))
            for rel in root_rels.findall(f"{NS_PACKAGE_REL}Relationship")
        ]
        workbook = ET.fromstring(workbook_xml)
        declared = declared_xml_prefixes(workbook_xml, "workbook")
        ignorable = workbook.attrib.get(NS_MC_IGNORABLE, "").split()

        self.assertEqual(creator.text, "Swooshz Quote Generator")
        self.assertEqual(last_modified_by.text, "Swooshz Quote Generator")
        self.assertIn(
            (
                "http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties",
                "docProps/core.xml",
            ),
            root_relationships,
        )
        self.assertEqual(
            content_type_overrides(content_types).get("/docProps/core.xml"),
            "application/vnd.openxmlformats-package.core-properties+xml",
        )
        self.assertNotIn("absPath", workbook_xml)
        self.assertNotIn("/Users/", workbook_xml)
        self.assertNotIn("Dropbox", workbook_xml)
        self.assertEqual([prefix for prefix in ignorable if prefix not in declared], [])
        self.assertNotIn("<mc:Choice Requires=\"x15\" />", workbook_xml)
        self.assertNotIn("customXml/sqag-layout-rules.xml", package_names)
        self.assertEqual(
            [
                rel
                for rel in root_relationships
                if (rel[0] or "").rstrip("/").endswith("/customXml")
            ],
            [],
        )

    def test_default_generation_removes_stale_pdf_output(self):
        brief = {
            "company_identity": "Koncept Image",
            "quote_date": "2026-06-04",
            "client": {
                "name": "Sample Client",
                "attention": "Alex Tan",
            },
            "project": {
                "title": "Sample Project",
            },
            "line_items": [
                {
                    "section": "Furniture",
                    "quantity": 1,
                    "unit": "lot",
                    "description": "Furniture package",
                    "display_price": "Included",
                }
            ],
        }
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            brief_path = tmp_path / "brief.json"
            out_dir = tmp_path / "out"
            out_dir.mkdir()
            stale_pdf = out_dir / "quotation.pdf"
            stale_pdf.write_bytes(b"old pdf")
            brief_path.write_text(json.dumps(brief), encoding="utf-8")

            with mock.patch.object(sys, "argv", [
                "generate_quote.py",
                "--brief",
                str(brief_path),
                "--out",
                str(out_dir),
                "--template",
                str(KONCEPT_CATALOG),
                "--layout-template",
                str(KONCEPT_LAYOUT),
            ]):
                self.assertEqual(quote.main(), 0)

            self.assertTrue((out_dir / "quotation.xlsx").exists())
            self.assertFalse(stale_pdf.exists())

    def test_workbook_pdf_mode_exports_generated_xlsx_without_fallback(self):
        brief = {
            "company_identity": "Koncept Image",
            "quote_date": "2026-06-04",
            "client": {
                "name": "Sample Client",
                "attention": "Alex Tan",
            },
            "project": {
                "title": "Sample Project",
            },
            "line_items": [
                {
                    "section": "Furniture",
                    "quantity": 1,
                    "unit": "lot",
                    "description": "Furniture package",
                    "display_price": "Included",
                }
            ],
        }
        exported_paths = []
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            brief_path = tmp_path / "brief.json"
            out_dir = tmp_path / "out"
            brief_path.write_text(json.dumps(brief), encoding="utf-8")

            def fake_export(xlsx_path, pdf_path):
                self.assertTrue(xlsx_path.exists())
                self.assertEqual(xlsx_path.name, "quotation.xlsx")
                pdf_path.write_bytes(b"%PDF-1.4\n%%EOF\n")
                exported_paths.append((xlsx_path, pdf_path))
                return "excel_exported"

            with mock.patch.object(sys, "argv", [
                "generate_quote.py",
                "--brief",
                str(brief_path),
                "--out",
                str(out_dir),
                "--template",
                str(KONCEPT_CATALOG),
                "--layout-template",
                str(KONCEPT_LAYOUT),
                "--pdf-mode",
                "workbook",
            ]), mock.patch.object(quote, "export_layout_pdf", side_effect=fake_export), mock.patch.object(
                quote, "write_styled_pdf_fallback", side_effect=AssertionError("fallback PDF renderer should not run")
            ), mock.patch.object(quote, "write_text_pdf", side_effect=AssertionError("text PDF fallback should not run")):
                self.assertEqual(quote.main(), 0)

            self.assertEqual(len(exported_paths), 1)
            self.assertTrue((out_dir / "quotation.xlsx").exists())
            self.assertTrue((out_dir / "quotation.pdf").exists())
            self.assertIn("pdf_mode=workbook", (out_dir / "export_status.txt").read_text(encoding="utf-8"))
            self.assertIn("pdf_status=excel_exported", (out_dir / "export_status.txt").read_text(encoding="utf-8"))

    def test_pdf_overflow_requires_the_owned_first_page_break(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "quotation.xlsx"
            owned = '<brk id="55" max="16383" man="1"/>'
            for name, breaks, continuation, columns, sheet_name, reference, expected in (
                ("owned boundary", owned, 61, "", "Quotation", "Quotation", True),
                ("case-equivalent print area", owned, 61, "", "QUOTATION", "'quotation'", True),
                ("different worksheet", owned, 61, "", "Example", "Quotation", False),
                ("automatic only", owned.replace('man="1"', 'man="0"'), 61, "", "Quotation", "Quotation", False),
                ("different boundary", owned.replace('id="55"', 'id="54"'), 61, "", "Quotation", "Quotation", False),
                ("more breaks", owned + '<brk id="116" max="16383" man="1"/>', 125, "", "Quotation", "Quotation", False),
                ("no first-page padding", owned, 61, "", "Quotation", "Quotation", False),
                ("no printable continuation", owned, 80, "", "Quotation", "Quotation", False),
                ("empty column breaks", owned, 61, '<colBreaks count="0"/>', "Quotation", "Quotation", True),
                ("padded zero counts", owned, 61, '<colBreaks count="00" manualBreakCount="000"/>', "Quotation", "Quotation", True),
                ("signed zeros with XML space", owned, 61, '<colBreaks count=" +00 " manualBreakCount="&#x9;-0&#xA;"/>', "Quotation", "Quotation", True),
                ("missing break record", owned, 61, '<colBreaks count="1"/>', "Quotation", "Quotation", False),
                ("nonzero manual break count", owned, 61, '<colBreaks count="00" manualBreakCount="01"/>', "Quotation", "Quotation", False),
                ("negative break count", owned, 61, '<colBreaks count="-01"/>', "Quotation", "Quotation", False),
                ("invalid break count", owned, 61, '<colBreaks manualBreakCount="invalid"/>', "Quotation", "Quotation", False),
                ("empty break count", owned, 61, '<colBreaks count=""/>', "Quotation", "Quotation", False),
                ("underscore in break count", owned, 61, '<colBreaks count="0_0"/>', "Quotation", "Quotation", False),
                ("space within break count", owned, 61, '<colBreaks count="0 0"/>', "Quotation", "Quotation", False),
                ("non-ASCII break count", owned, 61, '<colBreaks count="&#x0660;"/>', "Quotation", "Quotation", False),
                ("foreign break attribute", owned, 61, '<colBreaks count="00" other="0"/>', "Quotation", "Quotation", False),
                ("unexpected break text", owned, 61, '<colBreaks count="00">0</colBreaks>', "Quotation", "Quotation", False),
                ("hidden break record", owned, 61, '<colBreaks count="0"><brk id="4"/></colBreaks>', "Quotation", "Quotation", False),
                ("duplicated break element", owned, 61, '<colBreaks/><colBreaks/>', "Quotation", "Quotation", False),
            ):
                with self.subTest(name=name):
                    first = 55 if name == "no first-page padding" else 46
                    sheet = (
                        f'<worksheet xmlns="{NS_MAIN[1:-1]}"><sheetData>'
                        f'<row r="{first}"><c r="A{first}" t="inlineStr"><is><t>Quotation body</t></is></c></row>'
                        f'<row r="{continuation}"><c r="A{continuation}" t="inlineStr"><is><t>Continuation body</t></is></c></row>'
                        f'</sheetData><rowBreaks>{breaks}</rowBreaks>{columns}</worksheet>'
                    )
                    workbook = (
                        f'<workbook xmlns="{NS_MAIN[1:-1]}" xmlns:r="{NS_REL[1:-1]}">'
                        f'<sheets><sheet name="{sheet_name}" r:id="rId1"/></sheets>'
                        '<definedNames><definedName name="_xlnm.Print_Area" localSheetId="0">'
                        f'{reference}!$A$1:$I$70</definedName></definedNames></workbook>'
                    )
                    target = "worksheets/sheet1.xml"
                    rels = (
                        f'<Relationships xmlns="{NS_PACKAGE_REL[1:-1]}"><Relationship '
                        f'Id="rId1" Type="{NS_REL[1:-1]}/worksheet" Target="{target}"/></Relationships>'
                    )
                    with zipfile.ZipFile(path, "w") as archive:
                        archive.writestr("xl/worksheets/sheet1.xml", sheet)
                        archive.writestr("xl/workbook.xml", workbook)
                        archive.writestr("xl/_rels/workbook.xml.rels", rels)
                    self.assertEqual(bool(quote.pdf_overflow_boundary(path)), expected)

    def test_pdf_overflow_holds_uncertain_or_nonblank_pages_byte_for_byte(self):
        def synthetic_pdf(objects):
            result = bytearray(b"%PDF-1.4\n")
            offsets = [0]
            for number, obj in enumerate(objects, 1):
                offsets.append(len(result))
                result.extend(f"{number} 0 obj\n{obj}\nendobj\n".encode("ascii"))
            xref = len(result)
            result.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode("ascii"))
            for offset in offsets[1:]:
                result.extend(f"{offset:010d} 00000 n \n".encode("ascii"))
            result.extend(f"trailer\n<</Size {len(offsets)}/Root 1 0 R>>\nstartxref\n{xref}\n%%EOF\n".encode("ascii"))
            return bytes(result)

        def stream(content):
            return f"<</Length {len(content)}>>\nstream\n{content}\nendstream"

        with tempfile.TemporaryDirectory() as temporary:
            pdf = Path(temporary) / "quotation.pdf"
            workbook = pdf.with_suffix(".xlsx")
            area = "Quotation!$A$1:$I$70"
            with zipfile.ZipFile(workbook, "w") as archive:
                archive.writestr("xl/workbook.xml", f"<definedName>{area}</definedName>")
            master = workbook.read_bytes()
            boundary = quote.PdfOverflowBoundary(area, {"quotation body"}, {"continuation body"})
            for case, blank, extra, action, remove in (
                ("blank", "", "", "", True),
                ("dark mark", "0 g 4 4 2 2 re f", "", "", False),
                ("colour mark", "1 .99 1 rg 4 4 .2 .2 re f", "", "", False),
                ("annotation on blank page", "", "/Annots[10 0 R]", "", False),
                ("link on retained page", "", "", "/Annots[10 0 R]", False),
                ("destination to blank page", "", "", "/OpenAction[4 0 R/Fit]", False),
                ("wrong continuation", "", "", "", False),
                ("later unrelated blank", "", "", "", False),
                ("blank belongs to continuation", "", "", "", False),
                ("first page proof changed", "", "", "", False),
                ("proof timed out", "", "", "", False),
            ):
                with self.subTest(case=case):
                    page = "<</Type/Page/Parent 2 0 R/Contents {} 0 R{}>>"
                    page_action = action if action.startswith("/Annots") else ""
                    catalog_action = action if action.startswith("/OpenAction") else ""
                    heading = "Other text" if case == "wrong continuation" else "Continuation body"
                    first_text = "BT /F1 12 Tf 25 100 Td (Quotation body) Tj ET"
                    final_text = f"BT /F1 12 Tf 25 100 Td ({heading}) Tj ET"
                    if case == "later unrelated blank":
                        blank, final_text = final_text, ""
                    objects = [
                        f"<</Type/Catalog/Pages 2 0 R{catalog_action}>>",
                        "<</Type/Pages/Count 3/Kids[3 0 R 4 0 R 5 0 R]/MediaBox[0 0 200 200]"
                        "/Resources<</Font<</F1 9 0 R>>>>>>",
                        page.format(6, page_action), page.format(7, extra), page.format(8, ""),
                        stream(first_text), stream(blank), stream(final_text),
                        "<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>",
                        "<</Type/Annot/Subtype/Link/Rect[0 0 12 12]/Dest[4 0 R/Fit]>>",
                    ]
                    original = synthetic_pdf(objects)
                    pdf.write_bytes(original)

                    def export_first_section(source, output):
                        with zipfile.ZipFile(source) as archive:
                            limited = archive.read("xl/workbook.xml")
                            self.assertEqual(limited, b"<definedName>Quotation!$A$1:$I$55</definedName>")
                        if case == "proof timed out":
                            raise subprocess.TimeoutExpired("native-export", 120)
                        page_tree = "Count 1/Kids[3 0 R]" if case == "blank belongs to continuation" else "Count 2/Kids[3 0 R 4 0 R]"
                        objects[1] = objects[1].replace("Count 3/Kids[3 0 R 4 0 R 5 0 R]", page_tree)
                        if case == "first page proof changed":
                            objects[5] = stream(first_text.replace("25 100", "28 100"))
                        output.write_bytes(synthetic_pdf(objects))
                        return "excel_exported"

                    quote.remove_blank_pdf_overflow(workbook, pdf, boundary, export_first_section)
                    self.assertEqual(workbook.read_bytes(), master)
                    if not remove:
                        self.assertEqual(pdf.read_bytes(), original)
                    else:
                        import pypdfium2 as pdfium

                        with pdfium.PdfDocument(pdf) as document:
                            self.assertEqual(len(document), 2)

    def test_native_pdf_keeps_quotation_and_signature_without_blank_padding_page(self):
        renderer = "libreoffice_exported" if quote.libreoffice_candidates() else "excel_exported"
        if renderer == "excel_exported" and os.environ.get("CI", "").lower() in {"1", "true", "yes"}:
            self.fail("LibreOffice is required for the native PDF pagination regression in CI.")
        if renderer == "excel_exported" and not (
            os.name == "nt" and shutil.which("powershell")
            and any((Path(os.environ.get(root, "")) / "Microsoft Office/root/Office16/EXCEL.EXE").is_file()
                    for root in ("ProgramFiles", "ProgramFiles(x86)"))
        ):
            self.skipTest("A native workbook PDF renderer is required.")

        import pypdfium2 as pdfium

        brief = commercial_test_brief({
            "payment_terms": ["Example deposit is due upon acceptance.", "Balance is due after the exhibition."],
            "standard_notes": [
                "Example venue access is subject to the approved event schedule.",
                "The quotation covers only the work listed in the document above.",
            ],
        })
        lines = [
            quote.QuoteLine(section, qty, unit, label, "", display, None, amount, "manual", [])
            for section, qty, unit, label, display, amount in (
                ("Flooring", 24, "sqm", "Example floor covering", "", 346.80),
                ("Lighting", 4, "nos", "Example spotlight", "", 57.20),
                ("Lighting", 1, "nos", "Example water feature", "Price to be discussed", None),
                ("Lighting", 1, "nos", "Example marshal service", "Included", 0),
            )
        ]
        break_counts = {
            "empty column breaks": ("0", "0"),
            "padded zero column breaks": ("00", "00"),
            "signed zero column breaks": (" +00 ", "-000"),
            "column break": ("1", "1"),
        }

        def with_print_style(template, variant):
            if variant not in {"centred", "gridlines", "row fill", "case-equivalent sheet"} and variant not in break_counts:
                return KONCEPT_LAYOUT
            with zipfile.ZipFile(KONCEPT_LAYOUT) as source:
                parts = {name: source.read(name) for name in source.namelist()}
            sheet_name = "xl/worksheets/sheet1.xml"
            sheet = ET.fromstring(parts[sheet_name])
            if variant == "row fill":
                styles = ET.fromstring(parts["xl/styles.xml"])
                fills = styles.find(f"{NS_MAIN}fills")
                fill_id = str(len(fills))
                fill = ET.SubElement(fills, f"{NS_MAIN}fill")
                pattern = ET.SubElement(fill, f"{NS_MAIN}patternFill", patternType="solid")
                ET.SubElement(pattern, f"{NS_MAIN}fgColor", rgb="FFFF00FF")
                ET.SubElement(pattern, f"{NS_MAIN}bgColor", indexed="64")
                fills.set("count", str(len(fills)))
                xfs = styles.find(f"{NS_MAIN}cellXfs")
                row = sheet.find(f'{NS_MAIN}sheetData/{NS_MAIN}row[@r="50"]')
                row.attrib.update(s=str(len(xfs)), customFormat="1")
                ET.SubElement(xfs, f"{NS_MAIN}xf", {**xfs[0].attrib, "fillId": fill_id, "applyFill": "1"})
                xfs.set("count", str(len(xfs)))
                parts["xl/styles.xml"] = quote.serialize_excel_styles(styles)
            elif variant == "case-equivalent sheet":
                parts["xl/workbook.xml"] = parts["xl/workbook.xml"].replace(b'name="Quotation"', b'name="QUOTATION"')
            elif variant in break_counts:
                count, manual_count = break_counts[variant]
                breaks = quote.ensure_worksheet_child(sheet, "colBreaks")
                breaks.attrib.update(count=count, manualBreakCount=manual_count)
                if variant == "column break":
                    ET.SubElement(breaks, f"{NS_MAIN}brk", id="4", min="0", max="1048575", man="1")
            else:
                option = "verticalCentered" if variant == "centred" else "gridLines"
                quote.ensure_worksheet_child(sheet, "printOptions").set(option, "1")
            parts[sheet_name] = quote.serialize_excel_worksheet(sheet)
            with zipfile.ZipFile(template, "w", zipfile.ZIP_DEFLATED) as dest:
                for name, data in parts.items():
                    dest.writestr(name, data)
            return template

        def render(data):
            signatures = []
            with pdfium.PdfDocument(data) as document:
                for page in document:
                    try:
                        text = page.get_textpage()
                        bitmap = page.render(scale=1.25, force_bitmap_format=pdfium.raw.FPDFBitmap_BGRA)
                        try:
                            pixels = bytes(bitmap.buffer)
                            signatures.append((
                                text.get_text_range(), page.get_size(), page.get_bbox(),
                                hashlib.sha256(pixels).digest(), pixels.count(255) != len(pixels),
                            ))
                        finally:
                            bitmap.close()
                            text.close()
                    finally:
                        page.close()
            return signatures

        native_name = "libreoffice_pdf_export" if renderer == "libreoffice_exported" else "powershell_pdf_export"
        native_export = getattr(quote, native_name)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            corrected = (
                "baseline", "row fill", "centred", "empty column breaks", "padded zero column breaks",
                "signed zero column breaks", "case-equivalent sheet", "repeated text",
            )
            for variant in (*corrected, "column break", "gridlines", "long static", "single page"):
                with self.subTest(variant=variant):
                    work = root / variant
                    work.mkdir()
                    workbook = work / "quotation.xlsx"
                    pdf = workbook.with_suffix(".pdf")
                    template = with_print_style(work / "layout.xlsx", variant)
                    selected_brief, selected_lines = brief, lines
                    if variant == "repeated text":
                        selected_brief = commercial_test_brief({
                            "payment_terms": ["_____________________________", "_____________________________________"],
                            "standard_notes": brief["standard_notes"],
                            "terms_heading": "Date:",
                            "company": {"name": "Saved Client", "header_lines": ["Saved Client", "1 Saved Road"], "logo_data_url": logo_data_url()},
                            "acceptance": {
                                "company_name": "Saved Client", "text": "Example spotlight",
                                "person_label": "Saved Client", "stamp_label": "Example marshal service", "date_label": "Date:",
                            },
                            "signature": {"company_signatory": "Saved Contact", "company_title": "Director", "company_date_label": "Date:"},
                        })
                    elif variant == "long static":
                        selected_lines = [
                            quote.QuoteLine("Flooring", 1, "nos", f"Review item {index:03d} leaf", "", "", None, 27.35, "manual", [])
                            for index in range(1, 91)
                        ]
                    elif variant == "single page":
                        template = REPO_DEFAULT_LAYOUT
                        selected_brief = commercial_test_brief({"payment_terms": [], "standard_notes": []})
                        selected_lines = lines[:1]
                    quote.write_quote_layout_xlsx(template, workbook, selected_brief, selected_lines)
                    master = workbook.read_bytes()
                    if variant in break_counts:
                        with zipfile.ZipFile(workbook) as archive:
                            sheet = ET.fromstring(archive.read("xl/worksheets/sheet1.xml"))
                        breaks = sheet.find(f"{NS_MAIN}colBreaks")
                        self.assertEqual((breaks.get("count"), breaks.get("manualBreakCount")), break_counts[variant])
                    rendered = []

                    def capture(source, output, **kwargs):
                        status = native_export(source, output, **kwargs)
                        if status and output == pdf:
                            rendered.append(output.read_bytes())
                        return status

                    with mock.patch.object(quote, native_name, side_effect=capture):
                        self.assertEqual(quote.export_layout_pdf(workbook, pdf), renderer)

                    self.assertEqual(workbook.read_bytes(), master)
                    self.assertEqual(len(rendered), 1)
                    native = render(rendered[0])
                    exported = render(pdf.read_bytes())
                    if variant in corrected:
                        self.assertEqual(len(exported), 2)
                        if renderer == "excel_exported":
                            self.assertEqual(len(native), 3)
                        if len(native) == 3:
                            self.assertFalse(native[1][0] or native[1][4])
                            self.assertEqual(exported, [native[0], native[2]])
                        else:
                            self.assertEqual(pdf.read_bytes(), rendered[0])
                        self.assertIn("Example floor covering", exported[0][0])
                        if variant == "repeated text":
                            self.assertIn("Example spotlight", exported[0][0])
                            self.assertIn("Example spotlight", exported[1][0])
                            self.assertIn("Example marshal service", exported[0][0])
                            self.assertIn("Example marshal service", exported[1][0])
                        else:
                            self.assertIn("Saved Signatory", exported[1][0])
                    else:
                        self.assertEqual(pdf.read_bytes(), rendered[0])
                        if variant == "gridlines" and renderer == "excel_exported":
                            self.assertEqual(len(exported), 3)
                            self.assertTrue(exported[1][4])
                        elif variant == "column break" and renderer == "excel_exported":
                            self.assertGreater(len(exported), 2)
                        elif variant == "long static":
                            full_text = "\n".join(page[0] for page in exported)
                            for index in range(1, 91):
                                self.assertEqual(full_text.count(f"Review item {index:03d} leaf"), 1)
                            self.assertEqual(full_text.count("Saved Signatory"), 1)
                        elif variant == "single page":
                            self.assertEqual(len(exported), 1)

    def test_pdf_conversion_resolves_drawing_theme_fonts_without_changing_master(self):
        drawing = (
            f'<xdr:wsDr xmlns:xdr="{NS_DRAWING[1:-1]}" xmlns:a="{NS_A[1:-1]}" '
            f'xmlns:mc="{quote.XMLNS_MC}" xmlns:a14="urn:example:drawing-extension" mc:Ignorable="a14">'
            '<mc:AlternateContent><mc:Choice Requires="a14">'
            '<!-- Preserve drawing metadata -->'
            '<a:r xmlns:a14="urn:example:nested-extension" mc:ProcessContent="a14:item">'
            '<a:rPr sz="900" b="1"><a:latin typeface="+mn-lt"/></a:rPr>'
            '<a:t><![CDATA[Example company]]></a:t></a:r>'
            '<a:r><a:rPr sz="1100"><a:latin typeface="+mj-lt"/></a:rPr>'
            '<a:t>Example heading</a:t></a:r>'
            '<a:r><a:rPr><a:latin typeface="Explicit Sans"/></a:rPr>'
            '<a:t>Explicit font</a:t></a:r>'
            '</mc:Choice><mc:Fallback/></mc:AlternateContent></xdr:wsDr>'
        ).encode()
        theme = (
            f'<a:theme xmlns:a="{NS_A[1:-1]}"><a:themeElements><a:fontScheme name="Example">'
            '<a:majorFont><a:latin typeface="Example Heading"/></a:majorFont>'
            '<a:minorFont><a:latin typeface="Example Body"/></a:minorFont>'
            '</a:fontScheme></a:themeElements></a:theme>'
        ).encode()
        relationships = (
            f'<Relationships xmlns="{NS_PACKAGE_REL[1:-1]}">'
            f'<Relationship Id="rTheme" Type="{NS_REL[1:-1]}/theme" Target="theme/custom.xml"/>'
            '</Relationships>'
        ).encode()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            master = root / "quotation.xlsx"
            destination = root / "export.pdf"
            with zipfile.ZipFile(master, "w") as archive:
                archive.writestr("xl/_rels/workbook.xml.rels", relationships)
                archive.writestr("xl/theme/custom.xml", theme)
                archive.writestr("xl/drawings/drawing1.xml", drawing)
                archive.writestr("xl/worksheets/sheet1.xml", b"<sheet/>")
            before = master.read_bytes()
            conversion_inputs = []

            def convert(argv, **kwargs):
                conversion_input = Path(argv[-1])
                conversion_inputs.append(conversion_input)
                self.assertNotEqual(conversion_input, master)
                with zipfile.ZipFile(conversion_input) as archive:
                    converted_xml = archive.read("xl/drawings/drawing1.xml")
                    converted_drawing = ET.fromstring(converted_xml)
                    namespaces = [value for _, value in ET.iterparse(io.BytesIO(converted_xml), events=["start-ns"])]
                    self.assertIn(("a14", "urn:example:drawing-extension"), namespaces)
                    self.assertIn(("a14", "urn:example:nested-extension"), namespaces)
                    self.assertEqual(converted_drawing.attrib[f"{{{quote.XMLNS_MC}}}Ignorable"], "a14")
                    self.assertEqual(converted_drawing.find(f"{{{quote.XMLNS_MC}}}AlternateContent/{{{quote.XMLNS_MC}}}Choice").attrib["Requires"], "a14")
                    self.assertEqual(next(converted_drawing.iter(f"{NS_A}r")).attrib[f"{{{quote.XMLNS_MC}}}ProcessContent"], "a14:item")
                    self.assertIn(b"<!-- Preserve drawing metadata -->", converted_xml)
                    self.assertIn(b"<![CDATA[Example company]]>", converted_xml)
                    self.assertEqual(
                        [node.attrib["typeface"] for node in converted_drawing.iter(f"{NS_A}latin")],
                        ["Example Body", "Example Heading", "Explicit Sans"],
                    )
                    self.assertEqual(next(converted_drawing.iter(f"{NS_A}rPr")).attrib, {"sz": "900", "b": "1"})
                    self.assertEqual(archive.read("xl/worksheets/sheet1.xml"), b"<sheet/>")
                    self.assertEqual(archive.read("xl/theme/custom.xml"), theme)
                (Path(argv[argv.index("--outdir") + 1]) / "quotation.pdf").write_bytes(b"%PDF-1.4\n%%EOF\n")
                return subprocess.CompletedProcess(argv, 0, b"", b"")

            with mock.patch.object(quote, "libreoffice_candidates", return_value=["soffice"]), mock.patch.object(
                quote.subprocess, "run", side_effect=convert,
            ):
                self.assertEqual(quote.libreoffice_pdf_export(master, destination), "libreoffice_exported")
            self.assertEqual(master.read_bytes(), before)
            self.assertTrue(destination.read_bytes().startswith(b"%PDF-"))
            self.assertEqual(len(conversion_inputs), 1)
            self.assertFalse(conversion_inputs[0].exists())

    def test_pdf_conversion_copy_keeps_explicit_fonts_without_a_theme(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "source.xlsx"
            converted = Path(tmp) / "conversion.xlsx"
            parts = {
                "xl/drawings/drawing1.xml": (
                    f'<a:rPr xmlns:a="{NS_A[1:-1]}" sz="900">'
                    '<a:latin typeface="Explicit Sans"/></a:rPr>'
                ).encode(),
                "xl/worksheets/sheet1.xml": b"<sheet/>",
                "xl/sharedStrings.xml": (
                    f'<sst xmlns="{NS_MAIN[1:-1]}"><si><r><rPr>'
                    '<rFont val="Explicit Sans"/><sz val="12"/>'
                    '</rPr><t>Explicit text</t></r></si></sst>'
                ).encode(),
            }
            with zipfile.ZipFile(source, "w") as archive:
                for name, content in parts.items():
                    archive.writestr(name, content)
            quote.write_pdf_conversion_workbook(source, converted)
            with zipfile.ZipFile(converted) as archive:
                self.assertEqual({name: archive.read(name) for name in archive.namelist()}, parts)

    def test_pdf_conversion_materialises_partial_rich_text_font_defaults(self):
        for part, container in (("xl/worksheets/sheet1.xml", "is"), ("xl/sharedStrings.xml", "si")):
            with self.subTest(part=part), tempfile.TemporaryDirectory() as tmp:
                master = Path(tmp) / "master.xlsx"
                converted = Path(tmp) / "converted.xlsx"
                text = (
                    f'<root xmlns="{NS_MAIN[1:-1]}" xmlns:mc="{quote.XMLNS_MC}" '
                    'xmlns:ext="urn:example:extension" mc:Ignorable="ext">'
                    f'<{container}><r><rPr><b val="0"/></rPr><t>Partial</t></r>'
                    '<r><rPr><rFont val="Explicit Sans"/><sz val="17"/><i/></rPr><t>Explicit</t></r>'
                    f'<r><t>Inherited</t></r></{container}></root>'
                ).encode()
                styles = (
                    f'<styleSheet xmlns="{NS_MAIN[1:-1]}"><fonts count="2">'
                    '<font><sz val="10.5"/><name val="Example Default"/></font>'
                    '<font><sz val="19"/><name val="Different Cell Font"/></font>'
                    '</fonts></styleSheet>'
                ).encode()
                with zipfile.ZipFile(master, "w") as archive:
                    archive.writestr(part, text)
                    archive.writestr("xl/styles.xml", styles)
                    archive.writestr("unchanged.bin", b"unchanged")
                before = master.read_bytes()
                quote.write_pdf_conversion_workbook(master, converted)
                with zipfile.ZipFile(converted) as archive:
                    result = ET.fromstring(archive.read(part))
                    props = list(result.iter(f"{NS_MAIN}rPr"))
                    self.assertEqual(props[0].find(f"{NS_MAIN}rFont").attrib, {"val": "Example Default"})
                    self.assertEqual(props[0].find(f"{NS_MAIN}sz").attrib, {"val": "10.5"})
                    self.assertEqual(props[0].find(f"{NS_MAIN}b").attrib, {"val": "0"})
                    self.assertEqual(props[1].find(f"{NS_MAIN}rFont").attrib, {"val": "Explicit Sans"})
                    self.assertEqual(props[1].find(f"{NS_MAIN}sz").attrib, {"val": "17"})
                    self.assertEqual(len(list(result.iter(f"{NS_MAIN}rPr"))), 2)
                    self.assertIn(b'xmlns:ext="urn:example:extension"', archive.read(part))
                    self.assertEqual(archive.read("xl/styles.xml"), styles)
                    self.assertEqual(archive.read("unchanged.bin"), b"unchanged")
                self.assertEqual(master.read_bytes(), before)

    def test_pdf_conversion_resolves_rich_text_schemes_and_keeps_explicit_runs(self):
        with tempfile.TemporaryDirectory() as tmp:
            master, converted = Path(tmp) / "master.xlsx", Path(tmp) / "converted.xlsx"
            with zipfile.ZipFile(master, "w") as archive:
                archive.writestr("xl/styles.xml", f'<styleSheet xmlns="{NS_MAIN[1:-1]}"><fonts><font><name val="Default"/><sz val="9"/></font></fonts></styleSheet>')
                archive.writestr("xl/sharedStrings.xml", (
                    f'<sst xmlns="{NS_MAIN[1:-1]}"><si>'
                    '<r><rPr><scheme val="major"/></rPr><t>Heading</t></r>'
                    '<r><rPr><scheme val="minor"/></rPr><t>Body</t></r>'
                    '<r><rPr><rFont val="Explicit"/><sz val="14"/><scheme val="major"/></rPr><t>Explicit</t></r>'
                    '<r><rPr><rFont val="Explicit"/></rPr><t>Missing size</t></r>'
                    '</si></sst>'
                ))
                archive.writestr("xl/_rels/workbook.xml.rels", f'<Relationships xmlns="{NS_PACKAGE_REL[1:-1]}"><Relationship Id="theme" Type="{NS_REL[1:-1]}/theme" Target="theme/theme1.xml"/></Relationships>')
                archive.writestr("xl/theme/theme1.xml", f'<a:theme xmlns:a="{NS_A[1:-1]}"><a:themeElements><a:fontScheme name="Example"><a:majorFont><a:latin typeface="Example Heading"/></a:majorFont><a:minorFont><a:latin typeface="Example Body"/></a:minorFont></a:fontScheme></a:themeElements></a:theme>')
            quote.write_pdf_conversion_workbook(master, converted)
            with zipfile.ZipFile(converted) as archive:
                root = ET.fromstring(archive.read("xl/sharedStrings.xml"))
                props = list(root.iter(f"{NS_MAIN}rPr"))
                self.assertEqual([p.find(f"{NS_MAIN}rFont").attrib["val"] for p in props], ["Example Heading", "Example Body", "Explicit", "Explicit"])
                self.assertEqual([p.find(f"{NS_MAIN}sz").attrib["val"] for p in props], ["9", "9", "14", "9"])

    def test_pdf_conversion_refuses_unavailable_rich_text_defaults(self):
        for styles in (None, b"<styleSheet/>", (
            f'<styleSheet xmlns="{NS_MAIN[1:-1]}"><fonts>'
            '<font><name val="Example"/><sz val="NaN"/></font></fonts></styleSheet>'
        ).encode()):
            with self.subTest(styles=styles), tempfile.TemporaryDirectory() as tmp:
                master = Path(tmp) / "master.xlsx"
                converted = Path(tmp) / "converted.xlsx"
                with zipfile.ZipFile(master, "w") as archive:
                    archive.writestr("xl/sharedStrings.xml", (
                        f'<sst xmlns="{NS_MAIN[1:-1]}"><si><r><rPr><b/></rPr><t>Partial</t></r></si></sst>'
                    ))
                    if styles is not None:
                        archive.writestr("xl/styles.xml", styles)
                before = master.read_bytes()
                with self.assertRaises(ValueError):
                    quote.write_pdf_conversion_workbook(master, converted)
                self.assertEqual(master.read_bytes(), before)
                self.assertFalse(converted.exists())

    def test_pdf_conversion_refuses_unresolved_or_ambiguous_theme_fonts(self):
        relationship = (
            f'<Relationship Id="rTheme" Type="{NS_REL[1:-1]}/theme" '
            'Target="theme/custom.xml" {mode}/>'
        )
        drawing = (
            f'<a:rPr xmlns:a="{NS_A[1:-1]}"><a:latin typeface="+mn-lt"/></a:rPr>'
        ).encode()
        for label, relationships, theme in (
            ("external", relationship.format(mode='TargetMode="External"'), b"<theme/>"),
            ("duplicate", relationship.format(mode="") * 2, b"<theme/>"),
            ("missing_font", relationship.format(mode=""), b"<theme/>"),
            ("missing_part", relationship.format(mode=""), None),
        ):
            with self.subTest(label=label), tempfile.TemporaryDirectory() as tmp:
                source = Path(tmp) / "source.xlsx"
                converted = Path(tmp) / "conversion.xlsx"
                with zipfile.ZipFile(source, "w") as archive:
                    archive.writestr("xl/drawings/drawing1.xml", drawing)
                    archive.writestr(
                        "xl/_rels/workbook.xml.rels",
                        f'<Relationships xmlns="{NS_PACKAGE_REL[1:-1]}">{relationships}</Relationships>',
                    )
                    if theme is not None:
                        archive.writestr("xl/theme/custom.xml", theme)
                before = source.read_bytes()
                with self.assertRaises(ValueError):
                    quote.write_pdf_conversion_workbook(source, converted)
                self.assertEqual(source.read_bytes(), before)
                self.assertFalse(converted.exists())

    def test_real_libreoffice_pdf_render_preserves_template_fidelity(self):
        running_in_ci = os.environ.get("CI", "").lower() in {"1", "true", "yes"}
        executables = quote.libreoffice_candidates()
        if not executables:
            message = "LibreOffice is unavailable locally; hosted CI must run this regression with its readiness gate."
            if running_in_ci:
                self.fail(message)
            self.skipTest(message)
        if shutil.which("fc-match") is None:
            message = "fontconfig fc-match is unavailable; hosted CI must prove font readiness."
            if running_in_ci:
                self.fail(message)
            self.skipTest(message)

        for family in ("Arial", "Calibri"):
            result = subprocess.run(
                ["fc-match", "-f", "%{family}\\n", family],
                capture_output=True,
                text=True,
                check=False,
                timeout=10,
            )
            self.assertEqual(result.returncode, 0, family)
            self.assertTrue(result.stdout.strip(), family)

        import pypdfium2 as pdfium

        brief = commercial_test_brief({
            "company": {
                "name": "Rendered Fidelity Co",
                "header_lines": ["Rendered Fidelity Co", "1 Fidelity Road"],
                "logo_data_url": non_square_logo_data_url(),
            },
            "project": {"title": "Rendered PDF Fidelity"},
            "payment_terms": [],
            "terms_heading": "",
            "notes_heading": "",
            "standard_notes": [],
        })
        price = quote.PriceRow(
            row_number=1,
            section="Graphics",
            description="Non-square printed graphics",
            unit_hint="sqm",
            cost=120,
            gst_multiplier=1,
            markup=1,
            remark="",
        )
        lines = [
            quote.QuoteLine(
                section=f"Graphics {index}",
                quantity=2,
                unit="sqm",
                description=f"Continuation component {index:02d}",
                pricing_keyword="continuation component",
                display_price="",
                matched_price=price,
                amount=240,
                match_status="matched",
                match_candidates=[],
            )
            for index in range(1, 46)
        ]
        # An Included line prints the word Included in the Estimate column of the rendered PDF (#363).
        lines.insert(0, quote.QuoteLine(
            "Graphics", 1, "lot", "Rendered coordination service", "", "Included", None, 0.0,
            "included", [], price_mode="Included",
        ))

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            first_output = root / "first"
            second_output = root / "second"
            negative_output = root / "negative"
            first_output.mkdir()
            second_output.mkdir()
            negative_output.mkdir()
            xlsx_path = root / "quotation.xlsx"
            negative_xlsx_path = root / "quotation-negative.xlsx"
            first_pdf = first_output / "quotation.pdf"
            second_pdf = second_output / "quotation.pdf"
            negative_pdf = negative_output / "quotation-negative.pdf"
            quote.write_quote_layout_xlsx(KONCEPT_LAYOUT, xlsx_path, brief, lines)
            make_nonbold_header_control(xlsx_path, negative_xlsx_path)

            self.assertEqual(quote.libreoffice_pdf_export(xlsx_path, first_pdf), "libreoffice_exported")
            self.assertEqual(quote.libreoffice_pdf_export(xlsx_path, second_pdf), "libreoffice_exported")
            self.assertEqual(quote.libreoffice_pdf_export(negative_xlsx_path, negative_pdf), "libreoffice_exported")
            for pdf_path in (first_pdf, second_pdf, negative_pdf):
                self.assertTrue(pdf_path.exists())
                self.assertGreater(pdf_path.stat().st_size, 100)
                self.assertTrue(pdf_path.read_bytes().startswith(b"%PDF-"))

            with zipfile.ZipFile(KONCEPT_LAYOUT) as template_zf, zipfile.ZipFile(xlsx_path) as output_zf:
                template_sheet = ET.fromstring(template_zf.read("xl/worksheets/sheet1.xml"))
                output_sheet_xml = output_zf.read("xl/worksheets/sheet1.xml")
                output_sheet = ET.fromstring(output_sheet_xml)
                template_workbook = ET.fromstring(template_zf.read("xl/workbook.xml"))
                output_workbook = ET.fromstring(output_zf.read("xl/workbook.xml"))
                output_styles = ET.fromstring(output_zf.read("xl/styles.xml"))
                template_drawing = ET.fromstring(template_zf.read("xl/drawings/drawing1.xml"))
                drawing = ET.fromstring(output_zf.read("xl/drawings/drawing1.xml"))
                logo_dimensions = quote.image_dimensions(output_zf.read("xl/media/header_logo.png"), "image/png")

            self.assertEqual(column_widths(output_sheet), column_widths(template_sheet))
            self.assertEqual(
                output_sheet.find(f"{NS_MAIN}pageMargins").attrib,
                template_sheet.find(f"{NS_MAIN}pageMargins").attrib,
            )
            self.assertEqual(
                output_sheet.find(f"{NS_MAIN}pageSetup").attrib,
                template_sheet.find(f"{NS_MAIN}pageSetup").attrib,
            )
            self.assertEqual(
                output_sheet.find(f"{NS_MAIN}sheetFormatPr").attrib,
                template_sheet.find(f"{NS_MAIN}sheetFormatPr").attrib,
            )
            self.assertTrue(set(merge_refs(template_sheet)).issubset(set(merge_refs(output_sheet))))

            output_last_row = dimension_last_row(output_sheet)
            print_area = output_workbook.find(
                f"{NS_MAIN}definedNames/{NS_MAIN}definedName[@name='_xlnm.Print_Area']"
            )
            self.assertIsNotNone(print_area)
            self.assertEqual(print_area.text, f"Quotation!$A$1:$I${output_last_row}")
            # Right-side text belongs to page 1; later logos are explicit drawings.
            self.assertFalse(defined_name_text(output_workbook, "_xlnm.Print_Titles"))

            for ref in ("A20", "B20", "C20", "E20"):
                header_font = font_for_style(output_styles, cell_style(output_sheet, ref))
                self.assertIsNotNone(header_font.find(f"{NS_MAIN}b"), ref)

            anchors = drawing.findall(f"{NS_DRAWING}twoCellAnchor")
            template_anchors = template_drawing.findall(f"{NS_DRAWING}twoCellAnchor")
            text_anchor = next(anchor for anchor in anchors if anchor.find(f"{NS_DRAWING}sp") is not None)
            logo_anchor = next(anchor for anchor in anchors if anchor.find(f"{NS_DRAWING}pic") is not None)
            template_text_anchor = next(anchor for anchor in template_anchors if anchor.find(f"{NS_DRAWING}sp") is not None)
            self.assertEqual(
                drawing_anchor_geometry(text_anchor, "sp"),
                drawing_anchor_geometry(template_text_anchor, "sp"),
            )
            logo_ext = logo_anchor.find(f"{NS_DRAWING}pic/{NS_DRAWING}spPr/{NS_A}xfrm/{NS_A}ext")
            logo_off = logo_anchor.find(f"{NS_DRAWING}pic/{NS_DRAWING}spPr/{NS_A}xfrm/{NS_A}off")
            logo_width = int(logo_ext.attrib["cx"])
            logo_height = int(logo_ext.attrib["cy"])
            logo_region = quote.header_logo_region_extent({"xl/worksheets/sheet1.xml": output_sheet_xml})
            expected_logo_extent = quote.fitted_header_logo_extent(logo_dimensions, logo_region)
            self.assertEqual((logo_width, logo_height), expected_logo_extent)
            self.assertAlmostEqual(logo_width / logo_height, 4.0, places=2)
            self.assertLessEqual(logo_width, quote.HEADER_LOGO_MAX_WIDTH_EMU)
            self.assertLessEqual(logo_height, quote.HEADER_LOGO_MAX_HEIGHT_EMU)
            self.assertEqual(logo_off.attrib, {"x": str(quote.HEADER_LOGO_OFFSET_X_EMU), "y": str(quote.HEADER_LOGO_OFFSET_Y_EMU)})
            for tag, value in quote.HEADER_LOGO_ANCHOR_FROM.items():
                self.assertEqual(logo_anchor.find(f"{NS_DRAWING}from/{NS_DRAWING}{tag}").text, value)
            for tag, value in quote.header_logo_anchor_to_values(
                expected_logo_extent,
                quote.header_logo_row_height_emu({"xl/worksheets/sheet1.xml": output_sheet_xml}),
            ).items():
                self.assertEqual(logo_anchor.find(f"{NS_DRAWING}to/{NS_DRAWING}{tag}").text, value)

            render_scale = 2.0

            def rendered_pages(pdf_path):
                document = pdfium.PdfDocument(str(pdf_path))
                try:
                    pages = []
                    for page in document:
                        page_size = page.get_size()
                        textpage = page.get_textpage()
                        text = re.sub(r"\s+", " ", textpage.get_text_range() or "")
                        image = page.render(scale=render_scale).to_pil().convert("RGB")
                        dark_mask = image.convert("L").point(lambda value: 255 if value < 245 else 0)
                        pages.append({
                            "size": page_size,
                            "text": text,
                            "image": image,
                            "ink_bbox": dark_mask.getbbox(),
                            "logo_bbox": synthetic_logo_bbox(image),
                            "header_bbox": pdf_text_bbox(textpage, "Rendered Fidelity Co") if "Rendered Fidelity Co" in text else None,
                            "header_fonts": pdf_phrase_font_names(textpage, "Rendered Fidelity Co") if "Rendered Fidelity Co" in text else [],
                            "client_fonts": pdf_phrase_font_names(textpage, "Saved Client") if "Saved Client" in text else [],
                            "quantity_bbox": pdf_text_bbox(textpage, "Quantity") if "Quantity" in text else None,
                            "quantity_weights": pdf_phrase_font_weights(textpage, "Quantity") if "Quantity" in text else [],
                        })
                    return pages
                finally:
                    document.close()

            first_pages = rendered_pages(first_pdf)
            second_pages = rendered_pages(second_pdf)
            negative_pages = rendered_pages(negative_pdf)
            self.assertGreaterEqual(len(first_pages), 3)
            self.assertEqual(len(first_pages), len(second_pages))
            self.assertEqual(len(first_pages), len(negative_pages))

            for page_data in first_pages:
                page_width, page_height = page_data["size"]
                self.assertAlmostEqual(page_width, 595.28, delta=1.0)
                self.assertAlmostEqual(page_height, 841.89, delta=1.0)
                self.assertLess(page_width, page_height)
                self.assertTrue(page_data["text"].strip())
                self.assertIsNotNone(page_data["ink_bbox"])

            first_page = first_pages[0]
            self.assertIn("Rendered Fidelity Co", first_page["text"])
            for expected in ("Quantity", "Service", "Estimate", "2 sqm", "Rendered coordination service"):
                self.assertIn(expected, first_page["text"])
            # The Included line prints the word in its own row's Estimate cell, not 0.00.
            self.assertIn("Rendered coordination service Included", first_page["text"])
            self.assertIsNotNone(first_page["logo_bbox"])
            self.assertIsNotNone(first_page["header_bbox"])
            self.assertTrue(first_page["header_fonts"])
            self.assertTrue(all(
                name.split("+")[-1] in {"Calibri", "Calibri-Bold", "Carlito", "Carlito-Regular", "Carlito-Bold"}
                for name in first_page["header_fonts"]
            ), first_page["header_fonts"])
            self.assertIsNotNone(first_page["quantity_bbox"])
            self.assertTrue(first_page["client_fonts"])
            self.assertTrue(all(
                name.split("+")[-1] in {"Arial", "ArialMT", "LiberationSans", "LiberationSans-Regular"}
                for name in first_page["client_fonts"]
            ), first_page["client_fonts"])

            logo_bbox = first_page["logo_bbox"]
            logo_width_px = logo_bbox[2] - logo_bbox[0]
            logo_height_px = logo_bbox[3] - logo_bbox[1]
            logo_aspect = logo_width_px / logo_height_px
            header_bbox_px = pdf_bbox_to_pixels(first_page["header_bbox"], first_page["size"], render_scale)
            header_separation_px = max(
                header_bbox_px[1] - logo_bbox[3],
                logo_bbox[1] - header_bbox_px[3],
                header_bbox_px[0] - logo_bbox[2],
                logo_bbox[0] - header_bbox_px[2],
            )
            page_width, page_height = first_page["size"]
            logo_pdf_bbox = (
                logo_bbox[0] / render_scale,
                page_height - logo_bbox[3] / render_scale,
                logo_bbox[2] / render_scale,
                page_height - logo_bbox[1] / render_scale,
            )
            self.assertGreater(logo_width_px, 20)
            self.assertGreater(logo_height_px, 5)
            self.assertAlmostEqual(logo_aspect, 4.0, delta=0.35)
            self.assertGreater(logo_pdf_bbox[0], page_width * 0.30)
            self.assertGreater(first_page["header_bbox"][0], page_width * 0.40)
            self.assertGreater(first_page["header_bbox"][3], page_height * 0.65)
            self.assertGreater(logo_pdf_bbox[3], page_height * 0.65)
            self.assertGreater(header_separation_px, 1)

            later_pages = first_pages[1:]
            continuation_pages = [page for page in later_pages if "Continuation component" in page["text"]]
            repeated_header_pages = [
                page
                for page in later_pages
                if all(header in page["text"] for header in ("Quantity", "Service", "Estimate"))
            ]
            logo_continuation_pages = [page for page in later_pages if page["logo_bbox"] is not None]
            self.assertTrue(continuation_pages)
            self.assertTrue(repeated_header_pages)
            self.assertTrue(logo_continuation_pages)
            self.assertIn("Continuation component 45", " ".join(page["text"] for page in continuation_pages))

            normal_quantity_bbox = pdf_bbox_to_pixels(first_page["quantity_bbox"], first_page["size"], render_scale)
            negative_quantity_bbox = pdf_bbox_to_pixels(negative_pages[0]["quantity_bbox"], negative_pages[0]["size"], render_scale)
            comparison_bbox = (
                min(normal_quantity_bbox[0], negative_quantity_bbox[0]),
                min(normal_quantity_bbox[1], negative_quantity_bbox[1]),
                max(normal_quantity_bbox[2], negative_quantity_bbox[2]),
                max(normal_quantity_bbox[3], negative_quantity_bbox[3]),
            )
            normal_ink = raster_ink_score(first_page["image"], comparison_bbox)
            negative_ink = raster_ink_score(negative_pages[0]["image"], comparison_bbox)
            self.assertGreater(normal_ink, negative_ink)

            first_signature = [
                (page["size"], hashlib.sha256(page["image"].tobytes()).hexdigest())
                for page in first_pages
            ]
            second_signature = [
                (page["size"], hashlib.sha256(page["image"].tobytes()).hexdigest())
                for page in second_pages
            ]
            self.assertEqual(first_signature, second_signature)
            print(
                "SQAG rendered fidelity measurements: "
                + json.dumps(
                    {
                        "page_count": len(first_pages),
                        "page_size_points": [round(value, 2) for value in first_page["size"]],
                        "orientation": "portrait",
                        "logo_bounds_px": list(logo_bbox),
                        "logo_bounds_points": [round(value, 2) for value in logo_pdf_bbox],
                        "logo_aspect": round(logo_aspect, 3),
                        "header_bounds_points": [round(value, 2) for value in first_page["header_bbox"]],
                        "header_bounds_px": list(header_bbox_px),
                        "header_logo_separation_px": header_separation_px,
                        "quantity_pdfium_weights": first_page["quantity_weights"],
                        "bold_proof_method": "rendered normal-vs-regular negative control",
                        "bold_negative_control_ink": {"normal": normal_ink, "regular_control": negative_ink},
                        "continuation_pages": len(continuation_pages),
                        "repeated_header_pages": len(repeated_header_pages),
                        "logo_continuation_pages": len(logo_continuation_pages),
                        "source_page_setup": template_sheet.find(f"{NS_MAIN}pageSetup").attrib,
                        "source_page_margins": template_sheet.find(f"{NS_MAIN}pageMargins").attrib,
                    },
                    sort_keys=True,
                )
            )

    def test_page_specific_headers_keep_full_logo_and_content_on_manual_pages(self):
        brief, lines = header_fidelity_case()
        original_digest = hashlib.sha256(KONCEPT_LAYOUT.read_bytes()).hexdigest()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "quotation.xlsx"
            quote.write_quote_layout_xlsx(KONCEPT_LAYOUT, path, brief, lines)
            with zipfile.ZipFile(path) as zf:
                sheet = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
                workbook = ET.fromstring(zf.read("xl/workbook.xml"))
                drawing = ET.fromstring(zf.read("xl/drawings/drawing1.xml"))
                rels = ET.fromstring(zf.read("xl/drawings/_rels/drawing1.xml.rels"))
                logo_bytes = zf.read("xl/media/header_logo.png")
                self.assertEqual(logo_bytes, base64.b64decode(brief["company"]["logo_data_url"].split(",", 1)[1]))
        self.assertEqual(hashlib.sha256(KONCEPT_LAYOUT.read_bytes()).hexdigest(), original_digest)
        self.assertFalse(defined_name_text(workbook, "_xlnm.Print_Titles"))
        self.assertTrue(no_trailing_blank_print_page(sheet, workbook))
        breaks = row_break_ids(sheet)
        self.assertGreaterEqual(len(breaks), 2)
        logos = [anchor for anchor in drawing if anchor.find(f"{NS_DRAWING}pic") is not None]
        self.assertEqual(len(logos), len(breaks) + 1)
        self.assertEqual(
            [int(anchor.find(f"{NS_DRAWING}from/{NS_DRAWING}row").text) for anchor in logos],
            [1] + [row + 1 for row in breaks],
        )
        identities = [anchor.find(f"{NS_DRAWING}pic/{NS_DRAWING}nvPicPr/{NS_DRAWING}cNvPr").attrib["id"] for anchor in logos]
        self.assertEqual(len(identities), len(set(identities)))
        image_rel_ids = {rel.attrib["Id"] for rel in rels if rel.attrib["Target"] == "../media/header_logo.png"}
        self.assertEqual(len(image_rel_ids), 1)
        row_heights = {int(row.attrib["r"]): float(row.attrib.get("ht", sheet.find(f"{NS_MAIN}sheetFormatPr").attrib["defaultRowHeight"])) for row in sheet.findall(f"{NS_MAIN}sheetData/{NS_MAIN}row")}
        default_height = float(sheet.find(f"{NS_MAIN}sheetFormatPr").attrib["defaultRowHeight"])
        for anchor in logos:
            pic = anchor.find(f"{NS_DRAWING}pic")
            ext = pic.find(f"{NS_DRAWING}spPr/{NS_A}xfrm/{NS_A}ext")
            width, height = int(ext.attrib["cx"]), int(ext.attrib["cy"])
            self.assertEqual(width, quote.HEADER_LOGO_CANONICAL_WIDTH_EMU)
            self.assertAlmostEqual(width / height, 4.0, places=3)
            self.assertFalse(pic.find(f"{NS_DRAWING}blipFill/{NS_A}srcRect").attrib)
            self.assertIn(pic.find(f"{NS_DRAWING}blipFill/{NS_A}blip").attrib[f"{NS_REL}embed"], image_rel_ids)
            self.assertEqual(anchor.find(f"{NS_DRAWING}from/{NS_DRAWING}col").text, "8")
            start_row = int(anchor.find(f"{NS_DRAWING}from/{NS_DRAWING}row").text)
            end_row = int(anchor.find(f"{NS_DRAWING}to/{NS_DRAWING}row").text)
            anchored_height = sum(round(row_heights.get(row + 1, default_height) * quote.EMU_PER_POINT) for row in range(start_row, end_row))
            anchored_height += int(anchor.find(f"{NS_DRAWING}to/{NS_DRAWING}rowOff").text)
            anchored_height -= int(anchor.find(f"{NS_DRAWING}from/{NS_DRAWING}rowOff").text)
            self.assertEqual(anchored_height, height)
        text_anchors = [anchor for anchor in drawing if anchor.find(f"{NS_DRAWING}sp") is not None]
        self.assertEqual(len(text_anchors), 1)
        self.assertLess(int(text_anchors[0].find(f"{NS_DRAWING}to/{NS_DRAWING}row").text), quote.FIRST_PRINT_PAGE_END_ROW)
        header_text = " ".join(node.text or "" for node in text_anchors[0].iter(f"{NS_A}t"))
        for expected in brief["company"]["header_lines"] + [brief["project_number"]]:
            self.assertIn(expected, header_text)
        item_rows = [quote.parse_cell_ref(find_cell_ref(sheet, line.description))[0] for line in lines]
        continuation_header_rows = [
            start + quote.CONTINUATION_TABLE_HEADER_OFFSET
            for start in [value + 1 for value in breaks]
            if any(start + quote.CONTINUATION_BODY_OFFSET <= row < start + quote.CONTINUATION_PAGE_HEIGHT for row in item_rows)
        ]
        self.assertTrue(continuation_header_rows)
        for row in [20] + continuation_header_rows:
            for column, expected in [("B", "Quantity"), ("C", "Service"), ("E", "Estimate")]:
                self.assertEqual(cell_value(sheet, f"{column}{row}"), expected)
        for line in lines:
            ref = find_cell_ref(sheet, line.description)
            self.assertTrue(ref, line.description)
            row = quote.parse_cell_ref(ref)[0]
            self.assertEqual(cell_value(sheet, f"B{row}"), "2 sqm")
            self.assertEqual(float(cell_value(sheet, f"E{row}")), 328.8)
        for label, amount in [("Total", 14796), ("GST 9%", 1331.64), ("Total including GST", 16127.64)]:
            row = quote.parse_cell_ref(find_cell_ref(sheet, label))[0]
            self.assertEqual(float(cell_value(sheet, f"E{row}")), amount)
        for expected in ("Saved payment term", "Saved note", "Saved acceptance", "Saved Signatory", "Saved Title"):
            self.assertTrue(find_cell_ref(sheet, expected), expected)

    def test_real_libreoffice_pdf_full_edges_and_page_one_only_header(self):
        self.assert_real_header_fidelity(header_fidelity_case)

    def test_real_libreoffice_pdf_acceptance_clears_continuation_header(self):
        self.assert_real_header_fidelity(continuation_acceptance_fidelity_case)

    def assert_real_header_fidelity(self, fidelity_case):
        if not quote.libreoffice_candidates() or shutil.which("fc-match") is None:
            message = "Real header-v2 fidelity requires LibreOffice and fontconfig."
            if os.environ.get("CI", "").lower() in {"1", "true", "yes"}:
                self.fail(message)
            self.skipTest(message)
        import pypdfium2 as pdfium

        brief, lines = fidelity_case()
        brief["line_items"] = [
            {"section": line.section, "quantity": line.quantity, "unit": line.unit,
             "description": line.description, "display_price": "Included"}
            for line in lines
        ]
        scale = 2.0
        first_signature = []
        measurements = []
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            brief_path = root / "brief.json"
            brief_path.write_text(json.dumps(brief), encoding="utf-8")
            for run in ("first", "second"):
                output = root / run
                with mock.patch.object(sys, "argv", [
                    "generate_quote.py", "--brief", str(brief_path), "--out", str(output),
                    "--template", str(KONCEPT_CATALOG), "--layout-template", str(KONCEPT_LAYOUT),
                    "--pdf-mode", "workbook",
                ]), mock.patch.object(quote, "powershell_pdf_export", side_effect=AssertionError("LibreOffice must export the workbook")):
                    self.assertEqual(quote.main(), 0)
                self.assertIn("pdf_status=libreoffice_exported", (output / "export_status.txt").read_text(encoding="utf-8"))
                with zipfile.ZipFile(output / "quotation.xlsx") as zf:
                    sheet = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
                    margins = sheet.find(f"{NS_MAIN}pageMargins").attrib
                    expected_page_count = len(row_break_ids(sheet)) + 1
                    drawing_bytes = zf.read("xl/drawings/drawing1.xml")
                if run == "first":
                    first_drawing_bytes = drawing_bytes
                else:
                    self.assertEqual(drawing_bytes, first_drawing_bytes)
                doc = pdfium.PdfDocument(str(output / "quotation.pdf"))
                signature = []
                all_text = []
                try:
                    self.assertEqual(len(doc), expected_page_count)
                    for index, page in enumerate(doc):
                        page_size = page.get_size()
                        width, height = page_size
                        self.assertAlmostEqual(width, 595.28, delta=1)
                        self.assertAlmostEqual(height, 841.89, delta=1)
                        self.assertLess(width, height)
                        textpage = page.get_textpage()
                        text = re.sub(r"\s+", " ", textpage.get_text_range() or "")
                        all_text.append(text)
                        self.assertTrue(text.strip())
                        image = page.render(scale=scale).to_pil().convert("RGB")
                        signature.append((page_size, hashlib.sha256(image.tobytes()).hexdigest()))
                        objects = [obj for obj in page.get_objects() if obj.type == pdfium.raw.FPDF_PAGEOBJ_IMAGE
                                   and obj.get_bounds()[0] > width * .4 and obj.get_bounds()[1] > height * .65]
                        self.assertEqual(len(objects), 1, f"page {index + 1}")
                        bounds = objects[0].get_bounds()
                        self.assertGreaterEqual(bounds[0], float(margins["left"]) * 72 - 1)
                        self.assertLessEqual(bounds[2], width - float(margins["right"]) * 72 + 1)
                        self.assertGreaterEqual(bounds[1], float(margins["bottom"]) * 72 - 1)
                        self.assertLessEqual(bounds[3], height - float(margins["top"]) * 72 + 1)
                        self.assertAlmostEqual((bounds[2] - bounds[0]) / (bounds[3] - bounds[1]), 4.0, delta=.03)
                        full = pdf_bbox_to_pixels(bounds, page_size, scale)
                        left, top, right, bottom = full
                        w, h = right - left, bottom - top
                        expected_edges = {
                            "left": (left, top + h * .1, left + w * .025, top + h * .9),
                            "right": (right - w * .025, top + h * .1, right, top + h * .9),
                            "top": (left, top, right, top + h * .1),
                            "bottom": (left, bottom - h * .1, right, bottom),
                        }
                        edges = {}
                        for edge, expected in expected_edges.items():
                            actual = logo_edge_bbox(image, edge, near=full)
                            self.assertIsNotNone(actual, f"page {index + 1}: {edge} edge is missing")
                            for measured, intended in zip(actual, expected):
                                self.assertAlmostEqual(measured, intended, delta=2, msg=f"page {index + 1}: {edge}")
                            edges[edge] = actual
                        header_words = brief["company"]["header_lines"] + [brief["project_number"]]
                        if index == 0:
                            for phrase in header_words:
                                self.assertIn(phrase, text)
                            boxes = [pdf_text_bbox(textpage, phrase) for phrase in header_words]
                            header = (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))
                            self.assertGreater(max(header[0] - bounds[2], bounds[0] - header[2], header[1] - bounds[3], bounds[1] - header[3]), 1)
                        else:
                            for phrase in header_words:
                                self.assertNotIn(phrase, text, f"page {index + 1}: header text repeated")
                        if index == len(doc) - 1:
                            acceptance_boxes = []
                            for phrase in (
                                brief["acceptance"]["text"], brief["acceptance"]["person_label"],
                                brief["acceptance"]["stamp_label"], brief["acceptance"]["date_label"],
                                brief["signature"]["company_signatory"], brief["signature"]["company_title"],
                            ):
                                self.assertIn(phrase, text)
                                box = pdf_text_bbox(textpage, phrase)
                                self.assertLess(box[3], bounds[1] - 1, f"page {index + 1}: {phrase} overlaps the logo")
                                acceptance_boxes.append(box)
                            if run == "first":
                                final_acceptance_boxes = acceptance_boxes
                        if "Boundary component" in text:
                            for heading in ("Quantity", "Service", "Estimate"):
                                self.assertIn(heading, text)
                        if run == "first":
                            measurements.append({"page": index + 1, "logo_bounds_points": bounds,
                                                 "edge_markers": edges, "right_header_text": index == 0,
                                                 "acceptance_boxes_points": final_acceptance_boxes if index == len(doc) - 1 else []})
                    combined = " ".join(all_text)
                    for line in lines:
                        self.assertIn(line.description, combined)
                    for content in brief["payment_terms"] + brief["standard_notes"] + ["Saved acceptance", "Saved Signatory", "Saved Title"]:
                        self.assertIn(content, combined)
                finally:
                    doc.close()
                if run == "first":
                    first_signature = signature
                else:
                    self.assertEqual(signature, first_signature)
            # A cropped, still-wide image must fail the edge oracle even though
            # its drawing extent and bounding-box aspect have not changed.
            with zipfile.ZipFile(root / "first" / "quotation.xlsx") as zf:
                parts = {name: zf.read(name) for name in zf.namelist()}
            drawing = ET.fromstring(parts["xl/drawings/drawing1.xml"])
            for pic in drawing.findall(f".//{NS_DRAWING}pic"):
                pic.find(f"{NS_DRAWING}blipFill/{NS_A}srcRect").attrib["r"] = "20000"
            parts["xl/drawings/drawing1.xml"] = ET.tostring(drawing, encoding="utf-8", xml_declaration=True)
            clipped_xlsx = root / "clipped.xlsx"
            with zipfile.ZipFile(clipped_xlsx, "w", zipfile.ZIP_DEFLATED) as zf:
                for name, data in parts.items():
                    zf.writestr(name, data)
            self.assertEqual(quote.libreoffice_pdf_export(clipped_xlsx, root / "clipped.pdf"), "libreoffice_exported")
            doc = pdfium.PdfDocument(str(root / "clipped.pdf"))
            try:
                self.assertIsNone(logo_edge_bbox(doc[0].render(scale=scale).to_pil().convert("RGB"), "right"))
            finally:
                doc.close()
        print("SQAG header-v2 rendered fidelity: " + json.dumps({"pages": measurements, "repeated_generation": "PASS", "cropped_logo_negative_control": "PASS"}, sort_keys=True))

    def test_layout_strips_catalog_brackets_from_customer_output_descriptions(self):
        brief = {
            "company_identity": "Koncept Image",
            "quote_date": "2026-06-04",
            "client": {
                "name": "Sample Client",
                "attention": "Alex Tan",
            },
            "project": {
                "title": "Sample Project",
            },
            "line_items": [],
        }
        lines = [
            quote.QuoteLine(
                section="Hospitality",
                quantity=4,
                unit="day",
                description="[ Coffee / Tea and supplies for 100 people per day ]",
                pricing_keyword="",
                display_price="Included",
                matched_price=None,
                amount=0,
                match_status="included",
                match_candidates=[],
            ),
            quote.QuoteLine(
                section="Hospitality",
                quantity=1,
                unit="lot",
                description="[ Pantry counter ] - Service counter with lockable storage",
                pricing_keyword="",
                display_price="Included",
                matched_price=None,
                amount=0,
                match_status="included",
                match_candidates=[],
            ),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "quotation.xlsx"
            quote.write_quote_layout_xlsx(KONCEPT_LAYOUT, path, brief, lines)

            with zipfile.ZipFile(path) as zf:
                sheet = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))

        self.assertTrue(find_cell_ref(sheet, "Coffee / Tea and supplies for 100 people per day"))
        self.assertTrue(find_cell_ref(sheet, "Pantry counter - Service counter with lockable storage"))
        self.assertFalse(find_cell_ref(sheet, "[ Coffee / Tea and supplies for 100 people per day ]"))

    def test_unresolved_manual_display_placeholder_blocks_quotation_output(self):
        brief = {
            "company_identity": "Koncept Image",
            "quote_date": "2026-06-04",
            "client": {
                "name": "Sample Client",
                "attention": "Alex Tan",
            },
            "project": {
                "title": "Sample Project",
            },
            "line_items": [
                {
                    "section": "Furniture Rental",
                    "quantity": 4,
                    "unit": "nos",
                    "description": "Round cafe tables for seating clusters",
                    "display_price": "Manual display price",
                }
            ],
        }
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            brief_path = tmp_path / "brief.json"
            out_dir = tmp_path / "out"
            brief_path.write_text(json.dumps(brief), encoding="utf-8")

            with mock.patch.object(sys, "argv", [
                "generate_quote.py",
                "--brief",
                str(brief_path),
                "--out",
                str(out_dir),
                "--template",
                str(KONCEPT_CATALOG),
                "--layout-template",
                str(KONCEPT_LAYOUT),
            ]):
                self.assertEqual(quote.main(), 2)

            self.assertTrue((out_dir / "pricing_matches.csv").exists())
            self.assertFalse((out_dir / "quotation.xlsx").exists())

    def test_build_quote_rows_preserves_display_price_text(self):
        brief = {
            "company_identity": "Koncept Image",
            "quote_date": "2026-06-04",
            "client": {
                "name": "Sample Client",
                "attention": "Alex Tan",
            },
            "project": {
                "title": "Sample Project",
            },
            "line_items": [],
            "payment_terms": [],
        }
        line = quote.QuoteLine(
            section="Furniture Rental",
            quantity=1,
            unit="lot",
            description="Artificial green wall panels and potted plants",
            pricing_keyword="",
            display_price="Included",
            matched_price=None,
            amount=None,
            match_status="manual-display",
            match_candidates=[],
        )

        rows = quote.build_quote_rows(brief, [line])

        self.assertTrue(any(row and row[-1] == "Included" for row in rows))

    def test_build_quote_rows_includes_zero_tax_row_from_quote_config(self):
        brief = {
            "company_identity": "Koncept Image",
            "quote_date": "2026-06-04",
            "currency": "IDR",
            "tax": {"label": "VAT", "rate": 0},
            "client": {
                "name": "Sample Client",
                "attention": "Alex Tan",
            },
            "project": {
                "title": "Sample Project",
            },
            "line_items": [],
            "payment_terms": [],
        }
        line = quote.QuoteLine(
            section="Graphics",
            quantity=1,
            unit="lot",
            description="Printed backdrop",
            pricing_keyword="printed backdrop",
            display_price="",
            matched_price=None,
            amount=120,
            match_status="manual",
            match_candidates=[],
        )

        rows = quote.build_quote_rows(brief, [line])
        pdf_lines = quote.build_pdf_lines(rows)

        self.assertIn(["", "", "Total", "120.00", "IDR"], rows)
        self.assertIn(["", "", "VAT 0%", "0.00", "IDR"], rows)
        self.assertIn(["", "", "Total including VAT", "120.00", "IDR"], rows)
        self.assertTrue(any("VAT 0%  0.00  IDR" in line for line in pdf_lines))

    def test_pdf_cell_map_includes_zero_tax_row_from_quote_config(self):
        brief = {
            "company_identity": "Koncept Image",
            "quote_date": "2026-06-04",
            "currency": "IDR",
            "tax": {"label": "VAT", "rate": 0},
            "client": {
                "name": "Sample Client",
                "attention": "Alex Tan",
            },
            "project": {
                "title": "Sample Project",
            },
            "line_items": [],
            "payment_terms": [],
        }
        line = quote.QuoteLine(
            section="Graphics",
            quantity=1,
            unit="lot",
            description="Printed backdrop",
            pricing_keyword="printed backdrop",
            display_price="",
            matched_price=None,
            amount=120,
            match_status="manual",
            match_candidates=[],
        )

        cells = quote.build_pdf_cell_map(brief, [line])

        self.assertEqual(cells[(92, 5)], 120)
        self.assertEqual(cells[(93, 4)], "VAT 0%")
        self.assertEqual(cells[(93, 5)], 0)
        self.assertEqual(cells[(93, 6)], "IDR")
        self.assertEqual(cells[(94, 4)], "Total including VAT")
        self.assertEqual(cells[(94, 5)], 120)

    def test_unresolved_manual_display_rows_require_confirmation(self):
        unresolved = quote.QuoteLine(
            section="Furniture Rental",
            quantity=4,
            unit="nos",
            description="Round cafe tables for seating clusters",
            pricing_keyword="",
            display_price="",
            matched_price=None,
            amount=None,
            match_status="manual-display",
            match_candidates=[],
        )
        placeholder = quote.QuoteLine(
            section="Furniture Rental",
            quantity=4,
            unit="nos",
            description="Round cafe tables for seating clusters",
            pricing_keyword="",
            display_price="Manual display price",
            matched_price=None,
            amount=None,
            match_status="manual-display",
            match_candidates=[],
        )
        included = quote.QuoteLine(
            section="Furniture Rental",
            quantity=1,
            unit="lot",
            description="Furniture package included in package",
            pricing_keyword="",
            display_price="Included",
            matched_price=None,
            amount=None,
            match_status="manual-display",
            match_candidates=[],
        )

        issues = quote.confirmation_issues([], [unresolved])
        placeholder_issues = quote.confirmation_issues([], [placeholder])
        confirmed_issues = quote.confirmation_issues([], [included])

        self.assertIn(
            "Manual display pricing required: Round cafe tables for seating clusters / enter a display price, choose a catalog keyword, or remove this line",
            issues,
        )
        self.assertIn(
            "Manual display pricing required: Round cafe tables for seating clusters / enter a display price, choose a catalog keyword, or remove this line",
            placeholder_issues,
        )
        self.assertEqual(confirmed_issues, [])

    def test_every_row_needs_a_positive_quantity_and_unit_before_generation(self):
        # #334 row 5 (owner answer Q4): the webapp refuses a row without a size, and so does the generator.
        brief = {"line_items": [
            {"section": "Furniture", "quantity": "", "unit": "", "description": "Synthetic included rug",
             "price_mode": "Included", "display_price": "Included"},
            {"section": "Furniture", "quantity": "", "unit": "", "description": "Synthetic venue power",
             "display_price": "By organiser"},
            {"section": "Furniture", "quantity": 2, "unit": "", "description": "Synthetic stool",
             "unit_price_override": "15.00"},
            {"section": "Furniture", "quantity": 0, "unit": "nos", "description": "Synthetic lamp",
             "price_mode": "Included", "display_price": "Included"},
            {"section": "Furniture", "quantity": 1, "unit": "nos", "description": "Synthetic sized table",
             "price_mode": "Included", "display_price": "Included"},
        ]}
        lines = quote.prepare_lines(brief, [], allow_ambiguous=True)
        issues = quote.confirmation_issues([], lines)
        for description in ("Synthetic included rug", "Synthetic venue power", "Synthetic stool", "Synthetic lamp"):
            self.assertIn(f"Quantity and unit needed: {description} / give the row a quantity above 0 and a unit", issues)
        self.assertFalse(any("Synthetic sized table" in issue for issue in issues))
        self.assertEqual(quote.confirmation_issues([], lines[-1:]), [])

    def test_suspicious_one_metre_structural_rows_require_quantity_review(self):
        rows = [
            quote.PriceRow(
                row_number=1,
                section="Booth Structure",
                description="m length top fascia structure at height 3.99m",
                unit_hint="m length",
                cost=250,
                gst_multiplier=1.0,
                markup=1.5,
                remark="",
            )
        ]
        brief = {
            "line_items": [{
                "section": "Booth Structure",
                "quantity": 1,
                "unit": "m",
                "description": "Top fascia branding structure integrated above the booth perimeter",
                "pricing_keyword": "top fascia structure",
            }]
        }

        [line] = quote.prepare_lines(brief, rows, allow_ambiguous=True)
        issues = quote.confirmation_issues([], [line])

        self.assertEqual(line.match_status, "quantity-review")
        self.assertIsNone(line.matched_price)
        self.assertIsNone(line.amount)
        self.assertIn(
            "Quantity needs review: Top fascia branding structure integrated above the booth perimeter / confirm measured quantity before pricing",
            issues,
        )

    def test_exact_catalog_id_one_metre_structural_row_stays_priced(self):
        rows = quote.extract_price_rows(KONCEPT_CATALOG)
        partition_keyword = "synthetic-structures-synthetic-double-side-partition"
        partition_description = "m length synthetic double side partition"
        brief = {
            "line_items": [{
                "section": "Booth Structure",
                "quantity": 1,
                "unit": "m length",
                "description": partition_description,
                "pricing_keyword": partition_keyword,
            }]
        }

        [line] = quote.prepare_lines(brief, rows, allow_ambiguous=True)

        self.assertEqual(line.match_status, "matched")
        self.assertIsNotNone(line.matched_price)
        self.assertEqual(line.matched_price.pricing_id, partition_keyword)
        self.assertEqual(line.matched_price.sale_unit_price, 40.25)
        self.assertEqual(line.amount, 40.25)

    def test_fractional_information_counter_requires_quantity_review(self):
        rows = [
            quote.PriceRow(
                row_number=1,
                section="COUNTERS AND CABINETS",
                description="nos. of 1m length x 1m height x 0.5m Width lockable information counter",
                unit_hint="nos",
                cost=800,
                gst_multiplier=1.0,
                markup=1.5,
                remark="",
                pricing_id="counters.lockable-information-counter",
                aliases=["lockable information counter"],
            )
        ]
        brief = {
            "line_items": [{
                "section": "COUNTERS AND CABINETS",
                "quantity": 0.5,
                "unit": "m length",
                "description": "0.5m length lockable information counter",
                "pricing_keyword": "lockable information counter",
            }]
        }

        [line] = quote.prepare_lines(brief, rows, allow_ambiguous=True)

        self.assertEqual(line.match_status, "quantity-review")
        self.assertIsNone(line.matched_price)
        self.assertIsNone(line.amount)

    def test_structure_sections_are_itemized_by_default(self):
        lines = [
            quote.QuoteLine(
                section="Booth Structure",
                quantity=2,
                unit="m length",
                description="Painted partition wall",
                pricing_keyword="booth-structure.partition-wall",
                display_price="",
                matched_price=None,
                amount=300,
                match_status="matched",
                match_candidates=[],
            ),
            quote.QuoteLine(
                section="Booth Structure",
                quantity=1,
                unit="each",
                description="Painted support column",
                pricing_keyword="booth-structure.support-column",
                display_price="",
                matched_price=None,
                amount=120,
                match_status="matched",
                match_candidates=[],
            ),
        ]

        entries = quote.render_quote_entries(lines, {})

        self.assertEqual(entries[0]["kind"], "section")
        self.assertIsNone(entries[0].get("amount"))
        self.assertNotIn("coverage", entries[0])
        self.assertEqual(entries[1]["amount"], 300)
        self.assertEqual(entries[2]["amount"], 120)

    def test_explicit_section_total_mode_still_groups_when_requested(self):
        lines = [
            quote.QuoteLine(
                section="Booth Structure",
                quantity=2,
                unit="m length",
                description="Painted partition wall",
                pricing_keyword="booth-structure.partition-wall",
                display_price="",
                matched_price=None,
                amount=300,
                match_status="matched",
                match_candidates=[],
            ),
            quote.QuoteLine(
                section="Booth Structure",
                quantity=1,
                unit="each",
                description="Painted support column",
                pricing_keyword="booth-structure.support-column",
                display_price="",
                matched_price=None,
                amount=120,
                match_status="matched",
                match_candidates=[],
            ),
        ]

        entries = quote.render_quote_entries(lines, {"section_pricing": {"Booth Structure": "section_total"}})

        self.assertEqual(entries[0]["amount"], 420)
        self.assertEqual(entries[1]["amount"], None)
        self.assertEqual(entries[2]["amount"], None)
        self.assertEqual(entries[0]["coverage"], "Covers line items 1.1 to 1.2")

    def test_deferred_price_is_literal_and_excluded_from_grouped_formula_totals(self):
        def item(row_id, description, *, price=None, deferred=False):
            row = {"source_basis_line_id": row_id, "section": "Special Effects",
                   "description": description, "quantity": 2, "unit": "nos"}
            row["pricing_authority"] = {
                "schema": quote.PRICING_AUTHORITY_SCHEMA, "version": 1, "variant": "none" if price is None else "manual",
                "context": quote.pricing_authority_context(row),
                **({"price": price, "currency": "SGD"} if price is not None else {}),
            }
            if deferred:
                row["deferred_pricing"] = "a" * 64
            return row

        brief = {"_pricing_authority_enforced": True, "currency": "SGD", "tax": {"label": "GST", "rate": 0.09},
                 "_pricing_reference_authority": {"id": "synthetic", "source": "local", "currency": "SGD",
                                                   "digest": "sha256:" + "b" * 64},
                 "client": {"name": "Synthetic Client", "attention": "Test Contact"},
                 "section_pricing": {"Special Effects": "section_total"}, "project": {"title": "Synthetic exhibit"},
                 "line_items": [item("first", "First priced item", price=50),
                                item("deferred", "=Deferred synthetic sculpture", deferred=True),
                                item("last", "Last priced item", price=75)]}
        lines = quote.prepare_lines(brief, [], False, trusted_pricing_reference=brief["_pricing_reference_authority"])
        self.assertEqual([line.match_status for line in lines], ["manual-price", "deferred-pricing", "manual-price"])
        self.assertEqual(quote.confirmation_issues([], lines), [])
        self.assertTrue(quote.confirmation_issues([], lines[1:2]))
        self.assertIsNone(lines[1].amount)
        entries = quote.render_quote_entries(lines, brief)
        self.assertEqual(entries[0]["coverage"], "Covers resolved line items only")
        self.assertEqual(entries[0]["amount"], 250)
        self.assertEqual(entries[2]["amount"], "Price to be discussed")
        self.assertIsNone(quote.render_quote_entries(lines[1:2], brief)[0]["amount"])

        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "quotation.xlsx"
            quote.write_quote_layout_xlsx(KONCEPT_LAYOUT, path, brief, lines)
            with zipfile.ZipFile(path) as workbook:
                sheet = ET.fromstring(workbook.read("xl/worksheets/sheet1.xml"))
        ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
        deferred_ref = find_cell_ref(sheet, "Price to be discussed")
        self.assertTrue(deferred_ref.startswith("E"))
        deferred_cell = sheet.find(f".//{ns}c[@r='{deferred_ref}']")
        self.assertEqual(deferred_cell.get("t"), "inlineStr")
        self.assertIsNone(deferred_cell.find(ns + "f"))
        for label, value in (("Total", 250), ("GST 9%", 22.5), ("Total including GST", 272.5)):
            row_number = quote.parse_cell_ref(find_cell_ref(sheet, label))[0]
            self.assertEqual(float(cell_value(sheet, f"E{row_number}")), value)
        self.assertEqual(len(worksheet_formulas(sheet)), 3)

    def test_layout_keeps_quantity_column_readable_and_signatory_title_visible(self):
        tmp, path = generate_layout_workbook()
        self.addCleanup(tmp.cleanup)

        with zipfile.ZipFile(path) as zf:
            sheet = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))

        quantity_col = next(
            col
            for col in sheet.find(f"{NS_MAIN}cols")
            if col.attrib.get("min") == "2" and col.attrib.get("max") == "2"
        )
        self.assertEqual(quantity_col.attrib["width"], "10.5")
        self.assertTrue(find_cell_ref(sheet, "Director").startswith("B"))

    def test_layout_totals_use_bordered_styles(self):
        tmp, path = generate_layout_workbook()
        self.addCleanup(tmp.cleanup)

        with zipfile.ZipFile(path) as zf:
            sheet = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
            workbook = ET.fromstring(zf.read("xl/workbook.xml"))
            styles = ET.fromstring(zf.read("xl/styles.xml"))

        total_ref = find_cell_ref(sheet, "Total")
        gst_ref = find_cell_ref(sheet, "GST 9%")
        grand_ref = find_cell_ref(sheet, "Total including GST")
        self.assertEqual(total_ref, "D27")
        self.assertEqual(gst_ref, "D28")
        self.assertEqual(grand_ref, "D29")
        self.assertEqual(cell_value(sheet, "F27"), "SGD")
        self.assertEqual(cell_value(sheet, "F28"), "SGD")
        self.assertEqual(cell_value(sheet, "F29"), "SGD")
        self.assertEqual(cell_value(sheet, "D92"), "")
        self.assertEqual(worksheet_formulas(sheet), ["SUM(E22:E26)", "ROUND(E27*0.090000,2)", "SUM(E27:E28)"])
        self.assertAlmostEqual(float(cell_value(sheet, "E27")), 2400.0)
        self.assertAlmostEqual(float(cell_value(sheet, "E28")), 216.0)
        self.assertAlmostEqual(float(cell_value(sheet, "E29")), 2616.0)

        for ref in ("D27", "E27", "F27"):
            border = border_for_style(styles, cell_style(sheet, ref))
            self.assertEqual(border.find(f"{NS_MAIN}top").attrib.get("style"), "thin")

        for ref in ("D28", "E28", "F28"):
            border = border_for_style(styles, cell_style(sheet, ref))
            self.assertIsNone(border.find(f"{NS_MAIN}top").attrib.get("style"))
            self.assertIsNone(border.find(f"{NS_MAIN}bottom").attrib.get("style"))

        for ref in ("D29", "E29", "F29"):
            border = border_for_style(styles, cell_style(sheet, ref))
            self.assertEqual(border.find(f"{NS_MAIN}top").attrib.get("style"), "thin")
            self.assertEqual(border.find(f"{NS_MAIN}bottom").attrib.get("style"), "double")

        cols = sheet.find(f"{NS_MAIN}cols")
        d_col = next(col for col in cols if col.attrib.get("min") == "4" and col.attrib.get("max") == "4")
        self.assertEqual(d_col.attrib["width"], "14")
        calc_pr = workbook.find(f"{NS_MAIN}calcPr")
        self.assertIsNotNone(calc_pr)
        self.assertEqual(calc_pr.attrib.get("fullCalcOnLoad"), "1")
        self.assertEqual(calc_pr.attrib.get("forceFullCalc"), "1")

    def test_layout_totals_can_display_quote_currency_vat_and_fx_from_quote_config(self):
        tmp, path = generate_layout_workbook({"currency": "MYR", "exchange_rate": 2, "tax": {"label": "VAT", "rate": 0.2}})
        self.addCleanup(tmp.cleanup)

        with zipfile.ZipFile(path) as zf:
            sheet = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))

        self.assertEqual(cell_value(sheet, "E21"), "MYR")
        self.assertAlmostEqual(float(cell_value(sheet, "E24")), 4800.0)
        self.assertAlmostEqual(float(cell_value(sheet, "E27")), 4800.0)
        self.assertEqual(cell_value(sheet, "F27"), "MYR")
        self.assertEqual(cell_value(sheet, "F28"), "MYR")
        self.assertEqual(cell_value(sheet, "F29"), "MYR")
        self.assertEqual(find_cell_ref(sheet, "GST 9%"), "")
        self.assertEqual(find_cell_ref(sheet, "VAT 20%"), "D28")
        self.assertEqual(find_cell_ref(sheet, "Total including VAT"), "D29")
        self.assertEqual(worksheet_formulas(sheet), ["SUM(E22:E26)", "ROUND(E27*0.200000,2)", "SUM(E27:E28)"])
        self.assertAlmostEqual(float(cell_value(sheet, "E28")), 960.0)
        self.assertAlmostEqual(float(cell_value(sheet, "E29")), 5760.0)

    def test_recovered_quote_commercial_values_reach_xlsx_and_pdf_cell_map(self):
        brief = {
            "company_identity": "Saved Quotation Co",
            "quote_date": "2026-06-06",
            "project_number": "SQAG-451-001",
            "client": {"name": "Saved Client", "attention": "Saved Contact", "title": "Director", "address": ["1 Saved Road"]},
            "project": {"title": "Recovered Booth"},
            "currency": "USD",
            "exchange_rate": 1.37,
            "tax": {"label": "GST", "rate": 0.09},
            "company": {"name": "Saved Quotation Co", "header_lines": ["Saved Quotation Co", "1 Saved Road"], "logo_data_url": logo_data_url()},
            "acceptance": {"company_name": "Saved Quotation Co", "text": "Saved acceptance", "person_label": "Saved person", "stamp_label": "Saved stamp", "date_label": "Saved date"},
            "signature": {"company_signatory": "Saved Signatory", "company_title": "Saved Title", "company_date_label": "Saved date"},
            "terms_heading": "Saved Terms",
            "payment_terms": ["Saved payment term"],
            "notes_heading": "Saved Notes",
            "standard_notes": ["Saved note"],
            "line_items": [],
        }
        priced = quote.PriceRow(1, "Graphics", "Saved captured graphics", "sqm", 100, 1.09, 1, "", pricing_id="saved-graphics")
        lines = [
            quote.QuoteLine("Graphics", 2, "sqm", "Saved captured graphics", "saved-graphics", "", priced, 200, "matched", [], unit_price_override=100),
            quote.QuoteLine("Graphics", 1, "lot", "Saved included item", "", "Included", None, None, "included", [], price_mode="Included"),
        ]
        pdf_cells = quote.build_pdf_cell_map(brief, lines)
        self.assertEqual(pdf_cells[(21, 5)], "USD")
        self.assertAlmostEqual(pdf_cells[(92, 5)], 274.0)
        self.assertAlmostEqual(pdf_cells[(93, 5)], 24.66)
        self.assertAlmostEqual(pdf_cells[(94, 5)], 298.66)
        self.assertEqual(pdf_cells[(93, 4)], "GST 9%")

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "quotation.xlsx"
        quote.write_quote_layout_xlsx(KONCEPT_LAYOUT, path, brief, lines)
        with zipfile.ZipFile(path) as zf:
            sheet = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
        total_row = quote.parse_cell_ref(find_cell_ref(sheet, "Total"))[0]
        tax_row = quote.parse_cell_ref(find_cell_ref(sheet, "GST 9%"))[0]
        grand_row = quote.parse_cell_ref(find_cell_ref(sheet, "Total including GST"))[0]
        self.assertEqual(cell_value(sheet, f"F{total_row}"), "USD")
        self.assertAlmostEqual(float(cell_value(sheet, f"E{total_row}")), 274.0)
        self.assertAlmostEqual(float(cell_value(sheet, f"E{tax_row}")), 24.66)
        self.assertAlmostEqual(float(cell_value(sheet, f"E{grand_row}")), 298.66)
        included_row = quote.parse_cell_ref(find_cell_ref(sheet, "Saved included item"))[0]
        self.assertEqual(cell_value(sheet, f"E{included_row}"), "Included")

    def test_recovered_explicit_price_edit_reaches_xlsx_and_pdf_everywhere(self):
        brief = commercial_test_brief({
            "line_items": [{
                "section": "Graphics",
                "quantity": 2,
                "unit": "sqm",
                "description": "Captured graphics",
                "pricing_keyword": "",
                "unit_price_override": 120,
                "price_mode": "Priced",
            }],
        })

        [line] = quote.prepare_lines(brief, [], allow_ambiguous=True)
        self.assertEqual(line.unit_price_override, 120)
        self.assertEqual(line.amount, 240)
        pdf_cells = quote.build_pdf_cell_map(brief, [line])
        self.assertAlmostEqual(pdf_cells[(92, 5)], 328.8)
        self.assertAlmostEqual(pdf_cells[(93, 5)], 29.59)
        self.assertAlmostEqual(pdf_cells[(94, 5)], 358.39)

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "quotation.xlsx"
            quote.write_quote_layout_xlsx(KONCEPT_LAYOUT, path, brief, [line])
            with zipfile.ZipFile(path) as zf:
                sheet = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
        total_row = quote.parse_cell_ref(find_cell_ref(sheet, "Total"))[0]
        tax_row = quote.parse_cell_ref(find_cell_ref(sheet, "GST 9%"))[0]
        grand_row = quote.parse_cell_ref(find_cell_ref(sheet, "Total including GST"))[0]
        self.assertAlmostEqual(float(cell_value(sheet, f"E{total_row}")), 328.8)
        self.assertAlmostEqual(float(cell_value(sheet, f"E{tax_row}")), 29.59)
        self.assertAlmostEqual(float(cell_value(sheet, f"E{grand_row}")), 358.39)

    def test_new_catalog_match_and_half_cent_rounding_use_explicit_commercial_rule(self):
        self.assertEqual(quote.round_commercial_cents(10.625), 10.63)
        self.assertEqual(quote.round_commercial_cents(1.005), 1.01)
        self.assertEqual(quote.round_commercial_cents(2.674), 2.67)

        catalog_row = quote.PriceRow(
            row_number=1,
            section="Graphics",
            description="Printed graphics",
            unit_hint="sqm",
            cost=77,
            gst_multiplier=1,
            markup=1,
            remark="",
            pricing_id="new-quote-printed-graphics",
        )
        new_brief = commercial_test_brief({
            "line_items": [{
                "section": "Graphics",
                "quantity": 2,
                "unit": "sqm",
                "description": "Printed graphics",
                "pricing_keyword": "new-quote-printed-graphics",
            }],
        })
        [new_line] = quote.prepare_lines(new_brief, [catalog_row], allow_ambiguous=True)
        self.assertEqual(new_line.match_status, "matched")
        self.assertEqual(new_line.matched_price.sale_unit_price, 77)
        self.assertEqual(new_line.amount, 154)

        half_cent_brief = commercial_test_brief({
            "exchange_rate": 1,
            "line_items": [{
                "section": "Graphics",
                "quantity": 1,
                "unit": "lot",
                "description": "Half-cent boundary",
                "pricing_keyword": "",
                "unit_price_override": 10.625,
                "price_mode": "Priced",
            }],
        })
        [half_cent_line] = quote.prepare_lines(half_cent_brief, [], allow_ambiguous=True)
        self.assertEqual(half_cent_line.amount, 10.63)
        pdf_cells = quote.build_pdf_cell_map(half_cent_brief, [half_cent_line])
        self.assertEqual((pdf_cells[(92, 5)], pdf_cells[(93, 5)], pdf_cells[(94, 5)]), (10.63, 0.96, 11.59))

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "quotation.xlsx"
            quote.write_quote_layout_xlsx(KONCEPT_LAYOUT, path, half_cent_brief, [half_cent_line])
            with zipfile.ZipFile(path) as zf:
                sheet = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
        total_row = quote.parse_cell_ref(find_cell_ref(sheet, "Total"))[0]
        tax_row = quote.parse_cell_ref(find_cell_ref(sheet, "GST 9%"))[0]
        grand_row = quote.parse_cell_ref(find_cell_ref(sheet, "Total including GST"))[0]
        self.assertEqual((
            float(cell_value(sheet, f"E{total_row}")),
            float(cell_value(sheet, f"E{tax_row}")),
            float(cell_value(sheet, f"E{grand_row}")),
        ), (10.63, 0.96, 11.59))

    def test_layout_totals_show_zero_tax_row_from_quote_config(self):
        tmp, path = generate_layout_workbook({"currency": "IDR", "exchange_rate": 1, "tax": {"label": "VAT", "rate": 0}})
        self.addCleanup(tmp.cleanup)

        with zipfile.ZipFile(path) as zf:
            sheet = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
            styles = ET.fromstring(zf.read("xl/styles.xml"))

        total_ref = find_cell_ref(sheet, "Total")
        tax_ref = find_cell_ref(sheet, "VAT 0%")
        grand_ref = find_cell_ref(sheet, "Total including VAT")
        self.assertEqual(total_ref, "D27")
        self.assertEqual(tax_ref, "D28")
        self.assertEqual(grand_ref, "D29")
        self.assertEqual(cell_value(sheet, "F27"), "IDR")
        self.assertEqual(cell_value(sheet, "F28"), "IDR")
        self.assertEqual(cell_value(sheet, "F29"), "IDR")
        self.assertEqual(worksheet_formulas(sheet), ["SUM(E22:E26)", "ROUND(E27*0.000000,2)", "SUM(E27:E28)"])
        self.assertAlmostEqual(float(cell_value(sheet, "E27")), 2400.0)
        self.assertAlmostEqual(float(cell_value(sheet, "E28")), 0.0)
        self.assertAlmostEqual(float(cell_value(sheet, "E29")), 2400.0)
        self.assertEqual(num_fmt_for_style(styles, cell_style(sheet, "E28")), "4")

    def test_layout_tax_rounds_to_cents_not_whole_dollars(self):
        brief = {
            "company_identity": "Koncept Image",
            "quote_date": "2026-06-04",
            "project_number": "KI-TAX-001",
            "client": {"name": "Sample Client", "attention": "Alex Tan"},
            "project": {"title": "Tax Rounding Booth"},
            "line_items": [],
            "payment_terms": [],
            "tax": {"label": "VAT", "rate": 0.5},
            "company": {
                "name": "Koncept Image Pte Ltd",
                "header_lines": ["Koncept Image Pte Limited"],
                "logo_data_url": logo_data_url(),
            },
            "acceptance": {
                "company_name": "Koncept Image Pte Ltd",
                "text": "We accept the quotation amount and the terms",
                "person_label": "Person in charge",
                "stamp_label": "Company name & stamp",
                "date_label": "Date:",
            },
            "signature": {
                "company_signatory": "Francies Cheng",
                "company_title": "Director",
                "company_date_label": "Date:",
            },
        }
        price = quote.PriceRow(1, "Electrical", "nos. 10W LED Spotlight", "nos", 45, 1.09, 1, "")
        line = quote.QuoteLine("Electrical", 3, "nos", "10W LED Spotlight", "10W LED Spotlight", "", price, 135, "matched", [])
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "quotation.xlsx"

        quote.write_quote_layout_xlsx(KONCEPT_LAYOUT, path, brief, [line])

        with zipfile.ZipFile(path) as zf:
            sheet = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))

        total_row = quote.parse_cell_ref(find_cell_ref(sheet, "Total"))[0]
        tax_row = quote.parse_cell_ref(find_cell_ref(sheet, "VAT 50%"))[0]
        grand_row = quote.parse_cell_ref(find_cell_ref(sheet, "Total including VAT"))[0]
        self.assertEqual(worksheet_formulas(sheet), [f"SUM(E22:E{total_row - 1})", f"ROUND(E{total_row}*0.500000,2)", f"SUM(E{total_row}:E{tax_row})"])
        self.assertAlmostEqual(float(cell_value(sheet, f"E{total_row}")), 135.0)
        self.assertAlmostEqual(float(cell_value(sheet, f"E{tax_row}")), 67.5)
        self.assertAlmostEqual(float(cell_value(sheet, f"E{grand_row}")), 202.5)

    def test_layout_uses_dynamic_print_area_without_forced_extra_pages(self):
        tmp, path = generate_layout_workbook()
        self.addCleanup(tmp.cleanup)

        with zipfile.ZipFile(path) as zf:
            sheet = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
            workbook = ET.fromstring(zf.read("xl/workbook.xml"))

        dimension = sheet.find(f"{NS_MAIN}dimension")
        row_breaks = sheet.find(f"{NS_MAIN}rowBreaks")
        sheet_view = sheet.find(f"{NS_MAIN}sheetViews/{NS_MAIN}sheetView")

        self.assertEqual(defined_name_text(workbook, "_xlnm.Print_Area"), "Quotation!$A$1:$I$47")
        self.assertEqual(dimension.attrib.get("ref"), "A1:I47")
        self.assertIsNone(row_breaks)
        self.assertNotEqual(sheet_view.attrib.get("view"), "pageBreakPreview")
        self.assertEqual(cell_value(sheet, "B45"), "Director")
        self.assertEqual(cell_value(sheet, "B47"), "")
        self.assertFalse([
            item.attrib.get("r")
            for item in sheet.iter(f"{NS_MAIN}c")
            if quote.parse_cell_ref(item.attrib.get("r", "A1"))[0] > 47 and quote.parse_cell_ref(item.attrib.get("r", "A1"))[1] <= 9
        ])

    def test_layout_print_area_trims_trailing_blank_manual_page(self):
        root = ET.Element(f"{NS_MAIN}worksheet")
        ET.SubElement(root, f"{NS_MAIN}sheetData")
        third_break = quote.CONTINUATION_PAGE_START_ROW + (quote.CONTINUATION_PAGE_HEIGHT * 2) - 1
        quote.set_ooxml_cell(root, third_break, 1, "payload")
        expected_breaks = [
            quote.FIRST_PRINT_PAGE_END_ROW,
            quote.CONTINUATION_PAGE_START_ROW + quote.CONTINUATION_PAGE_HEIGHT - 1,
            third_break,
        ]
        self.assertEqual(quote.manual_page_break_ids(third_break + 1), expected_breaks)
        self.assertEqual(quote.printable_last_row(root, third_break + 1, True), third_break)
        self.assertEqual(quote.manual_page_break_ids(quote.printable_last_row(root, third_break + 1, True)), expected_breaks[:2])

    def test_first_page_capacity_and_manual_break_contract(self):
        self.assertEqual(quote.FIRST_PRINT_PAGE_END_ROW, 55)
        self.assertEqual(quote.CONTINUATION_PAGE_START_ROW, 56)
        self.assertEqual(quote.CONTINUATION_PAGE_HEIGHT, 61)
        self.assertEqual(quote.CONTINUATION_PAGE_START_ROW, quote.FIRST_PRINT_PAGE_END_ROW + 1)
        first_continuation_end = quote.CONTINUATION_PAGE_START_ROW + quote.CONTINUATION_PAGE_HEIGHT - 1
        self.assertEqual(quote.manual_page_break_ids(first_continuation_end), [quote.FIRST_PRINT_PAGE_END_ROW])
        self.assertEqual(
            quote.manual_page_break_ids(first_continuation_end + quote.CONTINUATION_PAGE_HEIGHT + 1),
            [quote.FIRST_PRINT_PAGE_END_ROW, first_continuation_end, first_continuation_end + quote.CONTINUATION_PAGE_HEIGHT],
        )

    def test_layout_moves_excel_overflow_row_to_continuation_body(self):
        root = ET.Element(f"{NS_MAIN}worksheet")
        ET.SubElement(root, f"{NS_MAIN}sheetData")
        continuation_pages: set[int] = set()

        row_number = quote.ensure_quote_entry_page(
            root,
            quote.FIRST_PRINT_PAGE_END_ROW + 1,
            1,
            "Boundary Booth",
            "EUR",
            {"table_header": "1", "header_currency": "2"},
            continuation_pages,
        )

        self.assertEqual(quote.FIRST_PRINT_PAGE_END_ROW, 55)
        self.assertEqual(row_number, quote.CONTINUATION_PAGE_START_ROW + quote.CONTINUATION_BODY_OFFSET)
        self.assertEqual(find_cell_ref(root, "Pos."), f"A{quote.CONTINUATION_PAGE_START_ROW + quote.CONTINUATION_TABLE_HEADER_OFFSET}")

    def test_hosted_acceptance_row_clears_continuation_logo_band(self):
        page_start = quote.CONTINUATION_PAGE_START_ROW + quote.CONTINUATION_PAGE_HEIGHT
        candidate = page_start + 2
        self.assertEqual(quote.continuation_page_start_for_row(candidate), page_start)
        self.assertIn(page_start - 1, quote.manual_page_break_ids(candidate + 8))
        start_row, moved = quote.layout_chunk_start_row(
            candidate, quote.LayoutChunk("acceptance_signature", quote.SIGNATURE_BLOCK_HEIGHT),
        )
        self.assertTrue(moved)
        self.assertEqual(start_row, page_start + quote.CONTINUATION_BODY_OFFSET)
        self.assertLessEqual(start_row + quote.SIGNATURE_BLOCK_HEIGHT - 1, quote.manual_page_end_for_row(start_row))

    def test_hosted_summary_row_clears_continuation_logo_band(self):
        page_start = quote.CONTINUATION_PAGE_START_ROW + quote.CONTINUATION_PAGE_HEIGHT
        candidate = page_start + 2
        self.assertEqual(quote.continuation_page_start_for_row(candidate), page_start)
        start_row = quote.summary_block_start_row(candidate, quote.TOTAL_BLOCK_HEIGHT)
        self.assertEqual(start_row, page_start + quote.CONTINUATION_BODY_OFFSET)
        self.assertLessEqual(start_row + quote.TOTAL_BLOCK_HEIGHT - 1, quote.manual_page_end_for_row(start_row))

    def test_summary_and_layout_clearance_preserve_first_page_and_body_rows(self):
        candidates = [22, quote.FIRST_PRINT_PAGE_END_ROW - quote.SIGNATURE_BLOCK_HEIGHT + 1]
        for page_index in range(3):
            page_start = quote.CONTINUATION_PAGE_START_ROW + page_index * quote.CONTINUATION_PAGE_HEIGHT
            candidates.extend(range(page_start, page_start + quote.CONTINUATION_BODY_OFFSET + 2))
        for candidate in candidates:
            with self.subTest(candidate=candidate):
                page_start = quote.continuation_page_start_for_row(candidate)
                expected = max(candidate, page_start + quote.CONTINUATION_BODY_OFFSET) if page_start is not None else candidate
                self.assertEqual(quote.summary_block_start_row(candidate, quote.TOTAL_BLOCK_HEIGHT), expected)
                row, moved = quote.layout_chunk_start_row(candidate, quote.LayoutChunk("signature", quote.SIGNATURE_BLOCK_HEIGHT))
                self.assertEqual(row, expected)
                self.assertEqual(moved, expected != candidate)

    def test_header_clearance_precedes_summary_and_layout_bottom_fit(self):
        candidate = quote.CONTINUATION_PAGE_START_ROW + quote.CONTINUATION_PAGE_HEIGHT + 2
        block_height = quote.CONTINUATION_PAGE_HEIGHT - quote.CONTINUATION_BODY_OFFSET + 1
        expected = quote.next_continuation_page_start(candidate) + quote.CONTINUATION_BODY_OFFSET
        self.assertEqual(quote.summary_block_start_row(candidate, block_height), expected)
        row, moved = quote.layout_chunk_start_row(candidate, quote.LayoutChunk("footer", block_height))
        self.assertEqual(row, expected)
        self.assertTrue(moved)

    def test_three_page_workbook_keeps_hosted_acceptance_below_logo(self):
        brief, lines = continuation_acceptance_fidelity_case()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "quotation.xlsx"
            quote.write_quote_layout_xlsx(KONCEPT_LAYOUT, path, brief, lines)
            with zipfile.ZipFile(path) as zf:
                self.assertIsNone(zf.testzip())
                sheet = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
                workbook = ET.fromstring(zf.read("xl/workbook.xml"))
                drawing = ET.fromstring(zf.read("xl/drawings/drawing1.xml"))
        self.assertEqual(row_break_ids(sheet), [
            quote.FIRST_PRINT_PAGE_END_ROW,
            quote.CONTINUATION_PAGE_START_ROW + quote.CONTINUATION_PAGE_HEIGHT - 1,
        ])
        self.assertTrue(no_trailing_blank_print_page(sheet, workbook))
        acceptance_row = quote.parse_cell_ref(find_acceptance_sequence_ref(sheet, brief["acceptance"]["text"]))[0]
        page_start = quote.continuation_page_start_for_row(acceptance_row)
        self.assertEqual(page_start, quote.CONTINUATION_PAGE_START_ROW + quote.CONTINUATION_PAGE_HEIGHT)
        self.assertGreaterEqual(acceptance_row, page_start + quote.CONTINUATION_BODY_OFFSET)
        for row in range(page_start, page_start + quote.CONTINUATION_BODY_OFFSET):
            for column in ("B", "E"):
                self.assertEqual(cell_value(sheet, f"{column}{row}"), "")
        for column, offset, expected in (
            ("B", 0, brief["acceptance"]["company_name"]),
            ("E", 0, brief["acceptance"]["text"]),
            ("B", 4, "_____________________________"),
            ("E", 4, "_____________________________________"),
            ("B", 5, brief["signature"]["company_signatory"]),
            ("E", 5, brief["acceptance"]["person_label"]),
            ("B", 6, brief["signature"]["company_title"]),
            ("E", 6, brief["acceptance"]["stamp_label"]),
            ("B", 7, brief["signature"]["company_date_label"]),
            ("E", 7, brief["acceptance"]["date_label"]),
        ):
            self.assertEqual(cell_value(sheet, f"{column}{acceptance_row + offset}"), expected)
        logos = [anchor for anchor in drawing if anchor.find(f"{NS_DRAWING}pic") is not None]
        self.assertEqual(len(logos), 3)
        first_extent = logos[0].find(f"{NS_DRAWING}pic/{NS_DRAWING}spPr/{NS_A}xfrm/{NS_A}ext").attrib
        for anchor, expected_row in zip(logos, [1] + [break_id + 1 for break_id in row_break_ids(sheet)]):
            self.assertEqual(anchor.find(f"{NS_DRAWING}from/{NS_DRAWING}row").text, str(expected_row))
            self.assertEqual(anchor.find(f"{NS_DRAWING}from/{NS_DRAWING}col").text, "8")
            pic = anchor.find(f"{NS_DRAWING}pic")
            self.assertEqual(pic.find(f"{NS_DRAWING}spPr/{NS_A}xfrm/{NS_A}ext").attrib, first_extent)
            self.assertFalse(pic.find(f"{NS_DRAWING}blipFill/{NS_A}srcRect").attrib)
        self.assertLess(int(logos[-1].find(f"{NS_DRAWING}to/{NS_DRAWING}row").text) + 1, acceptance_row)
        text_anchors = [anchor for anchor in drawing if anchor.find(f"{NS_DRAWING}sp") is not None]
        self.assertEqual(len(text_anchors), 1)
        self.assertLess(int(text_anchors[0].find(f"{NS_DRAWING}to/{NS_DRAWING}row").text), quote.FIRST_PRINT_PAGE_END_ROW)
        header_text = " ".join(node.text or "" for node in text_anchors[0].iter(f"{NS_A}t"))
        for expected in brief["company"]["header_lines"] + [brief["project_number"]]:
            self.assertIn(expected, header_text)
        self.assertFalse(defined_name_text(workbook, "_xlnm.Print_Titles"))
        for header_row in (20, quote.CONTINUATION_PAGE_START_ROW + quote.CONTINUATION_TABLE_HEADER_OFFSET):
            for column, expected in (("B", "Quantity"), ("C", "Service"), ("E", "Estimate")):
                self.assertEqual(cell_value(sheet, f"{column}{header_row}"), expected)
        for line in lines:
            row = quote.parse_cell_ref(find_cell_ref(sheet, line.description))[0]
            self.assertEqual(cell_value(sheet, f"B{row}"), "2 sqm")
            self.assertEqual(float(cell_value(sheet, f"E{row}")), 328.8)
        for expected in brief["payment_terms"] + brief["standard_notes"] + [brief["terms_heading"], brief["notes_heading"]]:
            self.assertTrue(find_cell_ref(sheet, expected), expected)
        for label, expected in (("Total", 7233.6), ("GST 9%", 651.02), ("Total including GST", 7884.62)):
            row = quote.parse_cell_ref(find_cell_ref(sheet, label))[0]
            self.assertEqual(float(cell_value(sheet, f"E{row}")), expected)

    def test_run016_optional_text_is_wrapped_and_admitted_to_manual_pages(self):
        brief, lines = run016_optional_text_pagination_case()
        # One table line fewer leaves room for the red exclusions block, so the notes still straddle row 116.
        del lines[-2]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "quotation.xlsx"
            quote.write_quote_layout_xlsx(KONCEPT_LAYOUT, path, brief, lines)
            with zipfile.ZipFile(path) as zf:
                sheet = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
                workbook = ET.fromstring(zf.read("xl/workbook.xml"))
                styles = ET.fromstring(zf.read("xl/styles.xml"))
                drawing = ET.fromstring(zf.read("xl/drawings/drawing1.xml"))

        breaks = row_break_ids(sheet)
        self.assertEqual(breaks, [55, 116])
        planned_pages = len(breaks) + 1
        self.assertEqual(planned_pages, 3)
        self.assertTrue(no_trailing_blank_print_page(sheet, workbook))

        grand_row = quote.parse_cell_ref(find_cell_ref(sheet, "Total including GST"))[0]
        exclusion_rows = [quote.parse_cell_ref(find_cell_ref(sheet, text))[0] for text in quote.QUOTE_EXCLUSIONS]
        self.assertEqual(quote.parse_cell_ref(find_cell_ref(sheet, quote.QUOTE_EXCLUSIONS_HEADING))[0], grand_row + 3)
        legacy_heading_row = exclusion_rows[-1] + 2
        legacy_first_note_row = legacy_heading_row + 1
        legacy_last_note_row = legacy_first_note_row + len(brief["standard_notes"]) - 1
        self.assertEqual((legacy_first_note_row, legacy_last_note_row), (115, 124))
        self.assertEqual(quote.manual_page_end_for_row(legacy_first_note_row), 116)
        self.assertLessEqual(legacy_first_note_row, 116)
        self.assertGreater(legacy_last_note_row, 116)
        self.assertEqual(
            quote.CONTINUATION_PAGE_START_ROW + quote.CONTINUATION_PAGE_HEIGHT,
            117,
        )

        heading_row = quote.parse_cell_ref(find_cell_ref(sheet, "Notes"))[0]
        acceptance_row = quote.parse_cell_ref(find_acceptance_sequence_ref(sheet, brief["acceptance"]["text"]))[0]
        self.assertEqual(heading_row, 122)
        numbered_rows = {}
        for row_number in range(heading_row + 1, acceptance_row):
            label = cell_value(sheet, f"A{row_number}")
            if label in {f"{index:.2f}" for index in range(1, len(brief["standard_notes"]) + 1)}:
                numbered_rows[int(float(label))] = row_number
        self.assertEqual(numbered_rows[1], 123)
        self.assertGreaterEqual(numbered_rows[2], quote.CONTINUATION_PAGE_START_ROW + quote.CONTINUATION_PAGE_HEIGHT + quote.CONTINUATION_BODY_OFFSET)

        merges = set(merge_refs(sheet))
        self.assertIn(f"A{heading_row}:I{heading_row}", merges)
        self.assertEqual(alignment_for_style(styles, cell_style(sheet, f"A{heading_row}")).attrib.get("wrapText"), "1")
        for index, note in enumerate(brief["standard_notes"], start=1):
            first_row = numbered_rows[index]
            next_row = numbered_rows.get(index + 1, acceptance_row)
            actual = " ".join(cell_value(sheet, f"B{row_number}") for row_number in range(first_row, next_row))
            self.assertEqual(re.sub(r"\s+", " ", actual).strip(), re.sub(r"\s+", " ", note).strip())
            content_rows = [
                row_number
                for row_number in range(first_row, next_row)
                if cell_value(sheet, f"B{row_number}")
            ]
            self.assertEqual(
                {manual_print_page_for_row(row_number) for row_number in content_rows},
                {manual_print_page_for_row(first_row)},
            )
            for row_number in range(first_row, next_row):
                text = cell_value(sheet, f"B{row_number}")
                if not text:
                    continue
                page_start = quote.continuation_page_start_for_row(row_number)
                self.assertIsNotNone(page_start)
                self.assertGreaterEqual(row_number, page_start + quote.CONTINUATION_BODY_OFFSET)
                self.assertLessEqual(row_number, quote.manual_page_end_for_row(row_number))
                self.assertIn(f"B{row_number}:I{row_number}", merges)
                style = cell_style(sheet, f"B{row_number}")
                self.assertEqual(alignment_for_style(styles, style).attrib.get("wrapText"), "1")
                self.assertLessEqual(
                    sum(quote.optional_text_character_width(character) for character in text),
                    quote.OPTIONAL_TEXT_LINE_MAX_WIDTH_EM,
                )

        for row_number in range(117, 122):
            self.assertEqual(cell_value(sheet, f"B{row_number}"), "")
        self.assertEqual(find_cell_refs(sheet, "Pos."), ["A20", "A58"])

        logos = [anchor for anchor in drawing if anchor.find(f"{NS_DRAWING}pic") is not None]
        self.assertEqual(len(logos), planned_pages)
        first_extent = logos[0].find(f"{NS_DRAWING}pic/{NS_DRAWING}spPr/{NS_A}xfrm/{NS_A}ext").attrib
        for anchor, expected_row in zip(logos, [1] + [break_id + 1 for break_id in breaks]):
            self.assertEqual(anchor.find(f"{NS_DRAWING}from/{NS_DRAWING}row").text, str(expected_row))
            self.assertEqual(anchor.find(f"{NS_DRAWING}from/{NS_DRAWING}col").text, "8")
            pic = anchor.find(f"{NS_DRAWING}pic")
            self.assertEqual(pic.find(f"{NS_DRAWING}spPr/{NS_A}xfrm/{NS_A}ext").attrib, first_extent)
            self.assertFalse(pic.find(f"{NS_DRAWING}blipFill/{NS_A}srcRect").attrib)

    def test_long_terms_and_notes_wrap_completely_and_preserve_rich_text(self):
        brief, lines = long_optional_text_pagination_case()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "quotation.xlsx"
            quote.write_quote_layout_xlsx(KONCEPT_LAYOUT, path, brief, lines)
            with zipfile.ZipFile(path) as zf:
                sheet = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
                workbook = ET.fromstring(zf.read("xl/workbook.xml"))
                styles = ET.fromstring(zf.read("xl/styles.xml"))

        breaks = row_break_ids(sheet)
        self.assertEqual(breaks, [55, 116])
        self.assertEqual(len(breaks) + 1, 3)
        self.assertTrue(no_trailing_blank_print_page(sheet, workbook))

        terms_heading_row = quote.parse_cell_ref(find_cell_ref(sheet, "Payment Terms"))[0]
        notes_heading_row = quote.parse_cell_ref(find_cell_ref(sheet, "Standard Notes"))[0]
        acceptance_row = quote.parse_cell_ref(find_acceptance_sequence_ref(sheet, brief["acceptance"]["text"]))[0]
        terms_rows = [
            row_number
            for row_number in range(terms_heading_row + 1, notes_heading_row)
            if cell_value(sheet, f"B{row_number}")
        ]
        notes_rows = [
            row_number
            for row_number in range(notes_heading_row + 1, acceptance_row)
            if cell_value(sheet, f"B{row_number}")
        ]
        normalize = lambda value: re.sub(r"\s+", " ", value).strip()
        self.assertEqual(
            normalize(" ".join(cell_value(sheet, f"B{row}") for row in terms_rows)),
            normalize(" ".join(brief["payment_terms"])),
        )
        self.assertEqual(
            normalize(" ".join(cell_value(sheet, f"B{row}") for row in notes_rows)),
            normalize(" ".join(brief["standard_notes"])),
        )

        merges = set(merge_refs(sheet))
        self.assertIn(f"A{terms_heading_row}:I{terms_heading_row}", merges)
        self.assertIn(f"A{notes_heading_row}:I{notes_heading_row}", merges)
        for row_number in terms_rows + notes_rows:
            self.assertIn(f"B{row_number}:I{row_number}", merges)
            self.assertEqual(alignment_for_style(styles, cell_style(sheet, f"B{row_number}")).attrib.get("wrapText"), "1")
            self.assertLessEqual(
                sum(quote.optional_text_character_width(character) for character in cell_value(sheet, f"B{row_number}")),
                quote.OPTIONAL_TEXT_LINE_MAX_WIDTH_EM,
            )
            page_start = quote.continuation_page_start_for_row(row_number)
            if page_start is not None:
                self.assertGreaterEqual(row_number, page_start + quote.CONTINUATION_BODY_OFFSET)
                self.assertLessEqual(row_number, quote.manual_page_end_for_row(row_number))

        term_runs = [run for row_number in terms_rows for run in cell_inline_runs(sheet, f"B{row_number}")]
        note_runs = [run for row_number in notes_rows for run in cell_inline_runs(sheet, f"B{row_number}")]
        self.assertIn("50% deposit", "".join(text for text, bold, _, _ in term_runs if bold))
        self.assertIn("Remaining 50%", "".join(text for text, _, italic, _ in term_runs if italic))
        self.assertIn("site access", "".join(text for text, _, _, underline in note_runs if underline))

        signature_rows = [acceptance_row + offset for offset in (0, 4, 5, 6, 7)]
        signature_pages = {manual_print_page_for_row(row_number) for row_number in signature_rows}
        self.assertEqual(len(signature_pages), 1)
        for expected in (
            brief["acceptance"]["company_name"],
            brief["acceptance"]["text"],
            brief["acceptance"]["person_label"],
            brief["acceptance"]["stamp_label"],
            brief["acceptance"]["date_label"],
            brief["signature"]["company_signatory"],
            brief["signature"]["company_title"],
            brief["signature"]["company_date_label"],
        ):
            self.assertTrue(find_cell_ref(sheet, expected), expected)

    def _assert_optional_text_capacity_boundary(self, entry_kind, row_count):
        brief, lines, expected_text, expected_lines = optional_text_capacity_case(entry_kind, row_count)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "quotation.xlsx"
            quote.write_quote_layout_xlsx(KONCEPT_LAYOUT, path, brief, lines)
            with zipfile.ZipFile(path) as zf:
                sheet = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
                workbook = ET.fromstring(zf.read("xl/workbook.xml"))
                drawing = ET.fromstring(zf.read("xl/drawings/drawing1.xml"))

        self.assertEqual(
            (
                quote.FIRST_PRINT_PAGE_END_ROW,
                quote.CONTINUATION_PAGE_START_ROW,
                quote.CONTINUATION_PAGE_HEIGHT,
                quote.CONTINUATION_TABLE_HEADER_OFFSET,
                quote.CONTINUATION_CURRENCY_OFFSET,
                quote.CONTINUATION_BODY_OFFSET,
            ),
            (55, 56, 61, 2, 3, 5),
        )
        self.assertEqual(quote.OPTIONAL_TEXT_CONTINUATION_END_GUARD_ROWS, 3)

        acceptance_row = quote.parse_cell_ref(find_acceptance_sequence_ref(sheet, brief["acceptance"]["text"]))[0]
        content_rows = [
            row_number
            for row_number in range(quote.CONTINUATION_PAGE_START_ROW + quote.CONTINUATION_BODY_OFFSET, acceptance_row)
            if cell_value(sheet, f"B{row_number}")
        ]
        fresh_page_capacity = (
            quote.CONTINUATION_PAGE_HEIGHT
            - quote.CONTINUATION_BODY_OFFSET
            - quote.OPTIONAL_TEXT_CONTINUATION_END_GUARD_ROWS
        )
        expected_content_rows = [
            quote.CONTINUATION_PAGE_START_ROW
            + quote.CONTINUATION_BODY_OFFSET
            + (line_index // fresh_page_capacity) * quote.CONTINUATION_PAGE_HEIGHT
            + line_index % fresh_page_capacity
            for line_index in range(row_count)
        ]
        self.assertEqual(content_rows, expected_content_rows)
        self.assertEqual(content_rows[0], 61)
        self.assertEqual([cell_value(sheet, f"B{row}") for row in content_rows], expected_lines)
        self.assertEqual("".join(cell_value(sheet, f"B{row}") for row in content_rows), expected_text)

        content_pages = {manual_print_page_for_row(row) for row in content_rows}
        self.assertIn(2, content_pages)
        breaks = row_break_ids(sheet)
        planned_pages = len(breaks) + 1
        expected_breaks = [55, 116] if row_count <= 57 else [55, 116, 177]
        self.assertEqual(breaks, expected_breaks)
        self.assertEqual(planned_pages, 3 if row_count <= 57 else 4)
        self.assertTrue(no_trailing_blank_print_page(sheet, workbook))
        for intermediate_page in range(2, planned_pages):
            self.assertIn(intermediate_page, content_pages, f"continuation page {intermediate_page} has no optional text")

        runs = [run for row_number in content_rows for run in cell_inline_runs(sheet, f"B{row_number}")]
        self.assertIn("BOLD", "".join(text for text, bold, _, _ in runs if bold))
        self.assertIn("ITALIC", "".join(text for text, _, italic, _ in runs if italic))
        self.assertIn("UNDERLINE", "".join(text for text, _, _, underline in runs if underline))

        logos = [anchor for anchor in drawing if anchor.find(f"{NS_DRAWING}pic") is not None]
        self.assertEqual(len(logos), planned_pages)
        first_extent = logos[0].find(f"{NS_DRAWING}pic/{NS_DRAWING}spPr/{NS_A}xfrm/{NS_A}ext").attrib
        for anchor, expected_row in zip(logos, [1] + [break_id + 1 for break_id in breaks]):
            self.assertEqual(anchor.find(f"{NS_DRAWING}from/{NS_DRAWING}row").text, str(expected_row))
            pic = anchor.find(f"{NS_DRAWING}pic")
            self.assertEqual(pic.find(f"{NS_DRAWING}spPr/{NS_A}xfrm/{NS_A}ext").attrib, first_extent)
            self.assertFalse(pic.find(f"{NS_DRAWING}blipFill/{NS_A}srcRect").attrib)

        signature_rows = [acceptance_row + offset for offset in (0, 4, 5, 6, 7)]
        self.assertEqual({manual_print_page_for_row(row) for row in signature_rows}, {planned_pages})
        for expected in (
            brief["acceptance"]["company_name"],
            brief["acceptance"]["text"],
            brief["acceptance"]["person_label"],
            brief["acceptance"]["stamp_label"],
            brief["acceptance"]["date_label"],
            brief["signature"]["company_signatory"],
            brief["signature"]["company_title"],
            brief["signature"]["company_date_label"],
        ):
            self.assertTrue(find_cell_ref(sheet, expected), expected)

    def test_optional_text_runs_preserve_active_template_font(self):
        for alternate_font in (False, True):
            for kind in ("payment_terms", "standard_notes"):
                with self.subTest(alternate_font=alternate_font, kind=kind), tempfile.TemporaryDirectory() as tmp:
                    directory = Path(tmp)
                    template = KONCEPT_LAYOUT
                    if alternate_font:
                        with zipfile.ZipFile(template) as archive:
                            parts = {info.filename: archive.read(info.filename) for info in archive.infolist()}
                        styles = ET.fromstring(parts["xl/styles.xml"])
                        fonts = styles.find(f"{NS_MAIN}fonts")
                        xfs = styles.find(f"{NS_MAIN}cellXfs")
                        for style_id in (37, 41):
                            font = fonts[int(xfs[style_id].attrib["fontId"])]
                            font.find(f"{NS_MAIN}name").attrib["val"] = "Liberation Serif"
                            font.find(f"{NS_MAIN}sz").attrib["val"] = "9.5"
                        parts["xl/styles.xml"] = ET.tostring(styles)
                        template = directory / "selected-layout.xlsx"
                        with zipfile.ZipFile(template, "w") as archive:
                            for name, content in parts.items():
                                archive.writestr(name, content)
                    brief, lines, expected_text, _ = optional_text_capacity_case(kind, 54)
                    heading_key = "terms_heading" if kind == "payment_terms" else "notes_heading"
                    brief[heading_key] = "Selected font heading"
                    output = directory / "quotation.xlsx"
                    quote.write_quote_layout_xlsx(template, output, brief, lines)
                    with zipfile.ZipFile(output) as archive:
                        sheet = ET.fromstring(archive.read("xl/worksheets/sheet1.xml"))
                        styles = ET.fromstring(archive.read("xl/styles.xml"))
                    fonts = styles.find(f"{NS_MAIN}fonts")
                    xfs = styles.find(f"{NS_MAIN}cellXfs")
                    heading_ref = find_cell_ref(sheet, brief[heading_key])
                    self.assertTrue(heading_ref)
                    content_refs = [
                        node.attrib["r"] for node in sheet.iter(f"{NS_MAIN}c")
                        if node.attrib["r"].startswith("B") and cell_value(sheet, node.attrib["r"]) in expected_text
                        and len(cell_value(sheet, node.attrib["r"])) == quote.OPTIONAL_TEXT_LINE_MAX_WIDTH_EM
                    ]
                    self.assertEqual(len(content_refs), 54)
                    for ref in [heading_ref] + content_refs:
                        node = cell(sheet, ref)
                        font = fonts[int(xfs[int(node.attrib["s"])].attrib["fontId"])]
                        for run in node.findall(f"{NS_MAIN}is/{NS_MAIN}r"):
                            properties = run.find(f"{NS_MAIN}rPr")
                            for tag, font_tag in (("rFont", "name"), ("sz", "sz")):
                                explicit = properties.find(f"{NS_MAIN}{tag}")
                                self.assertIsNotNone(explicit, f"{ref} must not fall back to renderer defaults")
                                self.assertEqual(explicit.attrib["val"], font.find(f"{NS_MAIN}{font_tag}").attrib["val"])

    def test_payment_terms_capacity_boundaries_are_split_without_skipping(self):
        for row_count in (53, 54, 55, 56, 57, 106):
            with self.subTest(row_count=row_count):
                self._assert_optional_text_capacity_boundary("payment_terms", row_count)

    def test_standard_notes_capacity_boundaries_are_split_without_skipping(self):
        for row_count in (53, 54, 55, 56, 57, 106):
            with self.subTest(row_count=row_count):
                self._assert_optional_text_capacity_boundary("standard_notes", row_count)

    def test_optional_text_pages_fit_the_saved_physical_print_height(self):
        for entry_kind in ("payment_terms", "standard_notes"):
            for row_count in (53, 54, 55, 56, 57, 106):
                with self.subTest(entry_kind=entry_kind, row_count=row_count):
                    brief, lines, _, _ = optional_text_capacity_case(entry_kind, row_count)
                    with tempfile.TemporaryDirectory() as tmp:
                        output = Path(tmp) / "quotation.xlsx"
                        quote.write_quote_layout_xlsx(KONCEPT_LAYOUT, output, brief, lines)
                        with zipfile.ZipFile(output) as archive:
                            sheet = ET.fromstring(archive.read("xl/worksheets/sheet1.xml"))
                    setup = sheet.find(f"{NS_MAIN}pageSetup")
                    margins = sheet.find(f"{NS_MAIN}pageMargins")
                    self.assertEqual(setup.attrib["paperSize"], "9")
                    self.assertEqual(setup.attrib["orientation"], "portrait")
                    # A4 height in points, less the saved top and bottom margins.
                    printable_height = 297 / 25.4 * 72 - sum(
                        float(margins.attrib[name]) * 72 for name in ("top", "bottom")
                    )
                    scale = float(setup.attrib["scale"]) / 100
                    default_height = float(sheet.find(f"{NS_MAIN}sheetFormatPr").attrib["defaultRowHeight"])
                    rows = {
                        int(row.attrib["r"]): row
                        for row in sheet.findall(f"{NS_MAIN}sheetData/{NS_MAIN}row")
                    }
                    breaks = row_break_ids(sheet)
                    for page_start, page_end in zip(
                        [break_id + 1 for break_id in breaks], breaks[1:]
                    ):
                        visible_height = sum(
                            float(rows[row].attrib.get("ht", default_height))
                            for row in range(page_start, page_end + 1)
                            if rows[row].attrib.get("hidden") != "1"
                        ) * scale
                        self.assertLessEqual(visible_height, printable_height)
                    for row_number, row in rows.items():
                        if any(quote.ooxml_cell_has_payload(cell) for cell in row):
                            self.assertNotEqual(row.attrib.get("hidden"), "1", row_number)

    def test_continuation_guard_padding_keeps_values_formulas_and_occupied_merges(self):
        cases = (
            ("empty", {114, 115, 116}),
            ("value", {116}),
            ("zero", set()),
            ("formula", set()),
            ("vertical_merge", set()),
        )
        for kind, expected_hidden in cases:
            with self.subTest(kind=kind):
                sheet = ET.Element(f"{NS_MAIN}worksheet")
                data = ET.SubElement(sheet, f"{NS_MAIN}sheetData")
                for number in range(1, 134):
                    ET.SubElement(data, f"{NS_MAIN}row", {
                        "r": str(number), "ht": "17", "customHeight": "1",
                    })
                if kind == "value":
                    quote.set_ooxml_cell(sheet, 115, 2, "Keep this text")
                elif kind == "zero":
                    quote.set_ooxml_cell(sheet, 116, 2, 0)
                elif kind == "formula":
                    row = next(row for row in data if row.attrib["r"] == "116")
                    cell = ET.SubElement(row, f"{NS_MAIN}c", {"r": "B116", "t": "str"})
                    ET.SubElement(cell, f"{NS_MAIN}f").text = 'IF(1=1,"",0)'
                    ET.SubElement(cell, f"{NS_MAIN}v")
                elif kind == "vertical_merge":
                    quote.set_ooxml_cell(sheet, 113, 2, "Keep the complete merged area")
                    quote.ensure_merge_ref(sheet, "B113:B116")
                quote.hide_empty_continuation_guard_rows(sheet, 133)
                rows = {int(row.attrib["r"]): row for row in data}
                self.assertEqual(
                    {number for number, row in rows.items() if row.attrib.get("hidden") == "1"},
                    expected_hidden,
                )
                self.assertTrue(all(row.attrib["ht"] == "17" for row in rows.values()))
                self.assertTrue(all(row.attrib["customHeight"] == "1" for row in rows.values()))

    def test_regular_carlito_font_name_accepts_exact_regular_aliases(self):
        for name in ("Carlito", "Carlito-Regular"):
            with self.subTest(name=name):
                self.assertTrue(is_regular_carlito_font_name(name))

    def test_regular_carlito_font_name_rejects_other_faces_and_substrings(self):
        for name in (
            "Carlito-Bold", "Carlito-Italic", "Carlito-BoldItalic",
            "Arial", "LiberationSans", "NotCarlito", "NotCarlito-Regular",
            "Carlito-Regular-Extra", "Carlito Regular", "Carlito-Regular ",
            "carlito", "", None,
        ):
            with self.subTest(name=name):
                self.assertFalse(is_regular_carlito_font_name(name))

    def test_real_libreoffice_optional_text_pagination_proof(self):
        running_in_ci = os.environ.get("CI", "").lower() in {"1", "true", "yes"}
        executables = quote.libreoffice_candidates()
        if not executables:
            message = "LibreOffice is unavailable locally; hosted CI must run the optional-text pagination proof."
            if running_in_ci:
                self.fail(message)
            self.skipTest(message)
        if shutil.which("fc-match") is None:
            message = "fontconfig fc-match is unavailable; hosted CI must prove Carlito font readiness."
            if running_in_ci:
                self.fail(message)
            self.skipTest(message)

        for family in ("Arial", "Calibri"):
            result = subprocess.run(
                ["fc-match", "-f", "%{family}\\n", family],
                capture_output=True,
                text=True,
                check=False,
                timeout=10,
            )
            self.assertEqual(result.returncode, 0, family)
            self.assertTrue(result.stdout.strip(), family)

        import pypdfium2 as pdfium

        brief, lines = long_optional_text_pagination_case()
        paragraphs = brief["payment_terms"] + brief["standard_notes"]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            first_output = root / "first"
            repeat_output = root / "repeat"
            first_output.mkdir()
            repeat_output.mkdir()
            xlsx_path = root / "quotation.xlsx"
            first_pdf = first_output / "quotation.pdf"
            repeat_pdf = repeat_output / "quotation.pdf"
            quote.write_quote_layout_xlsx(KONCEPT_LAYOUT, xlsx_path, brief, lines)
            with zipfile.ZipFile(xlsx_path) as zf:
                sheet = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
                workbook = ET.fromstring(zf.read("xl/workbook.xml"))
            with zipfile.ZipFile(KONCEPT_LAYOUT) as template_archive:
                template_sheet = ET.fromstring(template_archive.read("xl/worksheets/sheet1.xml"))
            right_margin_inches = float(template_sheet.find(f"{NS_MAIN}pageMargins").attrib["right"])
            breaks = row_break_ids(sheet)
            planned_pages = len(breaks) + 1
            self.assertEqual(breaks, [55, 116])
            self.assertEqual(planned_pages, 3)
            self.assertTrue(no_trailing_blank_print_page(sheet, workbook))

            self.assertEqual(quote.libreoffice_pdf_export(xlsx_path, first_pdf), "libreoffice_exported")
            self.assertEqual(quote.libreoffice_pdf_export(xlsx_path, repeat_pdf), "libreoffice_exported")
            for pdf_path in (first_pdf, repeat_pdf):
                self.assertTrue(pdf_path.exists())
                self.assertGreater(pdf_path.stat().st_size, 100)
                self.assertTrue(pdf_path.read_bytes().startswith(b"%PDF-"))

            right_print_edge = None

            def render_pdf(pdf_path):
                document = pdfium.PdfDocument(str(pdf_path))
                try:
                    pages = []
                    for page in document:
                        page_size = page.get_size()
                        textpage = page.get_textpage()
                        raw_text = textpage.get_text_range() or ""
                        normalized_text = re.sub(r"\s+", " ", raw_text).strip()
                        image = page.render(scale=2.0).to_pil().convert("RGB")
                        logo_bbox = synthetic_logo_bbox(image)
                        page_phrases = {}
                        for phrase in paragraphs:
                            normalized_phrase = re.sub(r"\s+", " ", phrase).strip()
                            if normalized_phrase in normalized_text:
                                page_phrases[phrase] = normalized_pdf_phrase_bbox(textpage, phrase)
                        pages.append({
                            "size": page_size,
                            "text": normalized_text,
                            "image": image,
                            "logo_bbox": logo_bbox,
                            "phrases": page_phrases,
                            "normal_font_names": pdf_phrase_font_names(textpage, "Boundary component 01")
                            if "Boundary component 01" in normalized_text else [],
                            "bold_font_names": pdf_phrase_font_names(textpage, "Quantity")
                            if "Quantity" in normalized_text else [],
                            "rich_bold_font_names": pdf_phrase_font_names(textpage, "50% deposit")
                            if "50% deposit" in normalized_text else [],
                        })
                    return pages
                finally:
                    document.close()

            first_pages = render_pdf(first_pdf)
            repeat_pages = render_pdf(repeat_pdf)
            self.assertEqual(len(first_pages), planned_pages)
            self.assertEqual(len(repeat_pages), planned_pages)
            self.assertTrue(all(page["logo_bbox"] is not None for page in first_pages))

            note_pages = set()
            rightmost_optional_text = 0.0
            note_logo_overlaps = 0
            for phrase in paragraphs:
                matches = [
                    (page_index, page_data, page_data["phrases"][phrase])
                    for page_index, page_data in enumerate(first_pages)
                    if phrase in page_data["phrases"]
                ]
                self.assertEqual(len(matches), 1, phrase)
                page_index, page_data, bbox = matches[0]
                note_pages.add(page_index)
                page_width = page_data["size"][0]
                right_print_edge = page_width - right_margin_inches * 72
                self.assertLessEqual(bbox[2], right_print_edge - 1.0, phrase)
                rightmost_optional_text = max(rightmost_optional_text, bbox[2])
                pixel_bbox = pdf_bbox_to_pixels(bbox, page_data["size"], 2.0)
                logo_bbox = page_data["logo_bbox"]
                overlaps = not (
                    pixel_bbox[2] <= logo_bbox[0]
                    or pixel_bbox[0] >= logo_bbox[2]
                    or pixel_bbox[3] <= logo_bbox[1]
                    or pixel_bbox[1] >= logo_bbox[3]
                )
                if overlaps:
                    note_logo_overlaps += 1
                self.assertFalse(overlaps, phrase)

            self.assertEqual(note_logo_overlaps, 0)
            self.assertTrue(note_pages)
            first_logo_bbox = first_pages[0]["logo_bbox"]
            first_logo_size = (
                first_logo_bbox[2] - first_logo_bbox[0],
                first_logo_bbox[3] - first_logo_bbox[1],
            )
            for page_index in note_pages:
                logo_bbox = first_pages[page_index]["logo_bbox"]
                logo_width = logo_bbox[2] - logo_bbox[0]
                logo_height = logo_bbox[3] - logo_bbox[1]
                self.assertGreater(logo_width, 20)
                self.assertGreater(logo_height, 5)
                self.assertAlmostEqual(logo_width, first_logo_size[0], delta=1)
                self.assertAlmostEqual(logo_height, first_logo_size[1], delta=1)

            acceptance_and_signatures = (
                brief["acceptance"]["company_name"],
                brief["acceptance"]["text"],
                brief["acceptance"]["person_label"],
                brief["acceptance"]["stamp_label"],
                brief["acceptance"]["date_label"],
                brief["signature"]["company_signatory"],
                brief["signature"]["company_title"],
                brief["signature"]["company_date_label"],
            )
            all_pdf_text = " ".join(page["text"] for page in first_pages)
            final_page_text = first_pages[-1]["text"]
            for expected in acceptance_and_signatures:
                self.assertIn(re.sub(r"\s+", " ", expected).strip(), all_pdf_text)
                self.assertIn(re.sub(r"\s+", " ", expected).strip(), final_page_text)

            quote_line_text = [line.description for line in lines]
            notes_only_pages = [
                page_index
                for page_index, page_data in enumerate(first_pages)
                if any(note in page_data["phrases"] for note in brief["standard_notes"])
                and not any(
                    re.sub(r"\s+", " ", expected).strip() in page_data["text"]
                    for expected in acceptance_and_signatures
                )
                and not any(
                    re.sub(r"\s+", " ", phrase).strip() in page_data["text"]
                    for phrase in quote_line_text
                )
            ]
            self.assertEqual(notes_only_pages, [])
            continuation_body_phrases = paragraphs + quote_line_text + list(acceptance_and_signatures)
            for page_index, page_data in enumerate(first_pages[1:], start=2):
                self.assertTrue(
                    any(
                        re.sub(r"\s+", " ", phrase).strip() in page_data["text"]
                        for phrase in continuation_body_phrases
                    ),
                    f"continuation page {page_index} contains only its repeated header/logo",
                )

            normal_fonts = {
                name
                for page_data in first_pages
                for name in page_data["normal_font_names"]
            }
            bold_fonts = {
                name
                for page_data in first_pages
                for name in page_data["bold_font_names"]
            }
            rich_bold_fonts = {
                name
                for page_data in first_pages
                for name in page_data["rich_bold_font_names"]
            }
            self.assertTrue(any(is_regular_carlito_font_name(name) for name in normal_fonts), normal_fonts)
            self.assertIn("Carlito-Bold", bold_fonts)
            self.assertTrue(any("Bold" in name for name in rich_bold_fonts), rich_bold_fonts)

            first_signature = [
                (page["size"], hashlib.sha256(page["image"].tobytes()).hexdigest())
                for page in first_pages
            ]
            repeat_signature = [
                (page["size"], hashlib.sha256(page["image"].tobytes()).hexdigest())
                for page in repeat_pages
            ]
            self.assertEqual(first_signature, repeat_signature)
            print(
                "SQAG optional-text pagination proof: "
                + json.dumps(
                    {
                        "planned_pages": planned_pages,
                        "actual_pdf_pages": len(first_pages),
                        "unplanned_notes_only_pages": len(notes_only_pages),
                        "pages_with_full_logo": sum(page["logo_bbox"] is not None for page in first_pages),
                        "terms_complete": len(brief["payment_terms"]),
                        "notes_complete": len(brief["standard_notes"]),
                        "note_logo_overlaps": note_logo_overlaps,
                        "rightmost_optional_text_pt": round(rightmost_optional_text, 2),
                        "right_print_edge_pt": round(right_print_edge, 2),
                        "acceptance_and_signatures_complete": True,
                        "fonts": sorted(normal_fonts | bold_fonts | rich_bold_fonts),
                        "repeat_render_equivalent": True,
                    },
                    sort_keys=True,
                )
            )

    def test_real_libreoffice_54_row_optional_text_pagination_proof(self):
        running_in_ci = os.environ.get("CI", "").lower() in {"1", "true", "yes"}
        executables = quote.libreoffice_candidates()
        if not executables:
            message = "LibreOffice is unavailable locally; hosted CI must run the 54-row optional-text proof."
            if running_in_ci:
                self.fail(message)
            self.skipTest(message)
        if shutil.which("fc-match") is None:
            message = "fontconfig fc-match is unavailable; hosted CI must prove Carlito font readiness."
            if running_in_ci:
                self.fail(message)
            self.skipTest(message)

        import pypdfium2 as pdfium

        brief, lines, expected_text, row_texts = optional_text_capacity_case("standard_notes", 54)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            xlsx_path = root / "quotation.xlsx"
            first_pdf = root / "first.pdf"
            repeat_pdf = root / "repeat.pdf"
            quote.write_quote_layout_xlsx(KONCEPT_LAYOUT, xlsx_path, brief, lines)
            with zipfile.ZipFile(xlsx_path) as zf:
                sheet = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
                workbook = ET.fromstring(zf.read("xl/workbook.xml"))
            with zipfile.ZipFile(KONCEPT_LAYOUT) as template_archive:
                template_sheet = ET.fromstring(template_archive.read("xl/worksheets/sheet1.xml"))

            breaks = row_break_ids(sheet)
            planned_pages = len(breaks) + 1
            self.assertEqual(breaks, [55, 116])
            self.assertEqual(planned_pages, 3)
            self.assertTrue(no_trailing_blank_print_page(sheet, workbook))
            acceptance_row = quote.parse_cell_ref(find_acceptance_sequence_ref(sheet, brief["acceptance"]["text"]))[0]
            entry_rows = [
                row_number
                for row_number in range(61, acceptance_row)
                if cell_value(sheet, f"B{row_number}")
            ]
            self.assertEqual(len(entry_rows), 54)
            self.assertEqual(entry_rows[0], 61)
            self.assertEqual("".join(cell_value(sheet, f"B{row}") for row in entry_rows), expected_text)

            right_margin_inches = float(template_sheet.find(f"{NS_MAIN}pageMargins").attrib["right"])
            self.assertEqual(quote.libreoffice_pdf_export(xlsx_path, first_pdf), "libreoffice_exported")
            self.assertEqual(quote.libreoffice_pdf_export(xlsx_path, repeat_pdf), "libreoffice_exported")
            for pdf_path in (first_pdf, repeat_pdf):
                self.assertTrue(pdf_path.exists())
                self.assertGreater(pdf_path.stat().st_size, 100)
                self.assertTrue(pdf_path.read_bytes().startswith(b"%PDF-"))

            def render_pdf(pdf_path):
                document = pdfium.PdfDocument(str(pdf_path))
                try:
                    pages = []
                    for page in document:
                        page_size = page.get_size()
                        textpage = page.get_textpage()
                        raw_text = textpage.get_text_range() or ""
                        normalized_text = re.sub(r"\s+", " ", raw_text).strip()
                        image = page.render(scale=2.0).to_pil().convert("RGB")
                        phrases = {}
                        for phrase in row_texts:
                            try:
                                phrases[phrase] = normalized_pdf_phrase_bbox(textpage, phrase)
                            except AssertionError:
                                continue
                        pages.append({
                            "size": page_size,
                            "text": normalized_text,
                            "image": image,
                            "logo_bbox": synthetic_logo_bbox(image),
                            "phrases": phrases,
                        })
                    return pages
                finally:
                    document.close()

            first_pages = render_pdf(first_pdf)
            repeat_pages = render_pdf(repeat_pdf)
            self.assertEqual(len(first_pages), planned_pages)
            self.assertEqual(len(repeat_pages), planned_pages)
            self.assertTrue(all(page["logo_bbox"] is not None for page in first_pages))
            first_logo_bbox = first_pages[0]["logo_bbox"]
            first_logo_size = (
                first_logo_bbox[2] - first_logo_bbox[0],
                first_logo_bbox[3] - first_logo_bbox[1],
            )
            for page_index, page in enumerate(first_pages):
                logo_bbox = page["logo_bbox"]
                self.assertAlmostEqual(logo_bbox[2] - logo_bbox[0], first_logo_size[0], delta=1)
                self.assertAlmostEqual(logo_bbox[3] - logo_bbox[1], first_logo_size[1], delta=1)
                if page_index > 0:
                    self.assertTrue(page["text"], f"page {page_index + 1} is blank/logo-only")

            page_matches = {}
            note_logo_overlaps = 0
            rightmost_optional_text = 0.0
            for phrase in row_texts:
                matches = [
                    (page_index, page, page["phrases"][phrase])
                    for page_index, page in enumerate(first_pages)
                    if phrase in page["phrases"]
                ]
                self.assertEqual(len(matches), 1, phrase)
                page_index, page, bbox = matches[0]
                page_matches[phrase] = page_index
                right_print_edge = page["size"][0] - right_margin_inches * 72
                self.assertLessEqual(bbox[2], right_print_edge - 1.0, phrase)
                rightmost_optional_text = max(rightmost_optional_text, bbox[2])
                pixel_bbox = pdf_bbox_to_pixels(bbox, page["size"], 2.0)
                logo_bbox = page["logo_bbox"]
                overlaps = not (
                    pixel_bbox[2] <= logo_bbox[0]
                    or pixel_bbox[0] >= logo_bbox[2]
                    or pixel_bbox[3] <= logo_bbox[1]
                    or pixel_bbox[1] >= logo_bbox[3]
                )
                self.assertFalse(overlaps, phrase)
                note_logo_overlaps += int(overlaps)

            self.assertEqual(note_logo_overlaps, 0)
            self.assertTrue(any(page_matches[phrase] == 1 for phrase in row_texts))
            self.assertTrue(any(page_matches[phrase] == 2 for phrase in row_texts))
            self.assertIn(row_texts[0], first_pages[1]["phrases"])

            acceptance_and_signatures = (
                brief["acceptance"]["company_name"],
                brief["acceptance"]["text"],
                brief["acceptance"]["person_label"],
                brief["acceptance"]["stamp_label"],
                brief["acceptance"]["date_label"],
                brief["signature"]["company_signatory"],
                brief["signature"]["company_title"],
                brief["signature"]["company_date_label"],
            )
            for expected in acceptance_and_signatures:
                normalized = re.sub(r"\s+", " ", expected).strip()
                self.assertIn(normalized, first_pages[-1]["text"])

            first_signature = [
                (page["size"], hashlib.sha256(page["image"].tobytes()).hexdigest())
                for page in first_pages
            ]
            repeat_signature = [
                (page["size"], hashlib.sha256(page["image"].tobytes()).hexdigest())
                for page in repeat_pages
            ]
            self.assertEqual(first_signature, repeat_signature)
            print(
                "SQAG 54-row optional-text render proof: "
                + json.dumps(
                    {
                        "planned_pages": planned_pages,
                        "actual_pdf_pages": len(first_pages),
                        "page_2_contains_optional_text": any(page_matches[phrase] == 1 for phrase in row_texts),
                        "optional_entry_complete": len(page_matches) == 54,
                        "skipped_usable_continuation_page": False,
                        "blank_logo_only_pages": 0,
                        "note_logo_overlaps": note_logo_overlaps,
                        "rightmost_optional_text_pt": round(rightmost_optional_text, 2),
                        "acceptance_and_signatures_complete": True,
                        "pages_with_full_logo": sum(page["logo_bbox"] is not None for page in first_pages),
                        "repeat_render_equivalent": True,
                    },
                    sort_keys=True,
                )
            )

    def test_layout_chunk_moves_to_continuation_body_below_repeated_header(self):
        start_row, moved = quote.layout_chunk_start_row(
            quote.FIRST_PRINT_PAGE_END_ROW - 3,
            quote.LayoutChunk("signature", quote.SIGNATURE_BLOCK_HEIGHT),
        )

        self.assertTrue(moved)
        self.assertEqual(start_row, quote.CONTINUATION_PAGE_START_ROW + quote.CONTINUATION_BODY_OFFSET)

    def test_signature_chunk_can_use_remaining_first_page_rows(self):
        start_row, moved = quote.layout_chunk_start_row(
            quote.FIRST_PRINT_PAGE_END_ROW - 7,
            quote.LayoutChunk("signature", quote.SIGNATURE_BLOCK_HEIGHT),
        )

        self.assertFalse(moved)
        self.assertEqual(start_row, quote.FIRST_PRINT_PAGE_END_ROW - 7)

    def test_layout_extends_quote_table_past_preserved_second_page(self):
        brief = {
            "company_identity": "Koncept Image",
            "quote_date": "2026-06-04",
            "client": {
                "name": "Sample Client",
                "attention": "Alex Tan",
            },
            "project": {
                "title": "RE: Large Generated Booth",
            },
            "line_items": [],
            "payment_terms": [],
            "signature": {
                "company_signatory": "Francies Cheng",
                "company_title": "Director",
            },
        }
        price = quote.PriceRow(1, "Generated", "generated booth component", "lot", 100, 1.09, 1, "")
        lines = [
            quote.QuoteLine(
                section=f"Generated Section {(index - 1) // 4 + 1}",
                quantity=1,
                unit="lot",
                description=f"Generated booth component {index}",
                pricing_keyword="generated booth component",
                display_price="",
                matched_price=price,
                amount=100,
                match_status="matched",
                match_candidates=[],
            )
            for index in range(1, 41)
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "quotation.xlsx"
            quote.write_quote_layout_xlsx(KONCEPT_LAYOUT, path, brief, lines)

            with zipfile.ZipFile(path) as zf:
                sheet = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
                workbook = ET.fromstring(zf.read("xl/workbook.xml"))

        last_item_ref = find_cell_ref(sheet, "Generated booth component 40")
        total_ref = find_cell_ref(sheet, "Total")
        last_item_row = quote.parse_cell_ref(last_item_ref)[0]
        total_row = quote.parse_cell_ref(total_ref)[0]

        self.assertGreater(last_item_row, 91)
        self.assertGreater(total_row, last_item_row)
        self.assertEqual(cell_value(sheet, f"F{total_row}"), "SGD")
        self.assertEqual(defined_name_text(workbook, "_xlnm.Print_Area"), f"Quotation!$A$1:$I${total_row + 19}")
        self.assertEqual(
            row_break_ids(sheet)[:2],
            [
                quote.FIRST_PRINT_PAGE_END_ROW,
                quote.CONTINUATION_PAGE_START_ROW + quote.CONTINUATION_PAGE_HEIGHT - 1,
            ],
        )
        self.assertTrue(no_trailing_blank_print_page(sheet, workbook))

    def test_layout_uses_manual_continuation_pages_with_table_headers_only(self):
        brief = {
            "company_identity": "Koncept Image",
            "quote_date": "2026-06-04",
            "client": {
                "name": "Sample Client",
                "attention": "Alex Tan",
            },
            "project": {
                "title": "RE: Large Generated Booth",
            },
            "line_items": [],
            "payment_terms": [],
            "signature": {
                "company_signatory": "Francies Cheng",
                "company_title": "Director",
            },
        }
        price = quote.PriceRow(1, "Generated", "generated booth component", "lot", 100, 1.09, 1, "")
        lines = [
            quote.QuoteLine(
                section=f"Generated Section {(index - 1) // 4 + 1}",
                quantity=1,
                unit="lot",
                description=f"Generated booth component {index}",
                pricing_keyword="generated booth component",
                display_price="",
                matched_price=price,
                amount=100,
                match_status="matched",
                match_candidates=[],
            )
            for index in range(1, 57)
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "quotation.xlsx"
            quote.write_quote_layout_xlsx(KONCEPT_LAYOUT, path, brief, lines)

            with zipfile.ZipFile(path) as zf:
                sheet = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
                styles = ET.fromstring(zf.read("xl/styles.xml"))
                workbook = ET.fromstring(zf.read("xl/workbook.xml"))

        header_refs = find_cell_refs(sheet, "Pos.")
        title_refs = find_cell_refs(sheet, "RE: Large Generated Booth")

        continuation_header_1 = quote.CONTINUATION_PAGE_START_ROW + quote.CONTINUATION_TABLE_HEADER_OFFSET
        continuation_header_2 = quote.CONTINUATION_PAGE_START_ROW + quote.CONTINUATION_PAGE_HEIGHT + quote.CONTINUATION_TABLE_HEADER_OFFSET
        self.assertEqual(header_refs[:3], ["A20", f"A{continuation_header_1}", f"A{continuation_header_2}"])
        self.assertEqual(title_refs, ["A18"])
        self.assertEqual(
            row_break_ids(sheet)[:2],
            [
                quote.FIRST_PRINT_PAGE_END_ROW,
                quote.CONTINUATION_PAGE_START_ROW + quote.CONTINUATION_PAGE_HEIGHT - 1,
            ],
        )
        self.assertTrue(no_trailing_blank_print_page(sheet, workbook))
        for ref in ("E20", "E21", f"E{continuation_header_1}", f"E{continuation_header_1 + 1}"):
            self.assertEqual(alignment_for_style(styles, cell_style(sheet, ref)).attrib.get("horizontal"), "right")

    def test_layout_keeps_totals_together_on_one_manual_page(self):
        brief = {
            "company_identity": "Koncept Image",
            "quote_date": "2026-06-04",
            "client": {
                "name": "Sample Client",
                "attention": "Alex Tan",
            },
            "project": {
                "title": "Totals Boundary Booth",
            },
            "line_items": [],
            "payment_terms": [],
            "signature": {
                "company_signatory": "Francies Cheng",
                "company_title": "Director",
            },
        }
        price = quote.PriceRow(1, "Generated", "generated booth component", "lot", 100, 1.09, 1, "")
        lines = [
            quote.QuoteLine(
                section=f"Generated Section {(index - 1) // 4 + 1}",
                quantity=1,
                unit="lot",
                description=f"Generated booth component {index}",
                pricing_keyword="generated booth component",
                display_price="",
                matched_price=price,
                amount=100,
                match_status="matched",
                match_candidates=[],
            )
            for index in range(1, 41)
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "quotation.xlsx"
            quote.write_quote_layout_xlsx(KONCEPT_LAYOUT, path, brief, lines)

            with zipfile.ZipFile(path) as zf:
                sheet = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))

        total_row = quote.parse_cell_ref(find_cell_ref(sheet, "Total"))[0]
        gst_row = quote.parse_cell_ref(find_cell_ref(sheet, "GST 9%"))[0]
        grand_row = quote.parse_cell_ref(find_cell_ref(sheet, "Total including GST"))[0]

        self.assertEqual(
            {manual_print_page_for_row(total_row), manual_print_page_for_row(gst_row), manual_print_page_for_row(grand_row)},
            {manual_print_page_for_row(total_row)},
        )

    def test_layout_keeps_acceptance_signature_block_together_on_one_manual_page(self):
        brief = {
            "company_identity": "Koncept Image",
            "quote_date": "2026-06-04",
            "client": {
                "name": "Sample Client",
                "attention": "Alex Tan",
            },
            "project": {
                "title": "Signature Boundary Booth",
            },
            "line_items": [],
            "payment_terms": [],
            "acceptance": {
                "company_name": "Koncept Image Pte Ltd",
                "text": "We accept the quotation amount and the terms",
                "person_label": "Person in charge",
                "stamp_label": "Company name & stamp",
                "date_label": "Date:",
            },
            "signature": {
                "company_signatory": "Francies Cheng",
                "company_title": "Director",
                "company_date_label": "Date:",
            },
        }
        price = quote.PriceRow(1, "Generated", "generated booth component", "lot", 100, 1.09, 1, "")
        lines = [
            quote.QuoteLine(
                section=f"Generated Section {(index - 1) // 4 + 1}",
                quantity=1,
                unit="lot",
                description=f"Generated booth component {index}",
                pricing_keyword="generated booth component",
                display_price="",
                matched_price=price,
                amount=100,
                match_status="matched",
                match_candidates=[],
            )
            for index in range(1, 34)
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "quotation.xlsx"
            quote.write_quote_layout_xlsx(KONCEPT_LAYOUT, path, brief, lines)

            with zipfile.ZipFile(path) as zf:
                sheet = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
                workbook = ET.fromstring(zf.read("xl/workbook.xml"))

        acceptance_refs = [
            find_cell_ref(sheet, "Koncept Image Pte Ltd"),
            find_acceptance_sequence_ref(sheet, "We accept the quotation amount and the terms"),
            find_cell_ref(sheet, "Francies Cheng"),
            find_cell_ref(sheet, "Director"),
            find_cell_ref(sheet, "Person in charge"),
            find_cell_ref(sheet, "Company name & stamp"),
            find_cell_ref(sheet, "_____________________________"),
            find_cell_ref(sheet, "_____________________________________"),
        ]
        acceptance_rows = [quote.parse_cell_ref(ref)[0] for ref in acceptance_refs]
        acceptance_pages = {manual_print_page_for_row(row) for row in acceptance_rows}

        self.assertEqual(acceptance_pages, {manual_print_page_for_row(acceptance_rows[0])})
        if acceptance_rows[0] > quote.FIRST_PRINT_PAGE_END_ROW:
            self.assertGreaterEqual(acceptance_rows[0], quote.CONTINUATION_PAGE_START_ROW + quote.CONTINUATION_BODY_OFFSET)
        self.assertTrue(no_trailing_blank_print_page(sheet, workbook))

    def test_layout_keeps_section_header_with_first_detail_before_page_break(self):
        brief = {
            "company_identity": "Synthetic Quote Co",
            "quote_date": "2026-06-04",
            "client": {
                "name": "Sample Client",
                "attention": "Alex Tan",
            },
            "project": {
                "title": "Section Boundary Booth",
            },
            "line_items": [],
            "payment_terms": [],
            "signature": {
                "company_signatory": "Alex Tan",
                "company_title": "Director",
            },
        }
        price = quote.PriceRow(1, "Generated", "generated component", "lot", 100, 1.09, 1, "")
        lines = [
            quote.QuoteLine(
                section=f"Generated Section {(index - 1) // 4 + 1}",
                quantity=1,
                unit="lot",
                description=f"generated component {index}",
                pricing_keyword="generated component",
                display_price="",
                matched_price=price,
                amount=100,
                match_status="matched",
                match_candidates=[],
            )
            for index in range(1, 17)
        ]
        lines.extend([
            quote.QuoteLine(
                section="Logistics and Installation",
                quantity=1,
                unit="lot",
                description="Onsite installation and dismantling for complete custom booth build and rental scope.",
                pricing_keyword="",
                display_price="Included",
                matched_price=None,
                amount=0,
                match_status="included",
                match_candidates=[],
            ),
            quote.QuoteLine(
                section="Logistics and Installation",
                quantity=1,
                unit="lot",
                description="Transportation and handling for booth build materials, graphics, furniture, AV and rental items.",
                pricing_keyword="",
                display_price="Included",
                matched_price=None,
                amount=0,
                match_status="included",
                match_candidates=[],
            ),
        ])

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "quotation.xlsx"
            quote.write_quote_layout_xlsx(KONCEPT_LAYOUT, path, brief, lines)

            with zipfile.ZipFile(path) as zf:
                sheet = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))

        section_row = quote.parse_cell_ref(find_cell_ref(sheet, "Logistics and Installation"))[0]
        first_detail_row = quote.parse_cell_ref(
            find_cell_ref(sheet, "Onsite installation and dismantling for complete custom")
        )[0]

        self.assertEqual(manual_print_page_for_row(section_row), manual_print_page_for_row(first_detail_row))
        if first_detail_row > quote.FIRST_PRINT_PAGE_END_ROW:
            self.assertGreaterEqual(first_detail_row, quote.CONTINUATION_PAGE_START_ROW + quote.CONTINUATION_BODY_OFFSET)

    def test_layout_keeps_footer_signature_on_first_page_when_visible_rows_fit(self):
        brief = {
            "company_identity": "Koncept Image",
            "quote_date": "2026-06-04",
            "client": {
                "name": "Sample Client",
                "attention": "Alex Tan",
            },
            "project": {
                "title": "Footer Fit Booth",
            },
            "line_items": [],
            "terms_heading": "Terms & Conditions:",
            "payment_terms": ["70% payment upon confirmation and signing of contract."],
            "notes_heading": "Note:",
            "standard_notes": ["All designs and dimensions are subject to final site verification."],
            "acceptance": {
                "company_name": "Koncept Images Pte. Ltd.",
                "text": "We accept the quotation amount and the terms",
                "person_label": "Person in charge",
                "stamp_label": "Company name & stamp",
                "date_label": "Date:",
            },
            "signature": {
                "company_signatory": "Francies Cheng",
                "company_title": "Director",
                "company_date_label": "Date:",
            },
        }
        price = quote.PriceRow(1, "Generated", "generated booth component", "lot", 100, 1.09, 1, "")
        lines = [
            quote.QuoteLine(
                section=f"Generated Section {(index - 1) // 3 + 1}",
                quantity=1,
                unit="lot",
                description=f"Generated booth component {index}",
                pricing_keyword="generated booth component",
                display_price="",
                matched_price=price,
                amount=100,
                match_status="matched",
                match_candidates=[],
            )
            # Two rows leave the red exclusions block, terms, note and signature room on page 1.
            for index in range(1, 3)
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "quotation.xlsx"
            quote.write_quote_layout_xlsx(KONCEPT_LAYOUT, path, brief, lines)

            with zipfile.ZipFile(path) as zf:
                sheet = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
                workbook = ET.fromstring(zf.read("xl/workbook.xml"))

        acceptance_rows = [
            quote.parse_cell_ref(find_cell_ref(sheet, "Koncept Images Pte. Ltd."))[0],
            quote.parse_cell_ref(find_acceptance_sequence_ref(sheet, "We accept the quotation amount and the terms"))[0],
            quote.parse_cell_ref(find_cell_ref(sheet, "_____________________________"))[0],
            quote.parse_cell_ref(find_cell_ref(sheet, "Francies Cheng"))[0],
            quote.parse_cell_ref(find_cell_ref(sheet, "Director"))[0],
        ]

        notes_heading_row = quote.parse_cell_ref(find_cell_ref(sheet, brief["notes_heading"]))[0]
        acceptance_row = quote.parse_cell_ref(find_acceptance_sequence_ref(sheet, brief["acceptance"]["text"]))[0]
        rendered_note = " ".join(
            cell_value(sheet, f"B{row_number}")
            for row_number in range(notes_heading_row + 1, acceptance_row)
            if cell_value(sheet, f"B{row_number}")
        )
        self.assertEqual(
            re.sub(r"\s+", " ", rendered_note).strip(),
            re.sub(r"\s+", " ", brief["standard_notes"][0]).strip(),
        )
        self.assertTrue(all(row <= quote.FIRST_PRINT_PAGE_END_ROW for row in acceptance_rows))
        self.assertEqual(row_break_ids(sheet), [])
        self.assertTrue(no_trailing_blank_print_page(sheet, workbook))

    def test_layout_adds_manual_break_when_footer_extends_past_first_page(self):
        brief = {
            "company_identity": "Koncept Image",
            "quote_date": "2026-06-04",
            "client": {
                "name": "Sample Client",
                "attention": "Alex Tan",
            },
            "project": {
                "title": "Footer Boundary Booth",
            },
            "line_items": [],
            "terms_heading": "Terms & Conditions:",
            "payment_terms": [
                "70% payment upon confirmation and signing of contract.",
                "30% balance upon handover before show starts",
                "All cheques should be crossed and made payable to Koncept Images Pte. Ltd.",
            ],
            "notes_heading": "Note:",
            "standard_notes": [
                "The above contract does not include application fees to any relevant authorities and electrical connection fees.",
                "Any changes in design during the progress of work will delay completion schedule and it shall be deemed at the cost of the Client.",
                "Any changes agreed upon after the confirmation of contract or during the work in progress shall be deemed as Additional Orders.",
                "All designs and dimensions are subject to final site verification.",
                "For production purpose, quotation must be confirmed minimum 20 working days before date of event",
                "20% surcharge will be implied on the graphic cost, if the graphic files are not received latest by five working days before build up date.",
                "Design and Artwork of the graphics are not included in this contract.",
                "Cancellation of agreement is subject to 75% of the agreement amount.",
                "All deposit are non-refundable upon of cancellation of agreement.",
            ],
            "acceptance": {
                "company_name": "Koncept Images Pte. Ltd.",
                "text": "We accept the quotation amount and the terms",
                "person_label": "Person in charge",
                "stamp_label": "Company name & stamp",
                "date_label": "Date:",
            },
            "signature": {
                "company_signatory": "Francies Cheng",
                "company_title": "Director",
                "company_date_label": "Date:",
            },
        }
        price = quote.PriceRow(1, "Generated", "generated booth component", "lot", 100, 1.09, 1, "")
        lines = [
            quote.QuoteLine(
                section=f"Generated Section {(index - 1) // 3 + 1}",
                quantity=1,
                unit="lot",
                description=f"Generated booth component {index}",
                pricing_keyword="generated booth component",
                display_price="",
                matched_price=price,
                amount=100,
                match_status="matched",
                match_candidates=[],
            )
            for index in range(1, 10)
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "quotation.xlsx"
            quote.write_quote_layout_xlsx(KONCEPT_LAYOUT, path, brief, lines)

            with zipfile.ZipFile(path) as zf:
                sheet = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
                workbook = ET.fromstring(zf.read("xl/workbook.xml"))

        acceptance_rows = [
            quote.parse_cell_ref(find_cell_ref(sheet, "Koncept Images Pte. Ltd."))[0],
            quote.parse_cell_ref(find_acceptance_sequence_ref(sheet, "We accept the quotation amount and the terms"))[0],
            quote.parse_cell_ref(find_cell_ref(sheet, "_____________________________"))[0],
            quote.parse_cell_ref(find_cell_ref(sheet, "Francies Cheng"))[0],
            quote.parse_cell_ref(find_cell_ref(sheet, "Director"))[0],
        ]
        breaks = row_break_ids(sheet)

        self.assertEqual(breaks, [quote.FIRST_PRINT_PAGE_END_ROW])
        self.assertGreater(acceptance_rows[0], quote.FIRST_PRINT_PAGE_END_ROW)
        self.assertTrue(all(row > breaks[0] for row in acceptance_rows))
        self.assertTrue(no_trailing_blank_print_page(sheet, workbook))

    def test_empty_terms_and_notes_do_not_insert_default_rows(self):
        tmp, path = generate_layout_workbook()
        self.addCleanup(tmp.cleanup)

        with zipfile.ZipFile(path) as zf:
            sheet = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))

        self.assertEqual(find_cell_ref(sheet, "Terms & Conditions:"), "")
        self.assertEqual(find_cell_ref(sheet, "Note:"), "")
        self.assertEqual(find_cell_ref(sheet, "All cheques should be crossed and made payable to Koncept Image Pte Ltd"), "")
        self.assertEqual(
            find_cell_ref(sheet, "The above contract does not include application fees to any relevant authorities and electrical connection fees."),
            "",
        )
        self.assertEqual(cell_value(sheet, "B38"), "Koncept Image Pte Ltd")
        self.assertEqual(cell_value(sheet, "E38") + cell_value(sheet, "E39"), "We accept the quotation amount and the terms")

    def test_company_detail_drawing_preserves_template_geometry_and_top_alignment(self):
        tmp, path = generate_layout_workbook()
        self.addCleanup(tmp.cleanup)

        with zipfile.ZipFile(KONCEPT_LAYOUT) as template_zf, zipfile.ZipFile(path) as output_zf:
            template_drawing = ET.fromstring(template_zf.read("xl/drawings/drawing1.xml"))
            drawing = ET.fromstring(output_zf.read("xl/drawings/drawing1.xml"))

        text_anchor = next(
            anchor
            for anchor in drawing.findall(f"{NS_DRAWING}twoCellAnchor")
            if anchor.find(f"{NS_DRAWING}sp") is not None
        )
        template_text_anchor = next(
            anchor
            for anchor in template_drawing.findall(f"{NS_DRAWING}twoCellAnchor")
            if anchor.find(f"{NS_DRAWING}sp") is not None
        )
        body_pr = text_anchor.find(f"{NS_DRAWING}sp/{NS_DRAWING}txBody/{NS_A}bodyPr")

        self.assertEqual(
            drawing_anchor_geometry(text_anchor, "sp"),
            drawing_anchor_geometry(template_text_anchor, "sp"),
        )
        self.assertEqual(body_pr.attrib.get("anchor"), "t")

    def test_company_detail_drawing_starts_below_logo(self):
        tmp, path = generate_layout_workbook()
        self.addCleanup(tmp.cleanup)

        with zipfile.ZipFile(KONCEPT_LAYOUT) as template_zf, zipfile.ZipFile(path) as output_zf:
            template_drawing = ET.fromstring(template_zf.read("xl/drawings/drawing1.xml"))
            output_sheet_xml = output_zf.read("xl/worksheets/sheet1.xml")
            output_drawing = ET.fromstring(output_zf.read("xl/drawings/drawing1.xml"))
            template_workbook = ET.fromstring(template_zf.read("xl/workbook.xml"))
            output_workbook = ET.fromstring(output_zf.read("xl/workbook.xml"))
            media_names = set(output_zf.namelist())
            logo_dimensions = quote.image_dimensions(output_zf.read("xl/media/header_logo.png"), "image/png")

        template_text_anchor = next(
            anchor for anchor in template_drawing.findall(f"{NS_DRAWING}twoCellAnchor")
            if anchor.find(f"{NS_DRAWING}sp") is not None
        )
        text_anchor = next(anchor for anchor in output_drawing.findall(f"{NS_DRAWING}twoCellAnchor") if anchor.find(f"{NS_DRAWING}sp") is not None)
        logo_anchor = next(anchor for anchor in output_drawing.findall(f"{NS_DRAWING}twoCellAnchor") if anchor.find(f"{NS_DRAWING}pic") is not None)

        self.assertEqual(
            drawing_anchor_geometry(text_anchor, "sp"),
            drawing_anchor_geometry(template_text_anchor, "sp"),
        )
        # Right-side text belongs to page 1; later logos are explicit drawings.
        self.assertFalse(defined_name_text(output_workbook, "_xlnm.Print_Titles"))

        text_from_row = int(text_anchor.find(f"{NS_DRAWING}from/{NS_DRAWING}row").text)
        logo_to_row = int(logo_anchor.find(f"{NS_DRAWING}to/{NS_DRAWING}row").text)
        logo_ext = logo_anchor.find(f"{NS_DRAWING}pic/{NS_DRAWING}spPr/{NS_A}xfrm/{NS_A}ext")
        logo_off = logo_anchor.find(f"{NS_DRAWING}pic/{NS_DRAWING}spPr/{NS_A}xfrm/{NS_A}off")
        logo_width = int(logo_ext.attrib["cx"])
        logo_height = int(logo_ext.attrib["cy"])
        logo_region = quote.header_logo_region_extent({"xl/worksheets/sheet1.xml": output_sheet_xml})
        expected_logo_extent = quote.fitted_header_logo_extent(logo_dimensions, logo_region)

        self.assertGreater(text_from_row, logo_to_row)
        for tag, value in quote.HEADER_LOGO_ANCHOR_FROM.items():
            self.assertEqual(logo_anchor.find(f"{NS_DRAWING}from/{NS_DRAWING}{tag}").text, value)
        for tag, value in quote.header_logo_anchor_to_values(
            expected_logo_extent,
            quote.header_logo_row_height_emu({"xl/worksheets/sheet1.xml": output_sheet_xml}),
        ).items():
            self.assertEqual(logo_anchor.find(f"{NS_DRAWING}to/{NS_DRAWING}{tag}").text, value)
        self.assertEqual(logo_off.attrib, {"x": str(quote.HEADER_LOGO_OFFSET_X_EMU), "y": str(quote.HEADER_LOGO_OFFSET_Y_EMU)})
        self.assertEqual((logo_width, logo_height), expected_logo_extent)
        self.assertAlmostEqual(logo_width / logo_height, 1.0, places=2)
        self.assertLessEqual(logo_width, quote.HEADER_LOGO_MAX_WIDTH_EMU)
        self.assertLessEqual(logo_height, quote.HEADER_LOGO_MAX_HEIGHT_EMU)

        paragraphs = [
            "".join(text_node.text or "" for text_node in paragraph.findall(f".//{NS_A}t"))
            for paragraph in text_anchor.findall(f"{NS_DRAWING}sp/{NS_DRAWING}txBody/{NS_A}p")
        ]
        self.assertEqual(
            paragraphs,
            [
                "Koncept Image Pte Limited",
                "61 Kaki Bukit Ave 1",
                "",
                "Project No: KI-TEST-001",
            ],
        )
        project_index = paragraphs.index("Project No: KI-TEST-001")
        self.assertIn("xl/media/header_logo.png", media_names)
        self.assertEqual(paragraphs[project_index - 1], "")
        self.assertFalse(any(current == "" and following == "" for current, following in zip(paragraphs, paragraphs[1:])))
        source_ppr = template_text_anchor.find(f"{NS_DRAWING}sp/{NS_DRAWING}txBody/{NS_A}p/{NS_A}pPr")
        output_pprs = text_anchor.findall(f"{NS_DRAWING}sp/{NS_DRAWING}txBody/{NS_A}p/{NS_A}pPr")
        self.assertTrue(output_pprs)
        self.assertTrue(all(ppr.attrib == source_ppr.attrib for ppr in output_pprs))

        run_sizes = [
            int(run_props.attrib["sz"])
            for run_props in text_anchor.findall(f".//{NS_A}rPr")
            if "sz" in run_props.attrib
        ]
        self.assertTrue(run_sizes)
        self.assertEqual(min(run_sizes), 900)
        self.assertEqual(max(run_sizes), 900)
        self.assertIn("xl/media/header_logo.png", media_names)

    def test_table_headers_bold_and_quantity_centered(self):
        tmp, path = generate_layout_workbook()
        self.addCleanup(tmp.cleanup)

        with zipfile.ZipFile(path) as zf:
            sheet = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
            styles = ET.fromstring(zf.read("xl/styles.xml"))

        for ref in ("A20", "B20", "C20", "E20"):
            self.assertIsNotNone(font_for_style(styles, cell_style(sheet, ref)).find(f"{NS_MAIN}b"))
        self.assertEqual(alignment_for_style(styles, cell_style(sheet, "B20")).attrib.get("horizontal"), "center")
        self.assertEqual(alignment_for_style(styles, cell_style(sheet, "E20")).attrib.get("horizontal"), "right")
        self.assertEqual(alignment_for_style(styles, cell_style(sheet, "E21")).attrib.get("horizontal"), "right")
        self.assertEqual(alignment_for_style(styles, cell_style(sheet, "B24")).attrib.get("horizontal"), "center")

    def test_client_address_rows_are_left_aligned(self):
        tmp, path = generate_layout_workbook()
        self.addCleanup(tmp.cleanup)

        with zipfile.ZipFile(path) as zf:
            sheet = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
            styles = ET.fromstring(zf.read("xl/styles.xml"))

        self.assertEqual(cell_value(sheet, "A7"), "10 Sample Street")
        self.assertEqual(cell_value(sheet, "A8"), "#02-03 Sample Building")
        self.assertEqual(alignment_for_style(styles, cell_style(sheet, "A7")).attrib.get("horizontal"), "left")
        self.assertEqual(alignment_for_style(styles, cell_style(sheet, "A8")).attrib.get("horizontal"), "left")
        for ref in ("A6", "A7", "A8"):
            font = font_for_style(styles, cell_style(sheet, ref))
            self.assertEqual(font_name(font), "Calibri", ref)
            self.assertEqual(font_size(font), "13", ref)
            for text, run_font_name, run_font_size in cell_inline_run_fonts(sheet, ref):
                if text:
                    self.assertEqual(run_font_name, "", ref)
                    self.assertEqual(run_font_size, "", ref)

    def test_attention_contact_name_and_title_are_split_from_label(self):
        tmp, path = generate_layout_workbook({
            "client": {
                "name": "Sample Client",
                "attention": "Melissa Ong",
                "title": "Senior Event Producer",
                "address": ["10 Sample Street", "#02-03 Sample Building"],
            },
        })
        self.addCleanup(tmp.cleanup)

        with zipfile.ZipFile(path) as zf:
            sheet = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
            styles = ET.fromstring(zf.read("xl/styles.xml"))

        self.assertEqual(cell_value(sheet, "A11"), "Attention:")
        self.assertEqual(cell_value(sheet, "B12"), "Melissa Ong")
        self.assertEqual(cell_value(sheet, "B13"), "Senior Event Producer")
        self.assertEqual(cell_value(sheet, "A12"), "")
        self.assertEqual(cell_value(sheet, "A14"), "")
        self.assertEqual(cell_value(sheet, "A15"), "")
        self.assertEqual(cell_value(sheet, "A16"), str(quote.excel_date_serial("2026-06-04")))
        self.assertEqual(cell_inline_runs(sheet, "A11"), [("Attention:", True, False, False)])
        self.assertEqual(cell_inline_runs(sheet, "B12"), [("Melissa Ong", True, False, False)])
        self.assertEqual(cell_inline_runs(sheet, "B13"), [("Senior Event Producer", False, False, False)])
        for ref in ("A11", "B12", "B13"):
            font = font_for_style(styles, cell_style(sheet, ref))
            self.assertEqual(font_name(font), "Calibri", ref)
            self.assertEqual(font_size(font), "13", ref)
            for text, run_font_name, run_font_size in cell_inline_run_fonts(sheet, ref):
                if text:
                    self.assertEqual(run_font_name, "", ref)
                    self.assertEqual(run_font_size, "", ref)

    def test_quote_date_cell_uses_customer_facing_date_format(self):
        tmp, path = generate_layout_workbook()
        self.addCleanup(tmp.cleanup)

        with zipfile.ZipFile(path) as zf:
            sheet = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
            styles = ET.fromstring(zf.read("xl/styles.xml"))

        self.assertEqual(cell_value(sheet, "A16"), str(quote.excel_date_serial("2026-06-04")))
        self.assertEqual(num_fmt_code_for_style(styles, cell_style(sheet, "A16")).replace("\\ ", " "), "dd mmmm yyyy")

    def test_price_cells_use_thousands_separator_number_format(self):
        tmp, path = generate_layout_workbook()
        self.addCleanup(tmp.cleanup)

        with zipfile.ZipFile(path) as zf:
            sheet = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
            styles = ET.fromstring(zf.read("xl/styles.xml"))

        line_font = font_for_style(styles, cell_style(sheet, "E24"))
        self.assertEqual(num_fmt_for_style(styles, cell_style(sheet, "E24")), "4")
        self.assertIsNone(line_font.find(f"{NS_MAIN}b"))
        self.assertIsNone(line_font.find(f"{NS_MAIN}i"))
        self.assertNotEqual(font_color(line_font).get("rgb"), "FFFF0000")

        for ref in ("E27", "E28", "E29"):
            font = font_for_style(styles, cell_style(sheet, ref))
            self.assertEqual(num_fmt_for_style(styles, cell_style(sheet, ref)), "4")
            self.assertIsNotNone(font.find(f"{NS_MAIN}b"))
            self.assertIsNone(font.find(f"{NS_MAIN}i"))
            self.assertNotEqual(font_color(font).get("rgb"), "FFFF0000")

    def test_notes_are_plain_numbered_and_acceptance_text_stays_out_of_notes(self):
        explicit_notes = ["First explicit note", "Second explicit note"]
        tmp, path = generate_layout_workbook({
            "notes_heading": "Note : ",
            "standard_notes": explicit_notes,
        })
        self.addCleanup(tmp.cleanup)

        with zipfile.ZipFile(path) as zf:
            sheet = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
            styles = ET.fromstring(zf.read("xl/styles.xml"))

        self.assertEqual(cell_value(sheet, "A38"), "1.00")
        self.assertEqual(cell_value(sheet, "A39"), "2.00")
        self.assertEqual(cell_value(sheet, "B38"), explicit_notes[0])
        self.assertIsNone(font_for_style(styles, cell_style(sheet, "A38")).find(f"{NS_MAIN}i"))
        self.assertIsNone(font_for_style(styles, cell_style(sheet, "A39")).find(f"{NS_MAIN}i"))
        self.assertEqual(cell_value(sheet, "E40"), "")
        self.assertEqual(cell_value(sheet, "E42") + cell_value(sheet, "E43"), "We accept the quotation amount and the terms")

    def test_brief_can_override_terms_notes_and_company_text(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "quotation.xlsx"
        brief = {
            "company_identity": "Other Company",
            "quote_date": "2026-06-04",
            "project_number": "OC-001",
            "client": {"name": "Sample Client", "attention": "Alex Tan"},
            "project": {"title": "Sample Project"},
            "line_items": [],
            "payment_terms": [
                "50% deposit",
                "50% before handover",
                "Warranty excluded",
                "All cheques should be crossed and made payable to Other Company Pte Ltd",
            ],
            "terms_heading": "Commercial Terms",
            "cheque_payee": "Other Company Pte Ltd",
            "notes_heading": "Editable Notes",
            "standard_notes": ["First editable note", "Second editable note"],
            "company": {
                "name": "Other Company Pte Ltd",
                "header_lines": ["Other Company Pte Ltd", "Dynamic address line", "", "Dynamic bank line"],
                "logo_data_url": "data:image/png;base64,iVBORw0KGgo=",
            },
            "acceptance": {
                "company_name": "Other Company Pte Ltd",
                "text": "Accepted by customer",
                "person_label": "Authorised signer",
                "stamp_label": "Customer stamp",
                "date_label": "Signed date:",
            },
            "signature": {
                "company_signatory": "Morgan Lee",
                "company_title": "Sales Lead",
                "company_date_label": "Company signed date:",
            },
        }
        price = quote.PriceRow(1, "Floor", "m2 needle punch carpet in colour", "sqm", 7, 1.09, 1.5, "")
        line = quote.QuoteLine("Floor", 1, "sqm", "Needle punch carpet", "needle punch carpet in colour", "", price, 10.5, "matched", [])

        quote.write_quote_layout_xlsx(KONCEPT_LAYOUT, path, brief, [line])

        with zipfile.ZipFile(path) as zf:
            sheet = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
            styles = ET.fromstring(zf.read("xl/styles.xml"))
            drawing = ET.fromstring(zf.read("xl/drawings/drawing1.xml"))
            drawing_rels = zf.read("xl/drawings/_rels/drawing1.xml.rels").decode("utf-8")
            media_names = set(zf.namelist())

        self.assertEqual(find_cell_ref(sheet, "Commercial Terms"), "A37")
        self.assertEqual(find_cell_ref(sheet, "50% deposit"), "B38")
        self.assertEqual(find_cell_ref(sheet, "Warranty excluded"), "B40")
        notes_heading_row = quote.parse_cell_ref(find_cell_ref(sheet, "Editable Notes"))[0]
        cheque_start_row = next(
            quote.parse_cell_ref(cell_node.attrib["r"])[0]
            for cell_node in sheet.iter(f"{NS_MAIN}c")
            if cell_node.attrib.get("r", "").startswith("B")
            and cell_value(sheet, cell_node.attrib["r"]).startswith("All cheques")
        )
        cheque_text = " ".join(
            cell_value(sheet, f"B{row_number}")
            for row_number in range(cheque_start_row, notes_heading_row)
        )
        self.assertEqual(
            re.sub(r"\s+", " ", cheque_text).strip(),
            "All cheques should be crossed and made payable to Other Company Pte Ltd",
        )
        self.assertTrue(find_cell_ref(sheet, "Editable Notes").startswith("A"))
        self.assertTrue(find_cell_ref(sheet, "First editable note").startswith("B"))
        self.assertTrue(find_cell_ref(sheet, "Second editable note").startswith("B"))
        normalized_cheque_text = re.sub(r"\s+", " ", cheque_text).strip()
        self.assertIn("Other Company Pte Ltd", normalized_cheque_text)
        self.assertTrue(find_cell_ref(sheet, "Accepted by customer").startswith("E"))
        self.assertTrue(find_cell_ref(sheet, "Authorised signer").startswith("E"))
        self.assertTrue(find_cell_ref(sheet, "Customer stamp").startswith("E"))
        self.assertTrue(find_cell_ref(sheet, "Company signed date:").startswith("B"))
        self.assertTrue(find_cell_ref(sheet, "Signed date:").startswith("E"))
        for expected_text in (
            "Commercial Terms",
            "50% deposit",
            "Editable Notes",
            "First editable note",
            "Other Company Pte Ltd",
            "Accepted by customer",
            "Morgan Lee",
            "Sales Lead",
            "Authorised signer",
            "Customer stamp",
            "Company signed date:",
            "Signed date:",
        ):
            ref = find_cell_ref(sheet, expected_text)
            if not ref and expected_text == "Other Company Pte Ltd":
                ref = next(
                    cell_node.attrib["r"]
                    for cell_node in sheet.iter(f"{NS_MAIN}c")
                    if cell_node.attrib.get("r", "").startswith("B")
                    and expected_text in re.sub(r"\s+", " ", cell_value(sheet, cell_node.attrib["r"]))
                )
            self.assertTrue(ref, f"Missing generated cell for {expected_text!r}")
            font = font_for_style(styles, cell_style(sheet, ref))
            self.assertEqual(font_name(font), "Calibri", expected_text)
            self.assertEqual(font_size(font), "10", expected_text)
            for text, run_font_name, run_font_size in cell_inline_run_fonts(sheet, ref):
                if text:
                    optional_style = cell_style(sheet, ref) in {
                        cell_style(sheet, find_cell_ref(sheet, "Commercial Terms")),
                        cell_style(sheet, find_cell_ref(sheet, "50% deposit")),
                        cell_style(sheet, find_cell_ref(sheet, "Accepted by customer")),
                        cell_style(sheet, find_cell_ref(sheet, "Authorised signer")),
                    }
                    self.assertEqual(run_font_name, font_name(font) if optional_style else "", expected_text)
                    self.assertEqual(run_font_size, font_size(font) if optional_style else "", expected_text)

        paragraphs = [
            "".join(text_node.text or "" for text_node in paragraph.findall(f".//{NS_A}t"))
            for paragraph in drawing.findall(f".//{NS_A}p")
        ]
        self.assertIn("Other Company Pte Ltd", paragraphs)
        self.assertIn("Dynamic address line", paragraphs)
        self.assertEqual(paragraphs[2], "")
        self.assertIn("Dynamic bank line", paragraphs)
        self.assertIn("Target=\"../media/header_logo.png\"", drawing_rels)
        self.assertIn("xl/media/header_logo.png", media_names)

    def test_payment_terms_cheque_instruction_is_not_written_twice(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "quotation.xlsx"
        cheque_instruction = "All cheques should be crossed and made payable to Other Company Pte Ltd"
        brief = {
            "company_identity": "Other Company",
            "quote_date": "2026-06-04",
            "client": {"name": "Sample Client", "attention": "Alex Tan"},
            "project": {"title": "Sample Project"},
            "line_items": [],
            "payment_terms": ["50% deposit", cheque_instruction],
            "terms_heading": "Commercial Terms",
            "cheque_payee": "Other Company Pte Ltd",
            "notes_heading": "Editable Notes",
            "standard_notes": ["First editable note"],
            "company": {"name": "Other Company Pte Ltd"},
            "rich_text": {
                "paymentTerms": (
                    "<div><strong>50%</strong> deposit</div>"
                    "<div>All cheques should be crossed and made payable to <strong>Other Company Pte Ltd</strong></div>"
                ),
            },
        }
        price = quote.PriceRow(1, "Floor", "m2 needle punch carpet in colour", "sqm", 7, 1.09, 1.5, "")
        line = quote.QuoteLine("Floor", 1, "sqm", "Needle punch carpet", "needle punch carpet in colour", "", price, 10.5, "matched", [])

        quote.write_quote_layout_xlsx(KONCEPT_LAYOUT, path, brief, [line])

        with zipfile.ZipFile(path) as zf:
            sheet = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))

        notes_heading_row = quote.parse_cell_ref(find_cell_ref(sheet, "Editable Notes"))[0]
        term_row = quote.parse_cell_ref(find_cell_ref(sheet, "2.00"))[0]
        term_rows = range(term_row, notes_heading_row)
        self.assertEqual(
            re.sub(r"\s+", " ", " ".join(cell_value(sheet, f"B{row}") for row in term_rows)).strip(),
            cheque_instruction,
        )
        rich_runs = [
            run
            for row in term_rows
            if cell_value(sheet, f"B{row}")
            for run in cell_inline_runs(sheet, f"B{row}")
        ]
        self.assertEqual("".join(text for text, _, _, _ in rich_runs), cheque_instruction)
        self.assertEqual(
            "".join(text for text, bold, _, _ in rich_runs if bold),
            "Other Company Pte Ltd",
        )
        self.assertEqual(
            re.sub(r"\s+", " ", " ".join(cell_value(sheet, f"B{row}") for row in term_rows)).count(cheque_instruction),
            1,
        )

    def test_owner_multiline_footer_preserves_numbered_items_text_and_emphasis(self):
        brief, lines = long_optional_text_pagination_case()
        continuation = "Explicit second line: caf\u00e9, fa\u00e7ade, r\u00e9sum\u00e9, \u6761\u6b3e\u4fdd\u7559 and \u0395\u03bb\u03bb\u03b7\u03bd\u03b9\u03ba\u03ac remain unchanged."
        brief["payment_terms"][0] += "\n" + continuation
        brief["rich_text"]["paymentTerms"] = brief["rich_text"]["paymentTerms"].replace("</div>","<br>"+continuation+"</div>",1)
        brief["standard_notes"][0] += "\nExplicit note continuation."
        brief["rich_text"]["standardNotes"] = brief["rich_text"]["standardNotes"].replace("</div>","<br><em>Explicit note continuation.</em></div>",1)
        for field,key in (("payment_terms","paymentTerms"),("standard_notes","standardNotes")):
            grouped = quote.brief_rich_text_items(brief,key,brief[field])
            self.assertEqual(len(grouped),len(brief[field]))
            self.assertEqual(["".join(run.text for run in item) for item in grouped],brief[field])
        with tempfile.TemporaryDirectory() as tmp:
            output=Path(tmp)/"quotation.xlsx"
            quote.write_quote_layout_xlsx(KONCEPT_LAYOUT,output,brief,lines)
            with zipfile.ZipFile(output) as z:
                sheet=ET.fromstring(z.read("xl/worksheets/sheet1.xml"));workbook=ET.fromstring(z.read("xl/workbook.xml"))
        begin=quote.parse_cell_ref(find_cell_ref(sheet,brief["terms_heading"]))[0]
        notes=quote.parse_cell_ref(find_cell_ref(sheet,brief["notes_heading"]))[0]
        finish=quote.parse_cell_ref(find_cell_ref(sheet,brief["acceptance"]["text"]))[0]
        for start,end,field in ((begin,notes,"payment_terms"),(notes,finish,"standard_notes")):
            rows=[row for row in range(start+1,end) if cell_value(sheet,f"B{row}")]
            text="".join(cell_value(sheet,f"B{row}") for row in rows)
            self.assertEqual(re.sub(r"\s+","",text),re.sub(r"\s+","","".join(brief[field])))
            numbers=[cell_value(sheet,f"A{row}") for row in rows if cell_value(sheet,f"A{row}")]
            self.assertEqual(numbers,[f"{n:.2f}" for n in range(1,len(brief[field])+1)])
            self.assertTrue(all(f"B{row}:I{row}" in merge_refs(sheet) for row in rows))
        all_runs=[run for node in sheet.iter(f"{NS_MAIN}c")
                  if node.get("r", "").startswith("B") and begin < quote.parse_cell_ref(node.attrib["r"])[0] < finish
                  for run in cell_inline_runs(sheet,node.attrib["r"])]
        self.assertIn("50% deposit","".join(text for text,bold,_,_ in all_runs if bold))
        self.assertIn("Remaining 50%","".join(text for text,_,italic,_ in all_runs if italic))
        self.assertIn("site access","".join(text for text,_,_,underline in all_runs if underline))
        self.assertTrue(no_trailing_blank_print_page(sheet,workbook))
        self.assertGreater(quote.OPTIONAL_TEXT_LINE_MAX_WIDTH_EM, 64)

    def test_owner_footer_keeps_all_rich_lines_and_plain_multiline_without_global_parser_changes(self):
        brief={"rich_text":{"paymentTerms":"<div><b>First</b><br>Continuation</div><p><u>Last</u></p>"}}
        items=quote.brief_rich_text_items(brief,"paymentTerms",["First\nContinuation","Last"])
        self.assertEqual(["".join(run.text for run in item) for item in items],["First\nContinuation","Last"])
        self.assertTrue(items[0][0].bold);self.assertTrue(items[1][0].underline)
        self.assertEqual(len(quote.parse_rich_text_html(brief["rich_text"]["paymentTerms"])),3)
        items=quote.brief_rich_text_items(brief,"paymentTerms",["A stale fallback"])
        self.assertEqual(["".join(run.text for run in item) for item in items],["First","Continuation","Last"])
        self.assertEqual("".join(run.text for run in quote.brief_rich_text_items({},"paymentTerms",["First\nLast"])[0]),"First\nLast")

    def test_quote_detail_rich_text_runs_are_written_to_layout_output(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "quotation.xlsx"
        brief = {
            "company_identity": "Other Company",
            "quote_date": "2026-06-04",
            "client": {
                "name": "Sample Client",
                "attention": "Alex Tan",
                "address": ["10 Sample Street", "Singapore 000010"],
            },
            "project": {"title": "Sample Project"},
            "line_items": [],
            "payment_terms": ["50% deposit"],
            "terms_heading": "Commercial Terms",
            "cheque_payee": "Other Company Pte Ltd",
            "notes_heading": "Editable Notes",
            "standard_notes": ["First editable note"],
            "company": {
                "name": "Other Company Pte Ltd",
                "header_lines": ["Other Company Pte Ltd", "Dynamic address line"],
            },
            "rich_text": {
                "quoteDate": "<div><strong><em><u>04 June 2026</u></em></strong></div>",
                "clientAddress": "<div><strong>10 Sample</strong> <em>Street</em></div><div><u>Singapore 000010</u></div>",
                "headerDetails": "<div><strong>Other Company Pte Ltd</strong></div><div><em><u>Dynamic address line</u></em></div>",
                "termsHeading": "<div><strong>Commercial Terms</strong></div>",
                "paymentTerms": "<div><strong>50%</strong> <em>deposit</em></div>",
                "standardNotes": "<div>First <u>editable</u> note</div>",
            },
        }
        price = quote.PriceRow(1, "Floor", "m2 needle punch carpet in colour", "sqm", 7, 1.09, 1.5, "")
        line = quote.QuoteLine("Floor", 1, "sqm", "Needle punch carpet", "needle punch carpet in colour", "", price, 10.5, "matched", [])

        quote.write_quote_layout_xlsx(KONCEPT_LAYOUT, path, brief, [line])

        with zipfile.ZipFile(path) as zf:
            sheet = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
            drawing = ET.fromstring(zf.read("xl/drawings/drawing1.xml"))

        self.assertEqual(
            cell_inline_runs(sheet, "A7"),
            [
                ("10 Sample", True, False, False),
                (" ", False, False, False),
                ("Street", False, True, False),
            ],
        )
        self.assertEqual(cell_inline_runs(sheet, "A8"), [("Singapore 000010", False, False, True)])
        self.assertEqual(cell_inline_runs(sheet, "A16"), [("04 June 2026", True, True, True)])
        self.assertEqual(cell_inline_runs(sheet, find_cell_ref(sheet, "Commercial Terms")), [("Commercial Terms", True, False, False)])
        self.assertEqual(
            cell_inline_runs(sheet, "B38"),
            [
                ("50%", True, False, False),
                (" ", False, False, False),
                ("deposit", False, True, False),
            ],
        )
        note_ref = find_cell_ref(sheet, "First editable note")
        self.assertTrue(note_ref.startswith("B"))
        self.assertEqual(
            cell_inline_runs(sheet, note_ref),
            [
                ("First ", False, False, False),
                ("editable", False, False, True),
                (" note", False, False, False),
            ],
        )
        header_runs = drawing_paragraph_runs(drawing)
        self.assertIn([("Other Company Pte Ltd", True, False, False)], header_runs)
        self.assertIn([("Dynamic address line", False, True, True)], header_runs)

    def test_missing_logo_removes_template_logo_from_output(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "quotation.xlsx"
        brief = {
            "company_identity": "No Logo Company",
            "quote_date": "2026-06-04",
            "project_number": "NO-LOGO-001",
            "client": {"name": "Sample Client", "attention": "Alex Tan"},
            "project": {"title": "No Logo Project"},
            "line_items": [],
            "payment_terms": [],
            "company": {"name": "No Logo Company", "header_lines": ["No Logo Company"]},
        }
        price = quote.PriceRow(1, "Floor", "m2 needle punch carpet in colour", "sqm", 7, 1.09, 1.5, "")
        line = quote.QuoteLine("Floor", 1, "sqm", "Needle punch carpet", "needle punch carpet in colour", "", price, 10.5, "matched", [])

        quote.write_quote_layout_xlsx(KONCEPT_LAYOUT, path, brief, [line])

        with zipfile.ZipFile(path) as zf:
            drawing = ET.fromstring(zf.read("xl/drawings/drawing1.xml"))
            drawing_rels = zf.read("xl/drawings/_rels/drawing1.xml.rels").decode("utf-8")
            media_names = set(zf.namelist())

        self.assertFalse(any(anchor.find(f"{NS_DRAWING}pic") is not None for anchor in drawing.findall(f"{NS_DRAWING}twoCellAnchor")))
        self.assertNotIn("/image", drawing_rels)
        self.assertNotIn("xl/media/image1.jpeg", media_names)

    def test_header_logo_replacement_does_not_hijack_unrelated_picture(self):
        parts = {
            "xl/drawings/drawing1.xml": drawing_with_picture_xml("Product Screenshot", "rId5"),
            "xl/drawings/_rels/drawing1.xml.rels": drawing_rels_xml(("rId5", "../media/product.png")),
            "xl/media/product.png": b"product image",
            "[Content_Types].xml": empty_content_types_xml(),
        }

        quote.replace_header_logo(parts, "data:image/png;base64,iVBORw0KGgo=")

        drawing = ET.fromstring(parts["xl/drawings/drawing1.xml"])
        rels = ET.fromstring(parts["xl/drawings/_rels/drawing1.xml.rels"])
        pics = drawing.findall(f".//{NS_DRAWING}pic")
        names = [
            pic.find(f"{NS_DRAWING}nvPicPr/{NS_DRAWING}cNvPr").attrib.get("name")
            for pic in pics
        ]
        targets = {
            rel.attrib.get("Id"): rel.attrib.get("Target")
            for rel in rels.findall(f"{NS_PACKAGE_REL}Relationship")
        }

        self.assertIn("Product Screenshot", names)
        self.assertIn("Header Logo", names)
        self.assertEqual(targets["rId5"], "../media/product.png")
        self.assertIn("../media/header_logo.png", targets.values())
        self.assertEqual(parts["xl/media/product.png"], b"product image")
        self.assertIn("xl/media/header_logo.png", parts)

    def test_existing_header_logo_replacement_keeps_outer_and_inner_geometry_coherent(self):
        parts = {
            "xl/drawings/drawing1.xml": ET.tostring(
                quote.create_header_logo_anchor("rId1", (1, 1)),
                encoding="utf-8",
                xml_declaration=True,
            ),
            "xl/drawings/_rels/drawing1.xml.rels": drawing_rels_xml(("rId1", "../media/image1.png")),
            "xl/media/image1.png": SANITIZED_LOGO_PNG_BYTES,
            "[Content_Types].xml": empty_content_types_xml(),
        }

        source_drawing = ET.fromstring(parts["xl/drawings/drawing1.xml"])
        source_drawing.find(f"{NS_DRAWING}pic/{NS_DRAWING}blipFill/{NS_A}srcRect").attrib["r"] = "20000"
        parts["xl/drawings/drawing1.xml"] = ET.tostring(source_drawing, encoding="utf-8")
        quote.replace_header_logo(parts, non_square_logo_data_url())

        drawing = ET.fromstring(parts["xl/drawings/drawing1.xml"])
        logo_anchor = next(
            anchor
            for anchor in drawing.findall(f"{NS_DRAWING}twoCellAnchor")
            if anchor.find(f"{NS_DRAWING}pic/{NS_DRAWING}nvPicPr/{NS_DRAWING}cNvPr").attrib.get("name") == "Header Logo"
        )
        self.assertFalse(logo_anchor.find(f"{NS_DRAWING}pic/{NS_DRAWING}blipFill/{NS_A}srcRect").attrib)
        logo_ext = logo_anchor.find(f"{NS_DRAWING}pic/{NS_DRAWING}spPr/{NS_A}xfrm/{NS_A}ext")
        expected_extent = quote.fitted_header_logo_extent((640, 160))
        self.assertEqual((int(logo_ext.attrib["cx"]), int(logo_ext.attrib["cy"])), expected_extent)
        for tag, value in quote.header_logo_anchor_to_values(
            expected_extent,
            quote.header_logo_row_height_emu(),
        ).items():
            self.assertEqual(logo_anchor.find(f"{NS_DRAWING}to/{NS_DRAWING}{tag}").text, value)

    def test_header_logo_replacement_creates_missing_drawing_rels_file(self):
        parts = {
            "xl/drawings/drawing1.xml": empty_drawing_xml(),
            "[Content_Types].xml": empty_content_types_xml(),
        }

        quote.replace_header_logo(parts, "data:image/png;base64,iVBORw0KGgo=")

        self.assertIn("xl/drawings/_rels/drawing1.xml.rels", parts)
        drawing = ET.fromstring(parts["xl/drawings/drawing1.xml"])
        rels = ET.fromstring(parts["xl/drawings/_rels/drawing1.xml.rels"])
        header_pic = next(
            pic
            for pic in drawing.findall(f".//{NS_DRAWING}pic")
            if pic.find(f"{NS_DRAWING}nvPicPr/{NS_DRAWING}cNvPr").attrib.get("name") == "Header Logo"
        )
        header_rel_id = header_pic.find(f".//{NS_A}blip").attrib[f"{NS_REL}embed"]
        header_rel = next(
            rel
            for rel in rels.findall(f"{NS_PACKAGE_REL}Relationship")
            if rel.attrib.get("Id") == header_rel_id
        )

        self.assertEqual(header_rel.attrib["Target"], "../media/header_logo.png")
        self.assertIn("xl/media/header_logo.png", parts)

    def test_excel_pdf_export_script_repairs_and_saves_workbook_before_export(self):
        script = quote.powershell_export_script(Path("quotation.xlsx"), Path("quotation.pdf"))

        self.assertIn("CorruptLoad", script)
        self.assertIn("$workbook.SaveAs($repairedWorkbookPath, 51)", script)
        self.assertNotIn("Move-Item", script)

    def test_brief_text_is_written_as_literal_xlsx_text_not_formulas(self):
        brief = {
            "company_identity": "Koncept Image",
            "quote_date": "2026-06-04",
            "client": {
                "name": "=WEBSERVICE(\"https://example.test/client\")",
                "attention": "Alex Tan",
            },
            "project": {
                "title": "=HYPERLINK(\"https://example.test/project\",\"project\")",
            },
            "line_items": [],
            "payment_terms": [
                "=WEBSERVICE(\"https://example.test/terms\")",
            ],
        }
        line = quote.QuoteLine(
            section="=WEBSERVICE(\"https://example.test/section\")",
            quantity=1,
            unit="lot",
            description="=HYPERLINK(\"https://example.test/line\",\"line\")",
            pricing_keyword="",
            display_price="=HYPERLINK(\"https://example.test/price\",\"price\")",
            matched_price=None,
            amount=None,
            match_status="manual-display",
            match_candidates=[],
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "quotation.xlsx"
            quote.write_quote_layout_xlsx(KONCEPT_LAYOUT, path, brief, [line])

            with zipfile.ZipFile(path) as zf:
                sheet = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))

        self.assertEqual(worksheet_formulas(sheet), ["SUM(E22:E26)", "ROUND(E27*0.090000,2)", "SUM(E27:E28)"])
        self.assertEqual(cell_value(sheet, "A6"), brief["client"]["name"])
        self.assertEqual(cell_value(sheet, "A18"), brief["project"]["title"])
        self.assertEqual(cell_value(sheet, "C22"), line.section)
        self.assertEqual(cell_value(sheet, "E24"), line.display_price)
        self.assertTrue(find_cell_ref(sheet, brief["payment_terms"][0]).startswith("B"))

    def test_csv_match_report_neutralizes_formula_leading_text(self):
        line = quote.QuoteLine(
            section="=WEBSERVICE(\"https://example.test/section\")",
            quantity=1,
            unit="lot",
            description="+HYPERLINK(\"https://example.test/line\",\"line\")",
            pricing_keyword="-10+20",
            display_price="",
            matched_price=None,
            amount=None,
            match_status="@manual",
            match_candidates=[],
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "pricing_matches.csv"
            quote.write_match_csv(path, [line])
            with path.open(newline="", encoding="utf-8") as f:
                rows = list(csv.reader(f))

        data = rows[1]
        self.assertIn("pricing_id", rows[0])
        self.assertIn("catalog_description", rows[0])
        self.assertNotIn("template_row", rows[0])
        self.assertNotIn("template_description", rows[0])
        self.assertEqual(data[0], "'@manual")
        self.assertEqual(data[1], "'=WEBSERVICE(\"https://example.test/section\")")
        self.assertEqual(data[2], "'+HYPERLINK(\"https://example.test/line\",\"line\")")
        self.assertEqual(data[3], "'-10+20")


    def test_run635_generator_consumes_authority_without_catalog_rematch(self):
        rows = quote.extract_price_rows(KONCEPT_CATALOG)
        catalog = rows[0]
        trusted_reference = {
            "id": "synthetic-exhibition-fixture-pricing",
            "source": "local",
            "currency": "SGD",
            "digest": catalog.catalog_digest,
        }
        item = {
            "section": catalog.section,
            "quantity": 2,
            "unit": catalog.unit_hint,
            "description": catalog.description,
            "pricing_keyword": catalog.pricing_id,
            "price_mode": "Priced",
            "pricing_authority": {
                "schema": quote.PRICING_AUTHORITY_SCHEMA,
                "version": quote.PRICING_AUTHORITY_VERSION,
                "variant": "catalog",
                "context": {
                    "source_basis_line_id": "",
                    "section": catalog.section,
                    "description": catalog.description,
                    "unit": catalog.unit_hint,
                    "pricing_keyword": catalog.pricing_id,
                },
                "price": catalog.sale_unit_price,
                "currency": "SGD",
                "catalog_source": "local",
                "catalog_item_id": catalog.pricing_id,
                "catalog_digest": catalog.catalog_digest,
                "catalog_section": catalog.section,
                "catalog_description": catalog.description,
                "catalog_unit": catalog.unit_hint,
            },
        }
        lines = quote.prepare_lines(
            {"_pricing_authority_enforced": True, "line_items": [item]},
            rows,
            False,
            trusted_pricing_reference=trusted_reference,
        )
        self.assertEqual(lines[0].match_status, "matched")
        self.assertEqual(lines[0].matched_price.pricing_id, catalog.pricing_id)
        self.assertEqual(lines[0].amount, quote.round_commercial_cents(2 * catalog.sale_unit_price))

        stale = copy.deepcopy(item)
        stale["pricing_authority"]["catalog_item_id"] = "different-item"
        stale_lines = quote.prepare_lines(
            {"_pricing_authority_enforced": True, "line_items": [stale]},
            rows,
            False,
            trusted_pricing_reference=trusted_reference,
        )
        self.assertEqual(stale_lines[0].match_status, "unmatched")
        self.assertIsNone(stale_lines[0].matched_price)

        historical = copy.deepcopy(item)
        historical["pricing_authority"] = {
            "schema": quote.PRICING_AUTHORITY_SCHEMA,
            "version": quote.PRICING_AUTHORITY_VERSION,
            "variant": "historical",
            "context": item["pricing_authority"]["context"],
        }
        historical_lines = quote.prepare_lines(
            {"_pricing_authority_enforced": True, "line_items": [historical]},
            rows,
            False,
            trusted_pricing_reference=trusted_reference,
        )
        self.assertEqual(historical_lines[0].match_status, "unmatched")

        for field, value in (
            ("catalog_source", "company"),
            ("catalog_digest", "sha256:" + "a" * 64),
            ("currency", "USD"),
        ):
            altered = copy.deepcopy(item)
            altered["pricing_authority"][field] = value
            altered_lines = quote.prepare_lines(
                {"_pricing_authority_enforced": True, "line_items": [altered]},
                rows,
                False,
                trusted_pricing_reference=trusted_reference,
            )
            self.assertEqual(altered_lines[0].match_status, "unmatched", field)
            self.assertIsNone(altered_lines[0].matched_price, field)

    def test_run637_generator_rejects_aliases_and_non_decimal_authority(self):
        rows = quote.extract_price_rows(KONCEPT_CATALOG)
        catalog = rows[0]
        trusted_reference = {
            "id": "synthetic-exhibition-fixture-pricing",
            "source": "local",
            "currency": "SGD",
            "digest": catalog.catalog_digest,
        }
        row = {
            "source_basis_line_id": "",
            "section": catalog.section,
            "description": catalog.description,
            "unit": catalog.unit_hint,
            "pricing_keyword": catalog.pricing_id,
        }
        authority = {
            "schema": quote.PRICING_AUTHORITY_SCHEMA,
            "version": quote.PRICING_AUTHORITY_VERSION,
            "variant": "manual",
            "context": quote.pricing_authority_context(row),
            "price": 77,
            "currency": "SGD",
        }
        for value in ([], [77], " ", "0x10", "77%", True, {}, float("inf")):
            candidate = copy.deepcopy(authority)
            candidate["price"] = value
            self.assertIsNone(
                quote.normalize_pricing_authority(candidate, row, rows, trusted_reference=trusted_reference),
                repr(value),
            )
        for alias_key, value in (("kind", "manual"), ("authoritative_price", 77), ("row_context", authority["context"])):
            candidate = copy.deepcopy(authority)
            candidate.pop("variant" if alias_key == "kind" else "price" if alias_key == "authoritative_price" else "context")
            candidate[alias_key] = value
            self.assertIsNone(
                quote.normalize_pricing_authority(candidate, row, rows, trusted_reference=trusted_reference),
                alias_key,
            )

    def test_run635_generator_canonicalizes_nfc_and_whitespace(self):
        self.assertEqual(quote.canonical_pricing_authority_text("  e\u0301\t  item  "), "é item")
        self.assertEqual(
            quote.pricing_authority_context({"section": "e\u0301\t  item"})["section"],
            quote.pricing_authority_context({"section": "é item"})["section"],
        )

    def test_run639_generator_uses_final_strict_authority_contract(self):
        self.assertTrue(quote.pricing_authority_version_is_valid(1))
        self.assertFalse(quote.pricing_authority_version_is_valid(True))
        for value in ("1\u0662", "77%", "0x10", [], [77], True):
            self.assertIsNone(quote.pricing_authority_number(value), repr(value))

        for value in ("a\u001cb", "a\ufeffb", "a\t  b", "e\u0301  item", "é item"):
            self.assertEqual(quote.canonical_pricing_authority_text(value), "a b" if value.startswith("a") else "é item")
        self.assertEqual(
            quote.pricing_authority_context({"section": "a\u001cb"}),
            quote.pricing_authority_context({"section": "a b"}),
        )

        for price in (77, 0, "0.00"):
            brief = commercial_test_brief({
                "line_items": [{
                    "section": "Custom",
                    "quantity": 2,
                    "unit": "lot",
                    "description": "Operator-approved custom row",
                    "pricing_keyword": "",
                    "unit_price_override": price,
                    "price_mode": "Priced",
                }],
            })
            [line] = quote.prepare_lines(brief, [], allow_ambiguous=True)
            self.assertEqual(line.match_status, "manual-price")
            self.assertEqual(line.unit_price_override, 0 if float(price) == 0 else 77)
            self.assertEqual(line.amount, 0 if float(price) == 0 else 154)

        included_brief = commercial_test_brief({
            "line_items": [{
                "section": "Services",
                "quantity": 1,
                "unit": "lot",
                "description": "Included coordination",
                "pricing_keyword": "",
                "price_mode": "Included",
                "unit_price_override": 999,
            }],
        })
        [included] = quote.prepare_lines(included_brief, [], allow_ambiguous=True)
        self.assertEqual(included.match_status, "included")
        self.assertEqual(included.amount, 0)

        invalid_brief = commercial_test_brief({
            "line_items": [{
                "section": "Custom",
                "quantity": 2,
                "unit": "lot",
                "description": "Operator-approved custom row",
                "pricing_keyword": "",
                "unit_price_override": "77%",
                "price_mode": "Priced",
            }],
        })
        [invalid] = quote.prepare_lines(invalid_brief, [], allow_ambiguous=True)
        self.assertEqual(invalid.match_status, "unmatched")
        self.assertIsNone(invalid.unit_price_override)
        self.assertIsNone(invalid.amount)

    def test_owner_footer_reflows_original_106_character_mixed_emphasis_without_loss(self):
        brief, lines, _, _ = optional_text_capacity_case("standard_notes", 1)
        original = "BOLDITALICUNDERLINE" + "x" * 87
        brief["standard_notes"] = [original, "FOLLOWING NOTE SENTINEL"]
        brief["rich_text"]["standardNotes"] = "<div><strong>BOLD</strong><em>ITALIC</em><u>UNDERLINE</u>" + "x" * 87 + "</div><div>FOLLOWING NOTE SENTINEL</div>"
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "quote.xlsx"
            quote.write_quote_layout_xlsx(KONCEPT_LAYOUT, out, brief, lines)
            with zipfile.ZipFile(out) as zf:
                sheet = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
            rows = [(int(c.attrib["r"][1:]), cell_value(sheet, c.attrib["r"])) for c in sheet.iter(f"{NS_MAIN}c") if re.fullmatch(r"B\d+", c.attrib.get("r", "")) and ("BOLDITALICUNDERLINE" in cell_value(sheet, c.attrib["r"]) or cell_value(sheet, c.attrib["r"]) == "xx" or cell_value(sheet, c.attrib["r"]) == "FOLLOWING NOTE SENTINEL")]
            self.assertEqual([text for _, text in rows], [original[:104], original[104:], "FOLLOWING NOTE SENTINEL"])
            self.assertEqual("".join(text for _, text in rows[:2]), original)
            self.assertEqual([cell_value(sheet, f"A{row}") for row, _ in rows], ["1.00", "", "2.00"])
            self.assertEqual([row for row, _ in rows], list(range(rows[0][0], rows[0][0] + 3)))

    def test_real_libreoffice_original_106_character_footer_reflow_proof(self):
        if not quote.libreoffice_candidates():
            message = "LibreOffice is unavailable locally; hosted CI must run this rendered regression."
            if os.environ.get("CI", "").lower() in {"1", "true", "yes"}:
                self.fail(message)
            self.skipTest(message)
        import pypdfium2 as pdfium
        brief, lines, _, _ = optional_text_capacity_case("standard_notes", 1)
        original = "BOLDITALICUNDERLINE" + "x" * 87
        brief["standard_notes"] = [original, "FOLLOWING NOTE SENTINEL"]
        brief["rich_text"]["standardNotes"] = "<div><strong>BOLD</strong><em>ITALIC</em><u>UNDERLINE</u>" + "x" * 87 + "</div><div>FOLLOWING NOTE SENTINEL</div>"
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "quote.xlsx"
            pdf = Path(tmp) / "proof.pdf"
            quote.write_quote_layout_xlsx(KONCEPT_LAYOUT, out, brief, lines)
            self.assertEqual(quote.libreoffice_pdf_export(out, pdf), "libreoffice_exported")
            doc = pdfium.PdfDocument(str(pdf))
            try:
                expected = [original[:104], original[104:], "FOLLOWING NOTE SENTINEL"]
                matches = {text: [] for text in expected}
                for page_index, page in enumerate(doc):
                    textpage = page.get_textpage()
                    raw = textpage.get_text_range() or ""
                    raw_lines = raw.splitlines(keepends=True)
                    for text in expected:
                        # Match a complete physical line, preserving every character.
                        offset = 0
                        for line in raw_lines:
                            if line.strip() in (text, "1.00 " + text, "2.00 " + text):
                                start = offset + line.index(text)
                                boxes = [textpage.get_charbox(i) for i in range(start, start + len(text)) if not raw[i].isspace()]
                                bbox = (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))
                                matches[text].append((page_index, bbox))
                            offset += len(line)
                for text in expected:
                    self.assertEqual(len(matches[text]), 1, text)
                boxes = [matches[text][0] for text in expected]
                self.assertEqual(len({page for page, _ in boxes}), 1)
                for (_, upper), (_, lower) in zip(boxes, boxes[1:]):
                    self.assertGreaterEqual(upper[1], lower[3], "footer rows overlap")
                self.assertEqual("".join(expected[:2]), original)
                print("SQAG original106 reflow proof: " + json.dumps({"all106_characters_retained": True, "complete_physical_lines": True, "neighbor_rows_do_not_overlap": True, "numbering_preserved_by_xml_control": True}))
            finally:
                doc.close()

if __name__ == "__main__":
    unittest.main()

class GeneratorDiagnosticIdentityTest(unittest.TestCase):
    def test_real_prepare_and_csv_preserve_cardinality_and_formula_safe_source_identity(self):
        source_ids = ["basis-one", "", "same", "same", "=synthetic", " +synthetic", "-synthetic", "@synthetic"]
        brief = {"_pricing_authority_enforced": True, "line_items": [
            {"section": "Synthetic section", "description": "Same synthetic label", "quantity": 2,
             "unit": "nos", "price_mode": "Priced", "diagnostic_row_id": f"row-{index}",
             "source_basis_line_id": source_id, "pricing_authority": {"variant": "none"}}
            for index, source_id in enumerate(source_ids)]}
        before = copy.deepcopy(brief)
        prepared = quote.prepare_lines(brief, [], False)
        self.assertEqual(len(prepared), len(source_ids))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "diagnostics.csv"
            quote.write_match_csv(path, prepared)
            with path.open(encoding="utf-8", newline="") as handle: rows = list(csv.DictReader(handle))
        self.assertEqual([row["diagnostic_row_id"] for row in rows], [f"row-{i}" for i in range(len(source_ids))])
        self.assertEqual([row["source_basis_line_id"] for row in rows], [quote.spreadsheet_safe_text(value) for value in source_ids])
        self.assertEqual([row["status"] for row in rows], ["unmatched"] * len(source_ids))
        self.assertEqual(brief, before)


class AcceptanceSignatureLayoutTest(unittest.TestCase):
    def workbook(self, text, rich=None, *, template=KONCEPT_LAYOUT, extra_acceptance=None):
        acceptance = {"company_name": "Synthetic left", "text": text,
                      "person_label": "Synthetic person", "stamp_label": "Synthetic stamp",
                      "date_label": "Synthetic date"}
        acceptance.update(extra_acceptance or {})
        updates = {"acceptance": acceptance, "signature": {
            "company_signatory": "Synthetic signer", "company_title": "Synthetic title",
            "company_date_label": "Synthetic date"}}
        if rich is not None:
            updates["rich_text"] = {"acceptanceText": rich}
        tmp, path = generate_layout_workbook(updates, layout_template=template)
        self.addCleanup(tmp.cleanup)
        with zipfile.ZipFile(path) as archive:
            sheet = ET.fromstring(archive.read("xl/worksheets/sheet1.xml"))
            workbook = ET.fromstring(archive.read("xl/workbook.xml"))
        return path, sheet, workbook

    def column_values(self, sheet, column):
        cells = [c for c in sheet.iter(f"{NS_MAIN}c")
                 if re.fullmatch(column + r"\d+", c.attrib.get("r", ""))]
        return [(quote.parse_cell_ref(c.attrib["r"])[0], cell_value(sheet, c.attrib["r"]))
                for c in sorted(cells, key=lambda c: quote.parse_cell_ref(c.attrib["r"])[0])
                if cell_value(sheet, c.attrib["r"])]

    def test_actual_web_mapper_preserves_acceptance_and_signature_paragraphs(self):
        from tests import test_webapp as web_tests
        fields = {
            "acceptance": ("company_name", "text", "person_label", "stamp_label", "date_label"),
            "signature": ("company_signatory", "company_title", "company_date_label"),
        }
        with mock.patch.dict(os.environ, {"APP_MODE": "local", "SQAG_STORAGE_MODE": "local"}, clear=True), \
             mock.patch.object(web_tests.webapp, "read_dotenv_value", return_value=""):
            fixture = web_tests.WebappServerTest("test_payload_to_brief_maps_confirmed_form_fields")
            fixture.setUp()
            try:
                for nested in (False, True):
                    with self.subTest(nested=nested):
                        payload = web_tests.valid_payload()
                        payload["rich_text"] = {}
                        expected = {}
                        for group, keys in fields.items():
                            expected[group] = {}
                            for index, key in enumerate(keys):
                                prefix = ("A" if group == "acceptance" else "S") + str(index)
                                value = prefix + " first\r\n\r\n" + prefix + " second"
                                expected[group][key] = value.replace("\r\n", "\n")
                                if group == "signature":
                                    payload[group][key] = value
                                elif nested or key == "company_name":
                                    payload["quote_text"].setdefault("acceptance", {})[key] = value
                                else:
                                    payload["quote_text"]["acceptance_text" if key == "text" else key] = value
                        mapped = web_tests.webapp.payload_to_brief(payload)
                        for group in fields:
                            self.assertEqual(mapped[group], expected[group])
                        tmp, path = generate_layout_workbook(mapped)
                        self.addCleanup(tmp.cleanup)
                        with zipfile.ZipFile(path) as archive:
                            sheet = ET.fromstring(archive.read("xl/worksheets/sheet1.xml"))
                        for group in fields:
                            for value in expected[group].values():
                                first, _, second = value.split("\n")
                                first_ref, second_ref = find_cell_ref(sheet, first), find_cell_ref(sheet, second)
                                self.assertTrue(first_ref, first)
                                self.assertTrue(second_ref, second)
                                self.assertEqual(quote.parse_cell_ref(second_ref)[0] -
                                                 quote.parse_cell_ref(first_ref)[0], 2)
                payload = web_tests.valid_payload()
                payload["rich_text"] = {}
                literal = "=SUM(1,2)\n+literal\n-literal\n@literal\nA<br>B"
                payload["quote_text"]["acceptance_text"] = literal
                mapped = web_tests.webapp.payload_to_brief(payload)
                self.assertEqual(mapped["acceptance"]["text"], literal)
                tmp, path = generate_layout_workbook(mapped)
                self.addCleanup(tmp.cleanup)
                with zipfile.ZipFile(path) as archive:
                    sheet = ET.fromstring(archive.read("xl/worksheets/sheet1.xml"))
                for text in literal.split("\n"):
                    ref = find_cell_ref(sheet, text)
                    self.assertTrue(ref, text)
                    cell = next(c for c in sheet.iter(f"{NS_MAIN}c") if c.get("r") == ref)
                    self.assertEqual(cell.get("t"), "inlineStr")
                    self.assertIsNone(cell.find(f"{NS_MAIN}f"))
            finally:
                fixture.doCleanups()

    def test_acceptance_selected_font_survives_pdf_conversion_without_master_changes(self):
        with tempfile.TemporaryDirectory() as temporary:
            template = Path(temporary) / "layout.xlsx"
            with zipfile.ZipFile(KONCEPT_LAYOUT) as source:
                parts = {name: source.read(name) for name in source.namelist()}
            styles = ET.fromstring(parts["xl/styles.xml"])
            for style in (2, 33):
                font = font_for_style(styles, style)
                font.find(f"{NS_MAIN}name").set("val", "Times New Roman")
                font.find(f"{NS_MAIN}sz").set("val", "28")
            parts["xl/styles.xml"] = ET.tostring(styles)
            with zipfile.ZipFile(template, "w") as target:
                for name, data in parts.items():
                    target.writestr(name, data)
            path, _, _ = self.workbook("Font test", "<strong>Font</strong> <em>test</em>", template=template)
            before = path.read_bytes()
            converted = path.with_name("conversion.xlsx")
            quote.write_pdf_conversion_workbook(path, converted)
            self.assertEqual(path.read_bytes(), before)
            for workbook in (path, converted):
                with self.subTest(workbook=workbook.name), zipfile.ZipFile(workbook) as archive:
                    root = ET.fromstring(archive.read("xl/worksheets/sheet1.xml"))
                    style_parts = {"xl/styles.xml": archive.read("xl/styles.xml")}
                    ref = find_cell_ref(root, "Font test")
                    self.assertTrue(ref)
                    first_row = quote.parse_cell_ref(ref)[0]
                    checked = 0
                    for cell in root.iter(f"{NS_MAIN}c"):
                        row, column = quote.parse_cell_ref(cell.get("r"))
                        if row < first_row or column not in (2, 5) or not cell_value(root, cell.get("r")):
                            continue
                        selected = quote.ooxml_style_text_font(style_parts, cell.get("s"))
                        self.assertEqual(selected, {"font_name": "Times New Roman", "font_size": "28"})
                        for fragment, name, size in cell_inline_run_fonts(root, cell.get("r")):
                            if fragment:
                                checked += 1
                                self.assertEqual((name, size), ("Times New Roman", "28"))
                    self.assertGreater(checked, 8)
                    runs = cell_inline_runs(root, ref)
                    self.assertTrue(any(run[1] for run in runs))
                    self.assertTrue(any(run[2] for run in runs))

    def test_acceptance_unicode_marks_stay_with_base_across_run_boundaries(self):
        for mark in ("\u0301", "\u20dd", "\ufe0f", "\u0903"):
            with self.subTest(mark=repr(mark)):
                runs = [quote.RichTextRun("W" * 25), quote.RichTextRun(mark, bold=True),
                        quote.RichTextRun("W" * 3)]
                wrapped = quote.wrap_rich_text_runs(runs, max_width=255.75, font_size=10)
                text_lines = ["".join(r.text for r in line) for line in wrapped]
                self.assertEqual("".join(text_lines), "W" * 25 + mark + "W" * 3)
                self.assertFalse(any(unicodedata.category(line[0]).startswith("M") for line in text_lines))
                self.assertTrue(any(r.text == mark and r.bold for line in wrapped for r in line))
                if unicodedata.category(mark) in {"Mn", "Me"}:
                    self.assertEqual(quote.optional_text_character_width(mark), 0)
                _, sheet, _ = self.workbook("W" * 25 + mark + "W" * 3)
                fragments = [value for _, value in self.column_values(sheet, "E")
                             if value and set(value).issubset({"W", mark})]
                self.assertEqual("".join(fragments), "W" * 25 + mark + "W" * 3)
                self.assertFalse(any(unicodedata.category(value[0]).startswith("M") for value in fragments))

    def test_acceptance_plain_and_rich_keep_every_paragraph_and_emphasis(self):
        expected = ["First acceptance", "Second acceptance", "Third acceptance"]
        _, plain, _ = self.workbook("\n".join(expected))
        _, rich, _ = self.workbook("\n".join(expected),
            "<div>First acceptance</div><p><strong>Second acceptance</strong></p>"
            "<div><em>Third acceptance</em></div>")
        for sheet in (plain, rich):
            values = [(row, value) for row, value in self.column_values(sheet, "E") if value in expected]
            self.assertEqual([value for _, value in values], expected)
            self.assertEqual([row for row, _ in values], [38, 39, 40])
            self.assertEqual(find_cell_ref(sheet, "Synthetic signer"), "B45")
            self.assertEqual(find_cell_ref(sheet, "Synthetic person"), "E45")
        self.assertTrue(cell_inline_runs(rich, "E39")[0][1])
        self.assertTrue(cell_inline_runs(rich, "E40")[0][2])

    def test_acceptance_short_single_line_keeps_original_signature_offsets(self):
        _, sheet, _ = self.workbook("Short acceptance")
        self.assertEqual(find_cell_ref(sheet, "Short acceptance"), "E38")
        self.assertEqual(find_cell_ref(sheet, "_____________________________________"), "E42")
        self.assertEqual(find_cell_ref(sheet, "Synthetic person"), "E43")
        self.assertEqual(find_cell_ref(sheet, "Synthetic stamp"), "E44")
        self.assertEqual(find_cell_refs(sheet, "Synthetic date"), ["B45", "E45"])

    def test_acceptance_wrap_boundaries_keep_combining_runs_and_literal_prefixes(self):
        for count, expected_lines in ((1, 1), (2, 1), (3, 2)):
            with self.subTest(count=count):
                wrapped = quote.wrap_rich_text_runs(
                    [quote.RichTextRun("W" * count)], max_width=20, font_size=10)
                self.assertEqual(len(wrapped), expected_lines)
                self.assertEqual("".join(r.text for line in wrapped for r in line), "W" * count)
        with self.assertRaisesRegex(ValueError, "glyph exceeds"):
            quote.wrap_rich_text_runs([quote.RichTextRun("W")], max_width=5, font_size=10)
        combined = "W\u0301" * 3
        wrapped = quote.wrap_rich_text_runs(
            [quote.RichTextRun(combined, bold=True)], max_width=23, font_size=10)
        self.assertEqual("".join(r.text for line in wrapped for r in line), combined)
        self.assertTrue(all(r.bold for line in wrapped for r in line))
        self.assertTrue(all(not unicodedata.combining(line[0].text[0]) for line in wrapped))
        expected = ["=SUM(1,2)", "+literal", "-literal", "@literal"]
        _, sheet, _ = self.workbook("\n".join(expected),
            "".join("<div>" + html.escape(value) + "</div>" for value in expected))
        self.assertEqual([value for _, value in self.column_values(sheet, "E") if value in expected], expected)
        for value in expected:
            cell = next(c for c in sheet.iter(f"{NS_MAIN}c") if c.attrib["r"] == find_cell_ref(sheet, value))
            self.assertEqual(cell.get("t"), "inlineStr")
            self.assertIsNone(cell.find(f"{NS_MAIN}f"))

    def test_acceptance_width_uses_visible_template_columns_without_mutating_template(self):
        original = KONCEPT_LAYOUT.read_bytes()
        counts = []
        for width in (3, 15.5, 40):
            with self.subTest(width=width), tempfile.TemporaryDirectory() as temporary:
                path = Path(temporary) / "layout.xlsx"
                with zipfile.ZipFile(KONCEPT_LAYOUT) as source:
                    parts = {name: source.read(name) for name in source.namelist()}
                sheet = ET.fromstring(parts["xl/worksheets/sheet1.xml"])
                for col in sheet.findall(f"{NS_MAIN}cols/{NS_MAIN}col"):
                    if int(col.get("min")) in (5, 6, 9):
                        col.set("width", str(width))
                parts["xl/worksheets/sheet1.xml"] = ET.tostring(sheet)
                with zipfile.ZipFile(path, "w") as target:
                    for name, data in parts.items():
                        target.writestr(name, data)
                _, output, _ = self.workbook("W" * 80, template=path)
                fragments = [value for _, value in self.column_values(output, "E") if set(value) == {"W"}]
                self.assertEqual("".join(fragments), "W" * 80)
                counts.append(len(fragments))
        self.assertGreater(counts[0], counts[1])
        self.assertGreater(counts[1], counts[2])
        self.assertEqual(KONCEPT_LAYOUT.read_bytes(), original)

    def test_acceptance_oversized_block_uses_remaining_body_and_keeps_final_labels(self):
        expected = [f"Acceptance line {i:03d}" for i in range(140)]
        _, sheet, workbook = self.workbook("\n".join(expected))
        found = [(row, value) for row, value in self.column_values(sheet, "E")
                 if value.startswith("Acceptance line ")]
        self.assertEqual([value for _, value in found], expected)
        self.assertEqual(found[0][0], 38, "Oversized block must use available first-page body.")
        self.assertIn(55, [row for row, _ in found])
        for row, _ in found:
            start = quote.continuation_page_start_for_row(row)
            if start is not None:
                self.assertGreaterEqual(row, start + quote.CONTINUATION_BODY_OFFSET)
                self.assertLessEqual(row, quote.manual_page_end_for_row(row) -
                                     quote.OPTIONAL_TEXT_CONTINUATION_END_GUARD_ROWS)
        last_text = found[-1][0]
        self.assertGreater(quote.parse_cell_ref(find_cell_ref(sheet, "Synthetic person"))[0], last_text)
        date_rows = [quote.parse_cell_ref(ref)[0] for ref in find_cell_refs(sheet, "Synthetic date")]
        self.assertEqual(len(date_rows), 2)
        print_last = int(defined_name_text(workbook, "_xlnm.Print_Area").rsplit("$", 1)[1])
        self.assertGreaterEqual(print_last, max(date_rows))
        self.assertTrue(no_trailing_blank_print_page(sheet, workbook))

    def test_acceptance_whole_block_fitting_and_one_row_over_admission(self):
        with zipfile.ZipFile(KONCEPT_LAYOUT) as archive:
            original_parts = {name: archive.read(name) for name in archive.namelist()}
        for candidate, expected in ((48, 48), (49, 61)):
            with self.subTest(candidate=candidate):
                parts = dict(original_parts)
                styles = quote.add_quote_layout_styles(parts)
                root = ET.fromstring(parts["xl/worksheets/sheet1.xml"])
                quote.clear_ooxml_range(root, 1, 1000, 1, 100)
                last, moved = quote.write_acceptance_signature(root, candidate, {},
                    {"text": "Short acceptance", "company_name": "Synthetic left"},
                    {}, "Synthetic left", styles, parts)
                self.assertEqual(find_cell_ref(root, "Short acceptance"), f"E{expected}")
                self.assertEqual(last, expected + 8)
                self.assertEqual(moved, candidate != expected)

    def test_acceptance_hidden_columns_reduce_both_independent_text_widths(self):
        original = KONCEPT_LAYOUT.read_bytes()
        counts = []
        for hidden in (False, True):
            with tempfile.TemporaryDirectory() as temporary:
                path = Path(temporary) / "layout.xlsx"
                with zipfile.ZipFile(KONCEPT_LAYOUT) as source:
                    parts = {name: source.read(name) for name in source.namelist()}
                root = ET.fromstring(parts["xl/worksheets/sheet1.xml"])
                for col in root.findall(f"{NS_MAIN}cols/{NS_MAIN}col"):
                    if int(col.get("min")) in (3, 9):
                        col.set("hidden", "1" if hidden else "0")
                parts["xl/worksheets/sheet1.xml"] = ET.tostring(root)
                with zipfile.ZipFile(path, "w") as target:
                    for name, data in parts.items():
                        target.writestr(name, data)
                _, sheet, _ = self.workbook("W" * 80, template=path,
                    extra_acceptance={"company_name": "M" * 80})
                lengths = []
                for column, glyph in (("B", "M"), ("E", "W")):
                    fragments = [value for _, value in self.column_values(sheet, column)
                                 if set(value) == {glyph}]
                    self.assertEqual("".join(fragments), glyph * 80)
                    lengths.append(len(fragments))
                counts.append(lengths)
        self.assertTrue(all(after > before for before, after in zip(*counts)))
        self.assertEqual(KONCEPT_LAYOUT.read_bytes(), original)

    def test_acceptance_long_rich_signature_labels_continue_without_loss(self):
        left, right = "LEFTLABEL" * 170, "RIGHTLABEL" * 150
        extra = {"person_label": right, "stamp_label": "Final stamp", "date_label": "Final date"}
        tmp, path = generate_layout_workbook({
            "acceptance": {"company_name": "Synthetic left", "text": "Short acceptance", **extra},
            "signature": {"company_signatory": left, "company_title": "Final title",
                          "company_date_label": "Final date"},
            "rich_text": {"companySignatory": "<div><strong>" + left + "</strong></div>",
                          "personLabel": "<div><em>" + right + "</em></div>"},
        })
        self.addCleanup(tmp.cleanup)
        with zipfile.ZipFile(path) as archive:
            sheet = ET.fromstring(archive.read("xl/worksheets/sheet1.xml"))
            workbook = ET.fromstring(archive.read("xl/workbook.xml"))
        for column, expected, alphabet, attribute in (
            ("B", left, set("LEFTLABEL"), 1), ("E", right, set("RIGHTLABEL"), 2),
        ):
            fragments = [(row, value) for row, value in self.column_values(sheet, column)
                         if value and set(value).issubset(alphabet)]
            self.assertEqual("".join(value for _, value in fragments), expected)
            for row, _ in fragments:
                self.assertTrue(all(run[attribute] for run in cell_inline_runs(sheet, f"{column}{row}")))
            final_row = quote.parse_cell_ref(find_cell_ref(sheet, "Final title"))[0]
            self.assertGreater(final_row, fragments[-1][0])
        dates = find_cell_refs(sheet, "Final date")
        self.assertEqual(len(dates), 2)
        self.assertTrue(no_trailing_blank_print_page(sheet, workbook))

    def test_acceptance_large_font_uses_counted_row_slots(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "layout.xlsx"
            with zipfile.ZipFile(KONCEPT_LAYOUT) as source:
                parts = {name: source.read(name) for name in source.namelist()}
            styles = ET.fromstring(parts["xl/styles.xml"])
            font = font_for_style(styles, 2)
            font.find(f"{NS_MAIN}sz").set("val", "36")
            parts["xl/styles.xml"] = ET.tostring(styles)
            with zipfile.ZipFile(path, "w") as target:
                for name, data in parts.items():
                    target.writestr(name, data)
            _, sheet, _ = self.workbook("Wide", template=path)
            ref = find_cell_ref(sheet, "Wide")
            row, _ = quote.parse_cell_ref(ref)
            merges = [m.get("ref") for m in sheet.findall(f"{NS_MAIN}mergeCells/{NS_MAIN}mergeCell")]
            self.assertIn(f"E{row}:I{row + 2}", merges)
            self.assertEqual([sheet.find(f"{NS_MAIN}sheetData/{NS_MAIN}row[@r='{r}']").get("ht")
                              for r in range(row, row + 3)], ["18.7"] * 3)

    def test_real_libreoffice_acceptance_multiline_paint_and_signature_clearance(self):
        if not quote.libreoffice_candidates():
            message = "LibreOffice required for acceptance text paint/clearance proof."
            if os.environ.get("CI", "").lower() in {"1", "true", "yes"}:
                self.fail(message)
            self.skipTest(message)
        import pypdfium2 as pdfium
        import math
        cases = [
            ("default", "We accept the quotation amount and the terms", None,
             ["We accept the quotation amount and the terms"]),
            ("wide-uppercase", "DDDDDD " * 16, None, [("DDDDDD " * 16).strip()]),
            ("plain", "First acceptance\nSecond acceptance\nThird acceptance", None,
             ["First acceptance", "Second acceptance", "Third acceptance"]),
            ("rich", "First acceptance\nSecond acceptance\nThird acceptance",
             "<div>First acceptance</div><div><strong>Second acceptance</strong></div>"
             "<div><em>Third acceptance</em></div>",
             ["First acceptance", "Second acceptance", "Third acceptance"]),
        ]
        cases.append(("selected-font-28", "Large font", "<strong>Large</strong> <em>font</em>", ["Large font"]))
        for case, plain, rich, expected in cases:
            with self.subTest(case=case):
                template = KONCEPT_LAYOUT
                selected_size = 28 if case == "selected-font-28" else None
                if selected_size is not None:
                    temporary = tempfile.TemporaryDirectory()
                    self.addCleanup(temporary.cleanup)
                    template = Path(temporary.name) / "layout.xlsx"
                    with zipfile.ZipFile(KONCEPT_LAYOUT) as source:
                        parts = {name: source.read(name) for name in source.namelist()}
                    styles = ET.fromstring(parts["xl/styles.xml"])
                    for style in (2, 33):
                        font = font_for_style(styles, style)
                        font.find(f"{NS_MAIN}name").set("val", "Arial")
                        font.find(f"{NS_MAIN}sz").set("val", str(selected_size))
                    parts["xl/styles.xml"] = ET.tostring(styles)
                    with zipfile.ZipFile(template, "w") as target:
                        for name, data in parts.items():
                            target.writestr(name, data)
                path, sheet, _ = self.workbook(plain, rich, template=template)
                width = quote.visible_column_width_points(sheet, 5, 9)
                scale = float(sheet.find(f"{NS_MAIN}pageSetup").get("scale", "100")) / 100
                pdf_path = path.with_suffix(".pdf")
                self.assertEqual(quote.libreoffice_pdf_export(path, pdf_path), "libreoffice_exported")
                found = {}
                with pdfium.PdfDocument(str(pdf_path)) as document:
                    for page_number, page in enumerate(document):
                        text = page.get_textpage()
                        characters = [(text.get_text_range(i, 1), i) for i in range(text.count_chars())]
                        normal, indices = [], []
                        for fragment, index in characters:
                            for character in fragment:
                                if character.isspace():
                                    if normal and normal[-1] != " ":
                                        normal.append(" "); indices.append(index)
                                else:
                                    normal.append(character); indices.append(index)
                        normal = "".join(normal)
                        image = page.render(scale=4).to_pil().convert("L")
                        for phrase in expected + ["Synthetic person"]:
                            offset = normal.find(phrase)
                            if offset < 0:
                                continue
                            boxes = []
                            for i, character in enumerate(phrase):
                                if character.isspace():
                                    continue
                                if selected_size is not None:
                                    actual_size = pdfium.raw.FPDFText_GetFontSize(text.raw, indices[offset + i])
                                    self.assertAlmostEqual(actual_size, selected_size * scale, delta=0.2,
                                                           msg="PDF changed the selected acceptance/signature font size.")
                                bounds = text.get_charbox(indices[offset + i])
                                left, bottom, right, top = bounds
                                crop = image.crop((math.floor(left * 4),
                                    math.floor((page.get_height() - top) * 4),
                                    math.ceil(right * 4),
                                    math.ceil((page.get_height() - bottom) * 4)))
                                self.assertTrue(any(value < 180 for value in crop.getdata()),
                                                f"{case}: unpainted acceptance glyph at {i}")
                                crop.close()
                                boxes.append(bounds)
                            self.assertLessEqual(max(b[2] for b in boxes) - min(b[0] for b in boxes),
                                                 width * scale + 1, "Acceptance exceeds its visible block.")
                            found[phrase] = (page_number, min(b[1] for b in boxes),
                                             max(b[3] for b in boxes))
                        image.close()
                        text.close()
                        page.close()
                self.assertEqual(set(found), set(expected + ["Synthetic person"]))
                person_page, _, person_top = found["Synthetic person"]
                for phrase in expected:
                    page, bottom, _ = found[phrase]
                    self.assertEqual(page, person_page)
                    self.assertGreater(bottom, person_top, "Acceptance overlaps signature name.")
                print("Acceptance paint case: " + json.dumps({
                    "case": case, "xlsx_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                    "pdf_sha256": hashlib.sha256(pdf_path.read_bytes()).hexdigest(),
                    "all_expected_glyph_boxes_have_ink": True, "signature_clearance": True}))


class QuantityLayoutTest(unittest.TestCase):
    def line(self, description, quantity, unit, amount):
        price = quote.PriceRow(
            row_number=1,
            section="Synthetic quantities",
            description=description,
            unit_hint=unit,
            cost=100,
            gst_multiplier=1,
            markup=1,
            remark="",
        )
        line = quote.QuoteLine(
            section="Synthetic quantities",
            quantity=quantity,
            unit=unit,
            description=description,
            pricing_keyword=description.lower(),
            display_price="",
            matched_price=price,
            amount=amount,
            match_status="matched",
            match_candidates=[],
        )
        line.pricing_authority = {"variant": "manual", "price_currency": "SGD"}
        return line

    def workbook(self, lines, *, template=KONCEPT_LAYOUT):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        path = Path(temporary.name) / "quotation.xlsx"
        quote.write_quote_layout_xlsx(template, path, commercial_test_brief(), lines)
        with zipfile.ZipFile(path) as archive:
            sheet = ET.fromstring(archive.read("xl/worksheets/sheet1.xml"))
            workbook = ET.fromstring(archive.read("xl/workbook.xml"))
            styles = ET.fromstring(archive.read("xl/styles.xml"))
        return path, sheet, workbook, styles

    def description_row(self, sheet, description):
        ref = find_cell_ref(sheet, description)
        self.assertTrue(ref, f"Description was not written: {description}")
        row, _ = quote.parse_cell_ref(ref)
        return row

    def quantity_fragments(self, sheet, start_row, stop_row):
        values = []
        for cell_node in sheet.iter(f"{NS_MAIN}c"):
            ref = cell_node.attrib.get("r", "")
            if not re.fullmatch(r"B\d+", ref):
                continue
            row, _ = quote.parse_cell_ref(ref)
            value = cell_value(sheet, ref)
            if start_row <= row < stop_row and value:
                values.append((row, value))
        return sorted(values)

    def assert_quantity_text_preserved(self, fragments, expected, numeric_token):
        actual = "".join(value for _, value in fragments)
        self.assertEqual(re.sub(r"\s+", "", actual), re.sub(r"\s+", "", expected))
        self.assertTrue(
            any(numeric_token in value for _, value in fragments),
            f"Numeric token must stay intact in one quantity row: {numeric_token}",
        )

    def assert_quantity_style_preserved(self, sheet, styles, ref):
        style_id = cell_style(sheet, ref)
        self.assertEqual(font_size(font_for_style(styles, style_id)), "13")
        alignment = alignment_for_style(styles, style_id)
        self.assertIsNotNone(alignment)
        self.assertEqual(alignment.attrib.get("horizontal"), "center")

    def test_short_quantity_keeps_original_position_and_style(self):
        _, sheet, _, styles = self.workbook([
            self.line("Short synthetic item", 1, "sqm", 37.5),
        ])

        self.assertEqual(find_cell_ref(sheet, "1 sqm"), "B24")
        self.assertEqual(cell_value(sheet, "B25"), "")
        self.assertEqual(cell_value(sheet, "E24"), "37.5")
        self.assert_quantity_style_preserved(sheet, styles, "B24")

    def test_decimal_integer_and_large_quantities_wrap_without_losing_tokens_or_amounts(self):
        cases = [
            ("Decimal quantity item", 11.5, "m length", 41.25, "11.5 m length"),
            ("Integer quantity item", 24, "square metre panels", 240.5, "24 square metre panels"),
            ("Large quantity item", 123456, "linear display metres", 1234560.75,
             "123456 linear display metres"),
        ]
        lines = [self.line(description, quantity, unit, amount)
                 for description, quantity, unit, amount, _ in cases]
        _, sheet, _, styles = self.workbook(lines)
        description_rows = [self.description_row(sheet, case[0]) for case in cases]
        self.assertTrue(any(right > left for left, right in zip(description_rows, description_rows[1:])))

        wrapped_counts = []
        for index, (description, _, _, amount, expected) in enumerate(cases):
            row = description_rows[index]
            stop_row = description_rows[index + 1] if index + 1 < len(cases) else row + 8
            fragments = self.quantity_fragments(sheet, row, stop_row)
            self.assert_quantity_text_preserved(fragments, expected, str(cases[index][1]))
            self.assertEqual(cell_value(sheet, f"E{row}"), str(amount))
            self.assertTrue(fragments)
            wrapped_counts.append(len(fragments))
            for fragment_row, _ in fragments:
                self.assert_quantity_style_preserved(sheet, styles, f"B{fragment_row}")
            if index + 1 < len(cases):
                self.assertGreaterEqual(
                    description_rows[index + 1] - row,
                    len(fragments) + 1,
                    f"Rows were not reserved for all quantity fragments: {description}",
                )

        self.assertGreater(max(wrapped_counts), 1, "At least one multiword quantity must wrap in the template width.")

    def test_multiline_quantity_moves_as_one_block_at_a_page_boundary(self):
        preceding = [self.line(
            "Boundary positioning predecessor " + "detail " * 5, 1, "sqm", 10.25,
        )]
        preceding.extend(
            self.line(f"Boundary predecessor {index:02d}", 1, "sqm", 10.25)
            for index in range(1, 12)
        )
        boundary_line = self.line(
            "Boundary quantity item", 11.5, "linear metres per display section", 123.75,
        )
        _, sheet, _, _ = self.workbook(preceding + [boundary_line])
        row = self.description_row(sheet, "Boundary quantity item")
        fragments = self.quantity_fragments(sheet, row, row + 12)
        self.assert_quantity_text_preserved(
            fragments, "11.5 linear metres per display section", "11.5",
        )
        self.assertGreaterEqual(len(fragments), 2)
        page_start = quote.continuation_page_start_for_row(row)
        self.assertIsNotNone(page_start)
        self.assertEqual(page_start, quote.next_continuation_page_start(quote.FIRST_PRINT_PAGE_END_ROW))
        self.assertEqual(row, page_start + quote.CONTINUATION_BODY_OFFSET)
        self.assertEqual(quote.continuation_page_start_for_row(fragments[-1][0]), page_start)
        self.assertLessEqual(fragments[-1][0], quote.manual_page_end_for_row(row))
        self.assertEqual(cell_value(sheet, f"E{row}"), "123.75")

    def test_unrepresentable_numeric_quantity_token_is_rejected(self):
        with self.assertRaises(ValueError):
            self.workbook([
                self.line("Oversized numeric token", 10 ** 40, "sqm", 1.0),
            ])

    def test_real_libreoffice_quantity_digits_are_painted_not_only_extractable(self):
        if not quote.libreoffice_candidates():
            message = "LibreOffice required for quantity glyph paint proof; hosted CI must run this regression."
            if os.environ.get("CI", "").lower() in {"1", "true", "yes"}:
                self.fail(message)
            self.skipTest(message)

        import math
        import pypdfium2 as pdfium

        path, _, _, _ = self.workbook([
            self.line("Rendered decimal quantity item", 11.5, "m length", 125.75),
        ])
        pdf_path = path.with_suffix(".pdf")
        self.assertEqual(quote.libreoffice_pdf_export(path, pdf_path), "libreoffice_exported")
        found = False
        with pdfium.PdfDocument(str(pdf_path)) as document:
            for page in document:
                text = page.get_textpage()
                characters = [(text.get_text_range(index, 1), index)
                              for index in range(text.count_chars())]
                normalized, indices = [], []
                for fragment, index in characters:
                    for character in fragment:
                        if character.isspace():
                            if normalized and normalized[-1] != " ":
                                normalized.append(" ")
                                indices.append(index)
                        else:
                            normalized.append(character)
                            indices.append(index)
                normalized_text = "".join(normalized)
                offset = normalized_text.find("11.5")
                if offset < 0:
                    text.close()
                    page.close()
                    continue

                image = page.render(scale=4).to_pil().convert("L")
                for character_index, digit in enumerate("11.5"):
                    bounds = text.get_charbox(indices[offset + character_index])
                    left, bottom, right, top = bounds
                    crop = image.crop((math.floor(left * 4),
                                       math.floor((page.get_height() - top) * 4),
                                       math.ceil(right * 4),
                                       math.ceil((page.get_height() - bottom) * 4)))
                    self.assertTrue(any(pixel < 180 for pixel in crop.getdata()),
                                    f"PDF text contains quantity digit {digit!r} without visible ink.")
                    crop.close()
                image.close()
                text.close()
                page.close()
                found = True
                break

        self.assertTrue(found, "PDF text extraction did not contain the complete 11.5 quantity token.")


class IncludedAmountTextTest(unittest.TestCase):
    """A line priced as Included shows the word Included in the Estimate column; totals still ignore it."""

    def setUp(self):
        self.brief = commercial_test_brief()
        self.priced = quote.QuoteLine(
            "Graphics", 2, "sqm", "Synthetic priced graphics", "", "", None, 200, "matched", [],
        )
        self.included = quote.QuoteLine(
            "Graphics", 1, "lot", "Synthetic included coordination", "", "Included", None, 0.0,
            "included", [], price_mode="Included",
        )

    def test_included_amount_cell_is_text_and_totals_ignore_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            priced_only_path = Path(tmp) / "priced-only.xlsx"
            mixed_path = Path(tmp) / "mixed.xlsx"
            quote.write_quote_layout_xlsx(KONCEPT_LAYOUT, priced_only_path, self.brief, [self.priced])
            quote.write_quote_layout_xlsx(KONCEPT_LAYOUT, mixed_path, self.brief, [self.priced, self.included])
            with zipfile.ZipFile(priced_only_path) as zf:
                priced_only = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
            with zipfile.ZipFile(mixed_path) as zf:
                mixed = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))

        included_row = quote.parse_cell_ref(find_cell_ref(mixed, "Synthetic included coordination"))[0]
        priced_row = quote.parse_cell_ref(find_cell_ref(mixed, "Synthetic priced graphics"))[0]
        amount_cell = cell(mixed, f"E{included_row}")
        self.assertEqual(amount_cell.attrib.get("t"), "inlineStr")
        self.assertIsNone(amount_cell.find(f"{NS_MAIN}f"))
        self.assertEqual(cell_value(mixed, f"E{included_row}"), "Included")
        self.assertEqual(amount_cell.attrib.get("s"), cell(mixed, f"E{priced_row}").attrib.get("s"))
        self.assertAlmostEqual(float(cell_value(mixed, f"E{priced_row}")), 274.0)

        for sheet in (priced_only, mixed):
            total_row = quote.parse_cell_ref(find_cell_ref(sheet, "Total"))[0]
            tax_row = total_row + 1
            grand_row = total_row + 2
            self.assertEqual(worksheet_formulas(sheet), [
                f"SUM(E22:E{total_row - 1})",
                f"ROUND(E{total_row}*0.090000,2)",
                f"SUM(E{total_row}:E{tax_row})",
            ])
            self.assertAlmostEqual(float(cell_value(sheet, f"E{total_row}")), 274.0)
            self.assertAlmostEqual(float(cell_value(sheet, f"E{tax_row}")), 24.66)
            self.assertAlmostEqual(float(cell_value(sheet, f"E{grand_row}")), 298.66)
        self.assertLess(included_row, quote.parse_cell_ref(find_cell_ref(mixed, "Total"))[0])

    def test_included_amount_reads_included_in_text_and_cell_map_outputs(self):
        lines = [self.priced, self.included]
        rows = quote.build_quote_rows(self.brief, lines)
        included_rows = [row for row in rows if any("Synthetic included coordination" in str(value) for value in row)]
        self.assertEqual(len(included_rows), 1)
        self.assertEqual(included_rows[0][-1], "Included")
        self.assertTrue(any(
            "Synthetic included coordination" in line and line.endswith("Included")
            for line in quote.build_pdf_lines(rows)
        ))

        cells = quote.build_pdf_cell_map(self.brief, lines)
        included_cell_rows = [
            row for (row, col), value in cells.items()
            if col == 3 and value == "Synthetic included coordination"
        ]
        self.assertEqual(len(included_cell_rows), 1)
        self.assertEqual(cells[(included_cell_rows[0], 5)], "Included")
        self.assertAlmostEqual(cells[(92, 5)], 274.0)

    def test_diagnostic_csv_keeps_zero_amount_for_included_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "pricing_matches.csv"
            quote.write_match_csv(path, [self.included])
            with path.open(encoding="utf-8", newline="") as f:
                header, row = list(csv.reader(f))
        self.assertEqual(row[header.index("amount")], "0.00")

    def test_lump_sum_section_item_keeps_no_amount_for_included_line(self):
        entries = quote.render_quote_entries([self.included], {"section_pricing": {"Graphics": "section_total"}})
        self.assertEqual(entries[1]["kind"], "item")
        self.assertIsNone(entries[1]["amount"])
        self.assertEqual(entries[0]["amount"], 0.0)
