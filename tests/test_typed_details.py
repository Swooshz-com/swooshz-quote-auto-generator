"""A quote date or header logo that no Excel can hold is asked for again.

The page's own functions run in node, the server's in Python. Made-up data only."""
import base64
import copy
import unittest

from tests import test_webapp as fixtures
from tests.test_error_codes import run_page
from webapp import server

JPEG = fixtures.synthetic_image("JPEG")
PNG = fixtures.SANITIZED_LOGO_DATA_URL
NO_PICTURE = "data:image/png;base64," + base64.b64encode(b"GIF89a made-up words, no picture").decode("ascii")


class QuoteDateTest(unittest.TestCase):
    ASKED = "Quote date with a year from 2000 to 2099"
    DATES = {"2026-06-06": [], "2000-01-01": [], "2099-12-31": [], "": ["Quote date"], "0027-06-06": [ASKED], "1999-12-31": [ASKED],
             "2100-01-01": [ASKED], "20270-06-06": [ASKED], "202706-06-06": [ASKED]}

    def test_the_server_asks_for_a_year_that_can_be_meant(self):
        for date, asked in self.DATES.items():
            with self.subTest(date=date):
                payload = {**fixtures.valid_payload(), "quote_date": date}
                self.assertEqual(server.quote_detail_missing_fields(payload), asked)

    def test_the_customer_step_asks_the_same(self):
        """Next stays off, and its hover text names it, until the year is right."""
        said = run_page(self, r"""
const filled = { value: "made up" };
console.log(JSON.stringify(input.map((date) => load([], ["missingCustomerFields"], {
  elements: { ...Object.fromEntries(["clientName", "clientAttention", "clientTitle", "clientAddress", "projectTitle", "showName", "projectNumber"].map((name) => [name, filled])),
    quoteDate: { value: date } },
  syncRichTextSources() {}, splitLines: (text) => [text], currentPricingReference: () => ({}), pendingPricingReference: () => null, exchangeRateIsMissing: () => false,
}, "missingCustomerFields")())));
""", list(self.DATES))
        self.assertEqual(dict(zip(self.DATES, said, strict=True)), self.DATES)

    def test_no_excel_is_made_with_the_year_27(self):
        errors = server.validate_generation_payload({**fixtures.valid_payload(), "quote_date": "0027-06-06"})
        self.assertTrue(any(self.ASKED in error for error in errors), errors)


class HeaderLogoTest(unittest.TestCase):
    ASKED = "Header logo in PNG or JPEG"

    def missing(self, logo):
        payload = copy.deepcopy(fixtures.valid_payload())
        payload["company"]["logo_data_url"] = logo
        return server.quote_detail_missing_fields(payload)

    def test_the_server_asks_for_a_picture_in_place_of_a_file_that_is_none(self):
        for logo, asked in {PNG: [], JPEG: [], "": ["Header logo"], NO_PICTURE: [self.ASKED], "data:image/png;base64,!": [self.ASKED],
                            "data:image/png;base64,\u00e9\u00e9\u00e9\u00e9": [self.ASKED],
                            "no data": [self.ASKED]}.items():
            with self.subTest(logo=logo[:40]):
                self.assertEqual(self.missing(logo), asked)

    def test_the_page_reads_the_type_from_the_file_not_from_its_name(self):
        renamed = JPEG.replace("image/jpeg", "image/png")
        self.assertNotEqual(renamed, JPEG)
        said = run_page(self, 'console.log(JSON.stringify(input.map(load([], ["pictureLogoDataUrl"], {}, "pictureLogoDataUrl"))));',
                        [PNG, JPEG, renamed, NO_PICTURE, "", "data:image/png;base64,"])
        self.assertEqual(said, [PNG, JPEG, JPEG, "", "", ""])

    def test_a_chosen_file_that_is_no_picture_leaves_the_logo_and_says_why(self):
        said = run_page(self, r"""
const start = source.indexOf('elements.headerLogoInput.addEventListener("change", ');
const handler = source.slice(source.indexOf("async () => {", start), source.indexOf("\n  }));\n", start) + 4);
(async () => {
  const shown = [];
  const event = { target: { files: [{ name: "logo.png", type: "image/png", size: 40 }], value: "logo.png" } };
  const state = { headerLogo: { name: "old.png" } };
  const nothing = () => {};
  const run = load(["PROFILE_LOGO_REFUSAL"], ["pictureLogoDataUrl"], { state, event, quoteCompanyPresentationSignature: nothing, renderMessages: nothing,
    profileLogoFileRefusal: () => "", readChosenFile: async () => ({ dataUrl: input, contentFingerprint: "x" }),
    renderPresetStatus: nothing, showFileRefusal: (...said) => shown.push(said) }, handler);
  await run();
  console.log(JSON.stringify([state.headerLogo.name, event.target.value, shown]));
})().catch((error) => { console.error(error); process.exit(1); });
""", NO_PICTURE)
        self.assertEqual(said, ["old.png", "", [["Use a PNG or JPEG logo of 2 MB or less.", "UNSUPPORTED_MEDIA"]]])


if __name__ == "__main__":
    unittest.main()
