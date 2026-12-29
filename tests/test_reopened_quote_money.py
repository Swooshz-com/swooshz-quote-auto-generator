"""A changed quantity, followed to the Excel: save, change, save, reopen, then generate from the reopened quote only.

It runs in SGD, the currency of its prices, at exchange rate 1 and saved with 1.3499, which counts as 1 there, and in USD
at 1.3499, so a reopened database quote that lost its rate turns it red. Every figure is written here and worked by hand
beside it, never taken from the app's own price reader or totals.
"""
import copy
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests import test_webapp as existing
from tests.test_quote_template_render import cached_formula_values, custom_template, workbook_summary

webapp = existing.webapp


# Carpet 14.40 a sqm, 3 then 5 sqm; rigging 30.80 a point, 2 points; GST 9%. The rate column is the unit price times the
# exchange rate, rounded to cents, and each line's amount is its quantity times that.
# 3 x 14.40 + 2 x 30.80 = 43.20 + 61.60 = 104.80; GST 9.432, so 9.43; together 114.23.
# At 5 sqm: 72.00 + 61.60 = 133.60; GST 12.024, so 12.02; together 145.62.
AT_ONE = (1, {"first": (104.80, 9.43, 114.23), "changed": (133.60, 12.02, 145.62)},
          [("sqm synthetic carpet tile", "5", "sqm", 14.40, 72.00), ("nos. synthetic rigging point", "2", "nos", 30.80, 61.60)])
# The quote's currency, the rate it is saved with, then the rate it counts at, its totals and its Excel rows.
CASES = (
    ("SGD", 1, *AT_ONE),
    ("SGD", 1.3499, *AT_ONE),
    # Rates: 14.40 x 1.3499 = 19.43856, so 19.44; 30.80 x 1.3499 = 41.57692, so 41.58.
    # 3 x 19.44 = 58.32; 2 x 41.58 = 83.16; together 141.48; GST 12.7332, so 12.73; together 154.21.
    # At 5 sqm: 97.20; 97.20 + 83.16 = 180.36; GST 16.2324, so 16.23; together 196.59.
    ("USD", 1.3499, 1.3499, {"first": (141.48, 12.73, 154.21), "changed": (180.36, 16.23, 196.59)},
     [("sqm synthetic carpet tile", "5", "sqm", 19.44, 97.20), ("nos. synthetic rigging point", "2", "nos", 41.58, 83.16)]),
    # The rate counts with all its decimals; the Dashboard shows four of them.
    # Rates: 14.40 x 0.73915 = 10.64376, so 10.64; 30.80 x 0.73915 = 22.76582, so 22.77.
    # 3 x 10.64 = 31.92; 2 x 22.77 = 45.54; together 77.46; GST 6.9714, so 6.97; together 84.43.
    # At 5 sqm: 53.20; 53.20 + 45.54 = 98.74; GST 8.8866, so 8.89; together 107.63.
    ("USD", 0.73915, 0.7391, {"first": (77.46, 6.97, 84.43), "changed": (98.74, 8.89, 107.63)},
     [("sqm synthetic carpet tile", "5", "sqm", 10.64, 53.20), ("nos. synthetic rigging point", "2", "nos", 22.77, 45.54)]),
)


