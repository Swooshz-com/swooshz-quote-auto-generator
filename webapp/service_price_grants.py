"""Catalogue price grants for a quote service's price job (#334, INT-SQAG-202612140022, PR 561 G2 L1).

A row keeps a catalogue price only while the server grants that row, catalogue item and reference
(`line_items_with_pricing_ledger`). A staff quote keeps its grants in its quote session's ledger; a
service request has no session, so its price job issues them and keeps them with the rows it priced.
The export that follows holds the same grants, on the same price list.

Which rows the analysis matched, to which item id and in which unit, is read from the seal the server
put on the draft. On the price list of the analysis a line gets the price of that very item, the one
staff are shown. On any other list an item id proves nothing: two lists can use one id for different
items. There the line gets the price of the one item of the same name that a staff selection of it
would pass, by the app's own rules (`CatalogEvidence.ids_of_the_same_name`,
`pricing_selection_compatibility_refusal`); with several such items, or where the line's words leave
open whether they mean it on that list (`items_a_line_may_mean`), a person has to choose. The name is
read from the stored line (its catalogue wording), which only the server writes: a service caller
cannot edit rows. A line whose item the list no longer has loses it and is measured in its own unit
again, so the price step can offer to price it later.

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
        grants: dict[str, dict[str, Any]] = {}
        for entry in sealed["rows"]:
            view = views.get(entry["id"]) or {}
            row, line = view.get("row"), view.get("line")
            if (not row or not line or line.get("tag") != "Include" or not line.get("pricing_keyword")
                    or entry.get("size") == "predicted" or entry.get("catalog_item_id") != line["pricing_keyword"]):
                continue
            named = [entry["catalog_item_id"]] if same_list else self._items_named_as(line, evidence)
            if not named or self._is_not_ours(entry, line):
                self._unmatch(line, row, entry["unit"])
                continue
            fitting = [item for item in map(lookup.get, named) if item
                       and not server.pricing_selection_compatibility_refusal(line, row, entry["unit"], item, evidence)]
            # Asked last: it may only refuse the one item left, never choose between two of one name.
            if len(fitting) == 1 and (same_list or not items_a_line_may_mean(line.get("text"), fitting[0], evidence)):
                [item] = fitting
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

    @staticmethod
    def _items_named_as(line: dict[str, Any], evidence: CatalogEvidence) -> list[str]:
        """The ids of this list's items with the name of the item the line was matched to."""
        name = line.get("pricing_reference_description") or line.get("catalog_description")
        return sorted(evidence.ids_of_the_same_name({"pricing_reference_description": name}))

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
