"""What Quote Basis says about the 3D file's own sizes (#447 rows 3 and 4): the page's rules, run as they ship.

The server's record (webapp/model_intake.py `with_basis_checks`) holds ids and numbers only; the page words it here, from the
lines as they are now. tests.test_design_upload_browser sees the same on a rendered quote."""
import json
import subprocess
import unittest

from tests import test_webapp as fixtures
from webapp import model_intake

PAGE = r"""
const fs = require("fs");
const source = fs.readFileSync("webapp/static/app.js", "utf8");
const take = (name) => {
  const start = source.search(new RegExp(`\\n(?:function ${name}\\(|class ${name} \\{|const ${name} = )`));
  if (start < 0) throw new Error("missing " + name);
  return source.slice(start, source.indexOf(source.slice(start + 1).startsWith("const") ? ";\n" : "\n}\n", start) + 3);
};
const input = JSON.parse(fs.readFileSync(0, "utf8"));
const names = ["isPlainObject", "normalizeUnit", "numberOrNull", "normalizeBasisTag", "normalizedQuantityEstimate", "basisQuantityText",
  "basisQuantityIsEstimate", "basisQuantityIsAsked", "DesignMeasurements", "currentAnalysisFindings"];
const page = new Function("state", names.map(take).join("\n") + `
  return () => ({ findings: currentAnalysisFindings().map((finding) => finding.text),
    measured: state.quoteBasisSections.flatMap((section) => section.lines).filter((line) => DesignMeasurements.ofQuote().measured(line)).map((line) => line.id),
    boothIs: DesignMeasurements.ofQuote().boothIs(state.boothDimensions),
    kept: DesignMeasurements.recordOf(input.record) });`.replace("input.record", JSON.stringify(input.record ?? null)));
console.log(JSON.stringify(input.states.map((state) => page(state)())));
"""


def line(quantity, unit, text="Carpet tile", tag="Include", line_id="L1", **more):
    return {"id": line_id, "text": text, "quantity": quantity, "unit": unit, "tag": tag, **more}


def sized(*measured, unit="sqm", parts="all", basis="size", line_id="L1"):
    return {"line_id": line_id, "parts": parts, "basis": basis, "unit": unit, "measured": list(measured)}


def record(*lines, booth=None, notes=(), parts=(), total=None):
    return {"id": "design-model", "text": "", "sizes_used": True, "booth": booth, "lines": list(lines),
            "notes": [{"code": "x", "text": note} for note in notes],
            "parts_without_line": {"total": len(parts) if total is None else total, "parts": list(parts)}}


def booth(width=None, depth=None, source="known_details", area=None):
    return {"booth_width": width, "booth_depth": depth, "booth_area_sqm": area, "dimension_source": source}


