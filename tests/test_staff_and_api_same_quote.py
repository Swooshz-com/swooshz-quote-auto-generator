"""One large picture, one Known details text and one AI reply, quoted by staff over the app's own routes and by an API
caller through the real quote steps (#390 row 2): the AI is asked the same, and the same lines reach the staff Excel and the
API quote's, at the same price (#334).

What is compared is made by the app's own code. Stand-ins: the network call to the AI, the sign-in and permission checks (staff
have a made-up session, and the API's caller is always let in), the check of the address a request is sent to (off), the
database (a SQLite file, not PostgreSQL), the object storage, the API's stores of pictures and files, and the API's job
registry, which takes every job; the test starts each job itself. The API quote starts from a stored picture, not
from an upload, and is handed its customer details. All data is made up. Not compared: the page's own Project management
fee and Waste disposal rows, which an API quote does not have, and the totals, which differ only when staff price one of them.
"""
import base64
import copy
import csv
import io
import json
import random
import unittest

from PIL import Image

from tests import quote_steps_support as sup
from tests import test_webapp as existing
from tests.gateway_test_support import FixtureHttpResponse, responses_envelope
from tests.test_libreoffice_workbook_values import workbook_cells
from tests.test_staff_paths_unchanged import StaffPaths

s = sup.s
QUOTE = "quote-same-input"
KNOWN_DETAILS = "Booth is 36 sqm, open on 2 sides. Keep the hanging sign under 5 m."
LATER = "Price to be discussed"
# id: the AI's words, the pricing item it names, quantity, unit, and the line of the staff Excel. A priced size is a number
# there, its unit only the cell's format; 12.5 sqm at 20.00 make 250.00.
LINES = {"panels": ("Workspace printed graphics", "workspace-row", 12.5, "sqm", ("Workspace printed graphics", "12.5", "250.0")),
         "platform": ("Synthetic raised platform", None, 36, "sqm", ("Synthetic raised platform", "36 sqm", LATER)),
         "sign": ("[ Hanging ring sign ] - fabric, two sided", None, 1, "lot", ("Hanging ring sign - fabric, two sided", "1 lot", LATER)),
         "stools": ("Bar stools, white seat", None, 4, "nos", ("Bar stools, white seat", "4 nos", LATER))}
ROW_ITEMS = {}  # {line id: the item its row names}, where that is not the line's own


def large_picture():
    """A photo of over 10 MB: noise, which no format makes smaller."""
    (width, height), stream = (2000, 1750), io.BytesIO()
    Image.frombytes("RGB", (width, height), random.Random(0).randbytes(width * height * 3)).save(stream, format="PNG", compress_level=1)
    return stream.getvalue()


def lines_of(rows):
    """What both quotes say of each line: its id, section, words, quantity, unit, price and whether its price comes later."""
    return [(row["source_basis_line_id"], row["section"], row["description"], row["quantity"], row["unit"], row.get("unit_price_override"),
             bool(row.get("deferred_pricing"))) for row in rows]


