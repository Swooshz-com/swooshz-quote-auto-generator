"""Catalogue price grants for a quote service's price job (#334, INT-SQAG-202612140022, PR 561 G2 L1).

A row keeps a catalogue price only while the server grants that row, catalogue item and reference
(`line_items_with_pricing_ledger`). A staff quote keeps its grants in its quote session's ledger; a
service request has no session, so its price job issues them and keeps them with the rows it priced.
The export that follows holds the same grants, on the same price list.

Which rows the analysis matched, to which item id and in which unit, is read from the seal the server
put on the draft. On the price list of the analysis a line gets the price of that very item, the one
staff are shown. On any other list an item id proves nothing: two lists can use one id for different
items. There the line's item is the one with the section, name and remarks of the item it was matched
to, which the seal knows by a digest (`catalog_item_wording_digest`), sold in the same unit. The line
gets its price where a staff selection of it would pass (`pricing_selection_compatibility_refusal`).
Several items alike in all of that are one offer at one price; at two prices, or where the line's
words leave open whether they mean it on that list (`items_a_line_may_mean`), a person has to choose.
So has one where an item of that wording is now listed only in another unit, or where the seal is
older than the digest. A line whose item the list no longer has, also because its section, name or
remarks were edited, loses it and is measured in its own unit again, so the price step can offer to
price it later.

A predicted size (the AI's own estimate, the size re-ask or the booth-size rule; the seal marks its
row) is not a known size, so its line gets no price here and stays unresolved for a person (owner
INT-SQAG-202612180002 and -0003; `docs/quotation-api-v1.md` "Money and unresolved lines"). A staff
quote keeps such a size and its price, marked "Est.".

A line that is not ours to supply, because the AI excluded it (the seal marks its row) or its words
say so ("by others"), gets no price either: staff decide it on the page, and an API quote shows it
"Price to be discussed" (owner INT-SQAG-202612240011).

A quote in another currency than its price list, with no exchange rate named, gets no price: the
list's numbers would be printed as amounts of the other currency.
"""
from __future__ import annotations

import copy
from typing import Any

from webapp.quote_engine import (
    CatalogEvidence, bracketed_catalog_reference_parts, catalog_item_unit_hint, items_a_line_may_mean, line_has_exclusion_scope,
    pricing_reference_sale_unit_price,
)

# What a line or row carries from the item it was matched to in the draft's price list.
ITEM_FIELDS = ("pricing_keyword", "catalog_description", "pricing_reference_description", "catalog_unit_price",
               "reference_section", "category_order", "item_order")