class ReopenedQuoteMoneyTest(unittest.TestCase):
    def test_a_changed_quantity_is_in_the_excel_made_from_the_reopened_quote(self):
        for currency, saved_rate, rate, saved_totals, excel_rows in CASES:
            with self.subTest(currency=currency, exchange_rate=saved_rate):
                saved, rows, totals = self.reopen_to_excel(currency, saved_rate)
                for name, expected in (("first save", saved_totals["first"]), ("second save", saved_totals["changed"]),
                                       ("reopened", saved_totals["changed"])):
                    self.assertEqual(saved[name], (rate, *expected), name)
                # Every row with an amount, whole: description, quantity, unit, rate, amount.
                self.assertEqual(rows, excel_rows)
                # The Excel's own three totals.
                self.assertEqual(totals, list(saved_totals["changed"]))

    def reopen_to_excel(self, currency, rate):
        """Save at 3 sqm, change to 5, save, reopen, and generate from the reopened quote only.

        Returns each save's (rate, subtotal, tax, grand total), the Excel rows that have an amount, and its totals."""
        # Database storage as on live, the HTTP save and reopen, the real generator, and a quote template with a rate
        # column, so each row can be read whole.
        fixture = existing.WebappServerTest()
        catalog = json.loads(existing.KONCEPT_CATALOG.read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory(dir=existing.test_temp_root()) as tmp:
            root = Path(tmp)
            database_url = f"sqlite:///{(root / 'reopened.sqlite3').as_posix()}"
            env = existing.isolated_env(
                APP_MODE="local", USER_TYPE="admin", SESSION_SECRET="test-session-secret-reopened-quantity",
                SQAG_STORAGE_MODE="database", SQAG_ARTIFACT_STORAGE_MODE="database", SQAG_DATABASE_URL=database_url,
                QUOTE_DATA_ROOT=str(root / "data"))
            with mock.patch.dict(os.environ, env, clear=True):
                webapp.apply_sqag_storage_migrations(database_url)
                admin = webapp.app_storage_for_auth_session(
                    fixture.platform_auth_session("workspace-reopened", membership_role="admin", user_id="reopened-admin"))
                admin.save_pricing_reference(webapp.normalize_pricing_reference_payload({
                    "id": "reopened-pricing", "label": "Synthetic Reopened Pricing", "currency": "SGD",
                    "items": copy.deepcopy(catalog["items"])}))
                template = webapp.QuoteTemplateStore(admin).create(custom_template())
                admin.set_pricing_reference_quote_template("reopened-pricing", template["id"])
                owner = fixture.platform_auth_session("workspace-reopened", membership_role="operator", user_id="reopened-owner")
                owner_storage = webapp.app_storage_for_auth_session(owner)
                owner_storage.save_profile(existing.workspace_profile_with_layout("reopened-profile"))
                detail = owner_storage.pricing_reference_detail("reopened-pricing", source="company")
                basis = {"currency": "SGD", "source": "company", "id": "reopened-pricing", "digest": detail["digest_sha256"]}
                base = existing.valid_payload()
                base.update(profile_id="reopened-profile", profile_source="company", pricing_reference_id="reopened-pricing",
                            pricing_reference_source="company",
                            pricing_reference={"id": "reopened-pricing", "source": "company", "currency": "SGD"})
                request, _ = fixture._ledger_analysis([
                    ("carpet-row", "Floors", "Synthetic carpet tile flooring across the full booth footprint", 3, "sqm", fixture.LEDGER_CARPET),
                    ("rigging-row", "Structures", "Synthetic rigging point above the stand", 2, "nos",
                     "synthetic-structures-synthetic-rigging-point"),
                ], session_id="quote-reopened-quantity", auth_session=owner, payload=base)
                # The Customer step's details, as the browser saves them with the quote.
                details = existing.recovered_convergence_payload(exchange_rate=rate)["quote_session"]["draft_state"]["quoteDetails"]
                details["currency"] = currency
                # A browser saves the logo as a file and keeps its key here; the data comes back for the Excel below.
                details["company"].pop("logo_data_url", None)
                details["company"]["logo_session_file_key"] = "synthetic-logo-key"
                details["commercial_snapshot"]["pricing_basis"] = basis
                details["commercial_snapshot"]["presence"] = {
                    key: "captured" if webapp.quote_commercial_value_is_present(value) else "intentional_empty"
                    for key, value in webapp.quote_commercial_snapshot_raw_values(details).items()}
                request["quote_session"]["draft_state"]["quoteDetails"] = details
                for row_id in ("carpet-row", "rigging-row"):
                    fixture._ledger_line(request, row_id)["tag"] = "Include"
                fixture._ledger_sync(request)
                cookie = f"{webapp.SESSION_COOKIE_NAME}={webapp.signed_cookie_value(owner)}"
                headers = {"Cookie": cookie, webapp.configured_csrf_header_name(): webapp.csrf_token_for_cookie_header(cookie)}
                path = "/api/quote-sessions/quote-reopened-quantity"
                with existing.LocalRunnerServer() as runner:
                    first = fixture._ledger_post(runner, headers, "/api/quote-sessions", request)
                    self.assertEqual(first["status"], 200, first["text"][-800:])
                    edited = copy.deepcopy(request)
                    [edited_row] = [row for row in edited["line_items"] if row["source_basis_line_id"] == "carpet-row"]
                    edited_row["quantity"] = fixture._ledger_line(edited, "carpet-row")["quantity"] = 5
                    fixture._ledger_sync(edited)
                    edited["expected_draft_version"] = first["body"]["quote_session"]["draft_version"]
                    second = fixture._ledger_post(runner, headers, "/api/quote-sessions", edited)
                    self.assertEqual(second["status"], 200, second["text"][-800:])
                    reopened = fixture.http_json(runner, "GET", path, headers=headers)
                    self.assertEqual(reopened["status"], 200, reopened["text"][-800:])
                saved = {}
                for name, answer in (("first save", first), ("second save", second), ("reopened", reopened)):
                    commercials = answer["body"]["quote_session"]["commercials"]
                    saved[name] = tuple(commercials[key] for key in ("exchange_rate", "subtotal", "tax_amount", "grand_total"))
                # `request` still says 3: only the reopened quote can bring the 5.
                restored = fixture._ledger_reopened(request, reopened)
                restored["quote_session"]["draft_state"]["quoteDetails"]["company"]["logo_data_url"] = existing.SANITIZED_LOGO_DATA_URL
                result = webapp.run_quote_job(restored, output_root=root / "out", tmp_root=root / "tmp", auth_session=owner)
                self.assertEqual(result["status"], "completed", result)
                xlsx = Path(result["output_dir"]) / "quotation.xlsx"
                cells = {ref: value for ref, (value, _) in workbook_summary(xlsx)["cells"].items()}
                totals = cached_formula_values(xlsx)
        rows = [tuple(cells[f"{column}{row}"][1] for column in "ABCDE")
                for row in sorted(int(ref[1:]) for ref, (kind, _) in cells.items() if ref[0] == "E" and kind == "number")]
        return saved, rows, [totals[ref] for ref in sorted(totals)]


if __name__ == "__main__":
    unittest.main()