class StaffAndApiSameQuoteTest(unittest.TestCase):
    def setUp(self):
        self.world = self.enterContext(sup.composed_world())
        self.fixture = self.world.fixture
        self.picture, self.requests, self.workbook, self.made = large_picture(), [], None, []
        self.fixture.generator.side_effect = self.generator
        self.routes = StaffPaths()
        self.routes.fixture = self.fixture
        self.enterContext(sup.real_provider_path(self.world, self.answer))

    def generator(self, command, **kwargs):
        """The real workbook generator; keeps the size it read of each line, and its Excel."""
        done = sup.real_generator(command, **kwargs)
        folder = sup.Path(command[command.index("--out") + 1])
        with (folder / "pricing_matches.csv").open(encoding="utf-8", newline="") as stream:
            self.made.append({row["source_basis_line_id"]: row["quantity"] for row in csv.DictReader(stream)})
        self.workbook = next((path.read_bytes() for path in folder.glob("*.xlsx")), None)
        return done

    def answer(self, request):
        self.requests.append(json.loads(request.data))
        lines = [{"id": line_id, "tag": "Confirm", "text": words, "confidence_pct": 95, "quantity": quantity, "unit": unit,
                  "pricing_keyword": item} for line_id, (words, item, quantity, unit, _) in LINES.items()]
        rows = [{"source_basis_line_id": line["id"], "section": "Graphics", "description": line["text"], "quantity": line["quantity"],
                 "unit": line["unit"], "pricing_keyword": ROW_ITEMS.get(line["id"], line["pricing_keyword"]) or "", "price_mode": "Priced", "display_price": None}
                for line in lines]
        reply = {"project": {"booth_width": 6, "booth_depth": 6}, "analysis_findings": [], "line_items": rows,
                 "quote_basis_sections": [{"id": "graphics", "title": "Graphics", "lines": lines}]}
        return FixtureHttpResponse(responses_envelope(self.requests[-1]["model"], json.dumps(reply)))

    # Staff, over the app's own routes

    def call(self, method, path, body=None):
        status, answer = self.routes.call(method, path, body)
        self.assertEqual(status, 200, answer[:900])
        return json.loads(answer)

    def saved(self, request, version=None):
        """The quote saved as the page saves it; the request the page sends next."""
        def current():
            return self.call("GET", f"/api/quote-sessions/{QUOTE}")["quote_session"]["draft_version"]
        self.call("POST", "/api/quote-sessions", {**request, "expected_draft_version": current() if version is None else version})
        return {**request, "expected_draft_version": current()}

    def job(self, kind, request):
        answers = {}
        self.routes.job(answers, kind, {"type": kind, "payload": request, "job_id": f"job-same-input-{kind}"})
        self.assertIn(f"{kind}: poll", answers, answers)
        return json.loads(answers[f"{kind}: poll"][1])

    def staff_rows(self):
        """Staff analyse, tick every line and take each "Price to be discussed" offer, then make the Excel."""
        request = copy.deepcopy(self.fixture.payload)
        request["project"]["known_details"] = KNOWN_DETAILS
        request["images"] = [{"name": "render-1.png", "type": "image/png",
                              "data_url": "data:image/png;base64," + base64.b64encode(self.picture).decode("ascii")}]
        request["quote_session"]["session_id"] = QUOTE
        drafted = self.job("draft", self.saved(request, version=""))["result"]
        self.assertEqual(drafted["status"], "drafted", drafted)
        request.update({key: drafted[key] for key in ("line_items", "quote_basis_sections", "pricing_analysis_seal")})
        offers = {row["source_basis_line_id"]: row["unmatched_pricing_offer"] for row in request["line_items"]
                  if row.get("unmatched_pricing_offer")}
        for line in (line for section in request["quote_basis_sections"] for line in section["lines"]):
            line.update({"tag": "Custom", "custom_pricing": True, "custom_confirmed": True} if line["id"] in offers else {"tag": "Include"})
        for row in request["line_items"]:
            if row["source_basis_line_id"] in offers:
                row["deferred_pricing"] = offers[row["source_basis_line_id"]]
        sync = existing.WebappServerTest()._ledger_sync
        request["line_items"] = self.call("POST", "/api/line-items/normalize", self.saved(sync(request)))["line_items"]
        done = self.job("generate", self.saved(sync(request)))
        self.assertEqual(done["status"], "completed", done)
        return request["line_items"]

    def api_rows(self):
        """The same input as one straight-through API quote."""
        self.workbook = None
        quote = self.world.create(self.world.straight(), design=self.picture, notes=KNOWN_DETAILS)
        self.assertTrue(self.world.runner.run_once())
        return self.world.request(quote.request_id).json("priced_json")["line_items"]

    def printed(self):
        """The lines of the Excel made last: words, size and amount."""
        cells = {ref: text for ref, (text, _) in workbook_cells(self.workbook).items()}
        numbered = [ref[1:] for ref, text in cells.items() if ref[0] == "A" and cells.get("E" + ref[1:]) and text != "Pos."]
        return [tuple(cells.get(column + number) for column in "CBE") for number in numbered]

    def test_the_ai_is_asked_the_same_and_the_same_lines_reach_the_staff_excel_and_the_api_quote(self):
        staff = lines_of(self.staff_rows())
        printed = self.printed()
        api = lines_of(self.api_rows())

        [asked, asked_by_api] = self.requests
        self.assertEqual(asked, asked_by_api)
        parts = asked["input"][0]["content"]
        [sent] = [part["image_url"] for part in parts if part["type"] == "input_image"]
        self.assertGreater(len(self.picture), 10_000_000)
        self.assertLessEqual(len(base64.b64decode(sent.split(",", 1)[1])), s.MAX_AI_IMAGE_BYTES)
        self.assertIn(f'"staff_confirmed_facts": {json.dumps(KNOWN_DETAILS)}', "".join(part.get("text", "") for part in parts))

        self.assertEqual([(row[0], *row[3:]) for row in staff], [(line_id, quantity, unit, None if item is None else 20.0, item is None)
                                                                 for line_id, (_, item, quantity, unit, _) in LINES.items()])
        self.assertEqual(api, staff)
        self.assertEqual(printed, [excel for *_, excel in LINES.values()])
        self.assertEqual(self.printed(), printed)  # The API quote's own Excel.
        # What the workbook generator read of each line, for the staff Excel and for the API quote.
        [made, made_for_api] = self.made
        self.assertEqual(made_for_api, made)


if __name__ == "__main__":
    unittest.main()
