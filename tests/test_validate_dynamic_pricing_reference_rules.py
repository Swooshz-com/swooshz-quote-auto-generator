"""#446 S5: the dynamic pricing rules guard also scans industry trade know-how packs."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from scripts import validate_dynamic_pricing_reference_rules as guard

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PACK_FILE = "templates/trade-know-how/synthetic.json"


def write(root, relative, document):
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document, indent=2), encoding="utf-8")
    return path


def pack(general, duplicates=("Count each physical object once.",)):
    return {"schema_version": 1, "id": "synthetic", "label": "synthetic booths",
            "general_tips": list(general), "duplicate_tips": list(duplicates)}


class TradePackGuardTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        write(self.root, "tests/fixtures/quote-generator/pricing-references/synthetic-ref/pricing-catalog.json", {
            "schema_version": 1, "currency": "SGD", "items": [{
                "id": "synthetic-floors-synthetic-carpet-tile", "section": "Synthetic Floors",
                "description": "sqm synthetic carpet tile", "aliases": ["synthetic carpet"],
            }],
        })
        write(self.root, "tests/fixtures/quote-generator/profiles/synthetic-profile/profile.json", {
            "id": "synthetic-profile", "label": "Synthetic Fixture Template",
            "quote_detail_presets": [{"id": "default", "name": "Default",
                                      "details": {"company": {"name": "Synthetic Quote Company Pte Ltd"}}}],
        })

    def errors_for(self, document):
        write(self.root, PACK_FILE, document)
        return guard.scan(self.root)

    def line_of(self, needle):
        lines = (self.root / PACK_FILE).read_text(encoding="utf-8").splitlines()
        return next(number for number, line in enumerate(lines, start=1) if needle in line)

    def test_general_pack_passes(self):
        self.assertEqual(self.errors_for(pack([
            "Count light fittings one by one; a curved run is measured along the curve.",
            "The default finish is the one the design shows.",
        ])), [])

    def test_each_banned_pack_content_names_file_and_line(self):
        cases = {
            "catalogue id": ("Use synthetic-floors-synthetic-carpet-tile for floors.",
                             "names a pricing reference or profile id"),
            "id-shaped token": ("Price floors from floor-finish-row-12.", "holds an id-shaped token"),
            "arrow mapping": ("carpet -> floor finish row", "holds a word-to-row mapping"),
            "quoted mapping": ("'canopy': 'fascia board'", "holds a word-to-row mapping"),
            "maps to": ("A plinth maps to the counter row.", "holds a word-to-row mapping"),
            "catalogue description": ("Quote the sqm synthetic carpet tile first.",
                                      "names a pricing row, fixture, profile or company"),
            "catalogue alias": ("Synthetic carpet is a floor.", "names a pricing row, fixture, profile or company"),
            "profile label": ("As in the Synthetic Fixture Template quotes.",
                              "names a pricing row, fixture, profile or company"),
            "company name": ("Synthetic Quote Company Pte Ltd prefers vinyl.",
                             "names a pricing row, fixture, profile or company"),
            "banned source literal": ("Never use REFERENCE_SECTION_ALIASES.", "hardcoded reference section alias map"),
        }
        for case, (tip, message) in cases.items():
            with self.subTest(case=case):
                errors = self.errors_for(pack(["A general tip.", tip]))
                expected = f"{PACK_FILE}:{self.line_of(tip)}: "
                self.assertTrue(any(error.startswith(expected) and message in error for error in errors), errors)

    def test_schema_breaks_are_reported(self):
        for case, document in {
            "nested map": {**pack(["A tip."]), "general_tips": [{"carpet": "synthetic-floors-synthetic-carpet-tile"}]},
            "extra key": {**pack(["A tip."]), "row_hints": {"carpet": "floor"}},
            "wrong id": {**pack(["A tip."]), "id": "other"},
        }.items():
            with self.subTest(case=case):
                errors = self.errors_for(document)
                self.assertTrue(any(error.startswith(f"{PACK_FILE}:1: trade know-how pack schema:") for error in errors),
                                errors)

    def test_repository_passes_and_script_exits_by_result(self):
        self.assertEqual(guard.scan(), [])
        clean = subprocess.run([sys.executable, "scripts/validate_dynamic_pricing_reference_rules.py"],
                               cwd=PROJECT_ROOT, capture_output=True, text=True, check=False)
        self.assertEqual(clean.returncode, 0, clean.stdout + clean.stderr)

    def test_script_fails_on_a_bad_pack(self):
        self.errors_for(pack(["Use synthetic-floors-synthetic-carpet-tile for floors."]))
        bad = subprocess.run(
            [sys.executable, "-c",
             "import sys; from pathlib import Path; sys.path.insert(0, sys.argv[1]);"
             "from scripts import validate_dynamic_pricing_reference_rules as g;"
             "g.PROJECT_ROOT = Path(sys.argv[2]); raise SystemExit(g.main())",
             str(PROJECT_ROOT), str(self.root)],
            capture_output=True, text=True, check=False)
        self.assertEqual(bad.returncode, 1, bad.stdout + bad.stderr)
        self.assertIn(f"- {PACK_FILE}:", bad.stdout)


if __name__ == "__main__":
    unittest.main()