class ServicePriceGrants:
    """Issues and holds one price job's grants, by the app's own pricing rules (webapp/server.py)."""

    def __init__(self, server):
        self._server = server

    def issue(self, payload: dict[str, Any], seal: Any, auth_session: dict[str, Any] | None,
              ) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
        """The payload's matched lines bound to its price list, and the grant of each row it may price."""
        server = self._server
        sealed = server.verified_pricing_analysis_seal(
            seal, scope=server.pricing_ledger_scope_for_auth_session(auth_session), session_id="")
        authority = server.exact_pricing_reference_authority(payload, auth_session=auth_session)
        source, reference_id, digest, currency = server.pricing_authority_reference_identity(authority)
        if sealed is None or not authority.get("ok"):
            return payload, {}
        if (not server.quote_is_in_reference_currency(server.quote_currency_from_payload(payload, auth_session=auth_session), currency)
                and server.quote_exchange_rate_from_payload(payload) is None):
            return payload, {}
        payload = {**payload, "line_items": copy.deepcopy(payload.get("line_items") or []),
                   "quote_basis_sections": copy.deepcopy(payload.get("quote_basis_sections") or [])}
        views = server.pricing_ledger_draft_rows(
            {"lineItems": payload["line_items"], "quoteBasisSections": payload["quote_basis_sections"]})
        lookup = server.pricing_catalog_runtime_lookup_for_payload(
            payload, server.profile_id_from_payload(payload), auth_session=auth_session)
        evidence = CatalogEvidence(list(lookup.values()))
        analysed = sealed["reference"]
        same_list = (analysed["source"], analysed["id"], analysed["digest"]) == (source, reference_id, digest)
        worded: dict[str, list[dict[str, Any]]] = {}
        for item in () if same_list else lookup.values():
            worded.setdefault(server.catalog_item_wording_digest(item), []).append(item)
        grants: dict[str, dict[str, Any]] = {}
        for entry in sealed["rows"]:
            view = views.get(entry["id"]) or {}
            row, line = view.get("row"), view.get("line")
            if (not row or not line or line.get("tag") != "Include" or not line.get("pricing_keyword")
                    or entry.get("size") == "predicted" or entry.get("catalog_item_id") != line["pricing_keyword"]):
                continue
            wording = entry.get("catalog_item_wording")
            if self._is_not_ours(entry, line) or (not same_list and wording and wording not in worded):
                self._unmatch(line, row, entry["unit"])
                continue
            item = lookup.get(entry["catalog_item_id"]) if same_list else self._the_offer(entry, worded.get(wording, []))
            # Asked last: they may only refuse the one item left, never choose between two alike.
            if (item and not server.pricing_selection_compatibility_refusal(line, row, entry["unit"], item, evidence)
                    and (same_list or not items_a_line_may_mean(line.get("text"), item, evidence))):
                for target in (line, row):
                    self._drop_item(target)
                    target["pricing_keyword"] = item["id"]
                line.update(catalog_description=item["description"],
                            pricing_reference_description=item["pricing_reference_description"],
                            catalog_unit_price=item["sale_unit_price"])
                grants[entry["id"]] = {"source_unit": entry["unit"], "grant": {
                    "state": "live", "origin": "analysis", "catalog_item_id": item["id"],
                    "catalog_unit": server.canonical_pricing_authority_unit(catalog_item_unit_hint(item)),
                    "catalog_source": source, "catalog_digest": digest, "reference_id": reference_id}}
        return payload, grants

    def _the_offer(self, entry: dict[str, Any], alike: list[dict[str, Any]]) -> dict[str, Any] | None:
        """Of the items worded as the one the line was matched to, the one sold in its unit; None where they stand at two prices.
        "m run" and "m" count the same but are two items; capitals do not tell two units apart."""
        def unit(value: Any) -> str:
            return self._server.canonical_pricing_authority_unit(value).lower()

        sold = [item for item in alike if unit(catalog_item_unit_hint(item)) == unit(entry["catalog_unit"])]
        if len({pricing_reference_sale_unit_price(item) for item in sold}) != 1:
            return None
        return next((item for item in sold if item["id"] == entry["catalog_item_id"]), sold[0])

    @staticmethod
    def _is_not_ours(entry: dict[str, Any], line: dict[str, Any]) -> bool:
        """Whether the AI excluded the line, or its own words do: those beside the listed item's name."""
        _name, words = bracketed_catalog_reference_parts(line.get("text")) or ("", line.get("text"))
        return entry.get("tag") == "Exclude" or line_has_exclusion_scope(words)

    def hold(self, payload: dict[str, Any], grants: Any) -> dict[str, Any]:
        """The payload priced or rendered under these grants and no others."""
        server, held = self._server, {}
        for row_id, offer in (grants if isinstance(grants, dict) else {}).items():
            grant = server.normalized_pricing_ledger_grant(offer.get("grant")) if isinstance(offer, dict) else None
            if grant and grant["state"] == "live":
                held[row_id] = {"grant": grant, "source_unit": offer.get("source_unit")}
        return {**payload, "_service_price_grants": server.PricingLedgerView(server.empty_pricing_ledger("new"), held)}

    @staticmethod
    def _drop_item(target):
        for key in ITEM_FIELDS:
            target.pop(key, None)

    def _unmatch(self, line, row, measured_unit):
        """The line and row as the analysis leaves ones it finds no item for; the line keeps its words, so also the item's name."""
        text, unit = line.get("text"), measured_unit or row.get("unit")
        self._drop_item(line)
        line.update(unit=unit, tag="Custom", custom_pricing=True)
        unpriced = {key: row[key] for key in ("source_basis_line_id", "section", "quantity") if key in row}
        row.clear()
        row.update(unpriced, description=text, unit=unit, pricing_keyword="", price_mode="Priced", status="unmatched")
        row["pricing_authority"] = self._server.build_pricing_authority("none", row)