class DesignMeasurementsTest(unittest.TestCase):
    def pages(self, *states, reply=None):
        given = [{"analysisFindings": findings, "boothDimensions": size or {}, "quoteBasisSections": [{"title": title, "lines": lines}]}
                 for findings, lines, size, title in states]
        done = subprocess.run([fixtures.require_node(self), "-e", PAGE], input=json.dumps({"states": given, "record": reply}), text=True,
                              capture_output=True, cwd=fixtures.ROOT, timeout=60, encoding="utf-8")
        self.assertEqual(done.returncode, 0, done.stderr[-3000:])
        return json.loads(done.stdout)

    def says(self, cases):
        """Each case: a name, the quote's one line, the record's entry, and what is said of it ("" for nothing)."""
        shown = self.pages(*[([record(entry)], [row], None, "Flooring") for _name, row, entry, _said in cases])
        for (name, _row, _entry, said), page in zip(cases, shown, strict=True):
            with self.subTest(name):
                self.assertEqual(page["findings"], [said] if said else [])
        return shown

    def test_a_line_that_differs_from_the_file_is_named_with_both_sizes(self):
        carpet = '"Carpet tile" (Flooring)'
        self.says([
            ("other size", line(12, "sqm"), sized(14.2), f"{carpet} has 12 sqm, but the 3D file measures 14.2 sqm. Check it."),
            ("several sides", line(5, "sqm"), sized(3, 6, 14.2),
             f"{carpet} has 5 sqm, but the 3D file measures 3, 6 or 14.2 sqm, depending on the side. Check it."),
            ("two sides", line(5, "sqm"), sized(3, 6), f"{carpet} has 5 sqm, but the 3D file measures 3 or 6 sqm, depending on the side. Check it."),
            ("one of the sides", line(6, "sqm"), sized(3, 6, 14.2), ""),
            ("marked as an estimate", line(14.2, "sqm", quantity_estimate={"quantity": 14.2, "unit": "sqm"}), sized(14.2),
             f"{carpet} is marked Est., but the 3D file measures 14.2 sqm. Check it."),
            ("another count", line(2, "nos", "Counter"), sized(3, unit="nos", basis="count"),
             '"Counter" (Flooring) has 2 nos, but the 3D file has 3. Check it.'),
            ("an estimated count", line(3, "nos", "Counter", quantity_estimate={"quantity": 3, "unit": "nos"}), sized(3, unit="nos", basis="count"),
             '"Counter" (Flooring) is marked Est., but the 3D file has 3 nos. Check it.'),
            ("the same count", line(3, "nos"), sized(3, unit="nos", basis="count"), ""),
            ("a part the file has not", line(2, "nos", "Counter"), sized(parts="none", unit=""),
             '"Counter" (Flooring) names a part that is not in the 3D file. Check that it belongs in the quote.'),
            ("only some of its parts", line(2, "nos", "Counter"), sized(3, parts="some", unit="nos", basis="count"),
             '"Counter" (Flooring) names a part that is not in the 3D file. Check that it belongs in the quote.'),
            ("left out with an X", line(12, "sqm", tag="Exclude"), sized(14.2), ""),
            ("another unit", line(12, "nos"), sized(14.2), ""),
            ("no quantity yet", line(None, "sqm"), sized(14.2), ""),
            ("a line the record does not know", line(12, "sqm", line_id="L9"), sized(14.2), ""),
            ("a long name", line(12, "sqm", "Carpet " * 30), sized(14.2),
             f'"{("Carpet " * 30)[:117].rstrip()}..." (Flooring) has 12 sqm, but the 3D file measures 14.2 sqm. Check it.'),
        ])

    def test_near_sizes_are_neither_marked_nor_named(self):
        shown = self.says([
            ("rounded", line(14, "sqm"), sized(14.1), ""),
            ("near", line(14, "sqm"), sized(14.5), ""),
            ("5 cm", line(0.25, "m run"), sized(0.3, unit="m run"), ""),
            ("25 cm is not 30 cm in cm", line(20, "cm"), sized(30, unit="cm"), '"Carpet tile" (Flooring) has 20 cm, but the 3D file measures 30 cm. Check it.'),
            ("4 cm in mm", line(260, "mm"), sized(300, unit="mm"), ""),
        ])
        self.assertEqual([page["measured"] for page in shown], [["L1"], [], [], [], []])

    def test_only_a_size_of_the_file_has_the_mark(self):
        shown = self.pages(*[([record(entry)], [row], None, "Flooring") for row, entry in (
            (line(14.2, "sqm"), sized(3, 14.2)),
            (line(14.2, "sqm", quantity_estimate={"quantity": 14.2, "unit": "sqm"}), sized(14.2)),  # Est. wins
            (line(3, "nos"), sized(3, unit="nos", basis="count")),
            (line(14.2, "sqm"), sized(14.2, parts="some")),  # it also names a part the file has not
            (line(14.2, "sqm", line_id="typed", source_line_item_id="L1"), sized(14.2)),
        )])
        self.assertEqual([page["measured"] for page in shown], [["L1"], [], [], [], ["typed"]])

    def test_the_booth_size_follows_the_size_the_quote_has(self):
        design = {"width": 10, "depth": 6}
        said = "The booth size here is 9m x 6m, but the 3D file measures 10m x 6m. Check which is right."
        cases = [
            ("another size", booth(9, 6), said, False),
            ("the same", booth(10, 6), "", True),
            ("the other way round", booth(6, 10), "", True),
            ("near", booth(10.3, 6), "", False),
            ("only an area", booth(area=54), "The booth size here is 54 sqm, but the 3D file measures 10m x 6m. Check which is right.", False),
            ("only the same area", booth(area=60), "", True),
            # Not known is the app's own word for it, never the file's: what the file measured is said (PR 861 G2 M1).
            ("the app's default size", booth(6, 6, source="default"),
             "The booth size here is 6m x 6m, but the 3D file measures 10m x 6m. Check which is right.", False),
            ("no size known", {}, "", False),
        ]
        shown = self.pages(*[([record(booth=design)], [], size, "") for _name, size, _said, _is in cases],
                           ([record()], [], booth(9, 6), ""))
        for (name, _size, text, same), page in zip([*cases, ("the file gives no booth", None, "", False)], shown, strict=True):
            with self.subTest(name):
                self.assertEqual((page["findings"], page["boothIs"]), ([text] if text else [], same))

    def test_parts_without_a_line_and_the_files_notes(self):
        named = [{"type": "counter", "label": "Reception"}, {"type": "wall", "label": "Back"}, {"type": "door", "label": ""}]
        many = [{"type": "plinth", "label": str(number)} for number in range(12)]
        shown = self.pages(
            ([record(parts=named)], [], None, ""), ([record(parts=named[:1])], [], None, ""), ([record(parts=many, total=14)], [], None, ""),
            ([record(notes=["Three parts have no size.", "The unit is not in the file."])], [], None, ""),
            ([{"id": "other", "text": "Another finding"}], [], booth(9, 6), ""))
        self.assertEqual([page["findings"] for page in shown], [
            ["3 parts of the 3D file have no line from the analysis: counter, Reception; wall, Back; door. Check whether they should be quoted."],
            ["One part of the 3D file has no line from the analysis: counter, Reception. Check whether it should be quoted."],
            ["14 parts of the 3D file have no line from the analysis: " + "; ".join(f"plinth, {number}" for number in range(10))
             + "; and 4 more. Check whether they should be quoted."],
            ["About the 3D file: Three parts have no size. The unit is not in the file."],
            ["Another finding"],
        ])

    def test_the_record_is_kept_without_its_words_and_an_answer_without_one_keeps_none(self):
        answer = {**record(sized(14.2), booth={"width": 10, "depth": 6}), "text": "internal words", "more": "left out"}
        kept, none = (self.pages(([], [], None, ""), reply=reply)[0]["kept"] for reply in (answer, None))
        self.assertEqual(kept, [{key: value for key, value in {**answer, "text": ""}.items() if key != "more"}])
        self.assertEqual(none, [])
        self.assertEqual(kept[0]["id"], model_intake.DESIGN_RECORD_ID)


if __name__ == "__main__":
    unittest.main()
