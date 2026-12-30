"""The quote service's feature steps: the staff app's own feature cores behind `QuoteSteps` (#306 D2b-2).

`FeatureSteps` builds a feature payload from a quote request (its design files, notes, captured
pricing reference, profile and tax), calls the shared core for the step and turns the core's
result into a `StepOutcome` through one table per step. Before any paid call the draft step reads
every design file the request lists, checks its size, SHA-256 and media, and the draft core runs its
pricing-reference and quote-detail guards; a refusal ends `needs_input` without calling the
provider or reserving spend. A service job's draft runs with its ServiceSpendOperation bound to
every provider send (`FeatureCores.bind_spend`), so the gateway reserves each send before it and
settles it after; a staff job's draft runs with none bound. When the provider gives no answer to any send (no connection or reply,
an HTTP error status, no or a malformed credential), single or batched (a render PDF past 12 pages
is sent in page batches, then one synthesis send), the core raises `ProviderUnavailableError`; a
reply that arrived but was unusable is `ANALYSIS_FAILED`. The private draft preflights its uploads
before the paid marker. After that mark, an uncertain draft ends as `RECOVERY_REQUIRED` (never a
second paid call). Unpaid price and export exceptions can retry. No database connection stays open
through a paid call: the draft step ends its
database stage right before the analysis, before the page batches (sent from pool threads) and
before each send on its own thread.

The price step keeps, with its rows, the basis and the pricing-reference rows (`price_list`) they
were priced on, internal costs included, the catalogue price grants it issued on that list
(`webapp/service_price_grants.py`), which the export prints by, and their #334 quote outcome, which
the caller's estimate money is read from (`webapp/api_projection.py::estimate_money`). Every
request, straight-through or confirm-first, accepts each line the server offers to price later when
its basis is priced, as the staff page's accept does, so it reaches export with that line "to be
discussed" (`deferral_session_id`). A line with no offer keeps an unpriced row: the estimate shows and
counts it as unresolved, and the export ends `needs_input` instead of leaving it out.

The app composes this at startup only with the Quotation API switch on
(`webapp/quote_api_composition.py`). The private upload store supplies originals to the draft
and export. Private export hands a bounded, verified render batch to the runner. Export never
writes a staff quote session, publication or forensic run. Every export records what it consumed,
as staff generation does (#209): the input binding of its render (`service_export_input_binding`),
with the basis revision and a digest of the priced rows in place of a quote session's draft version
and commercial state (`export_binding`).
"""
from __future__ import annotations

import base64
import contextlib
from dataclasses import dataclass
import functools
import hashlib
import os
import shutil
import stat
from pathlib import Path
from typing import Any, Callable, ContextManager, Protocol
import uuid
import zipfile

from webapp import model_intake
from webapp.quote_service import RequestRecord, ServiceError, StepOutcome
from webapp.service_price_grants import ServicePriceGrants


ARTIFACT_FILES = {"xlsx": ("quotation.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
                  "pdf": ("quotation.pdf", "application/pdf")}

# The draft core's refusal categories (`quote_job_preflight`, `quote_job_admission`), each a v1 code.
DRAFT_REFUSALS = {
    "known_details_invalid": "NEEDS_INPUT",
    "quote_details_missing": "NEEDS_INPUT",
    "images_missing": "DESIGN_REQUIRED",
    "image_limit": "DESIGN_REQUIRED",
    "pricing_reference_unavailable": "PRICING_REFERENCE_UNAVAILABLE",
    "pricing_reference_invalid": "PRICING_REFERENCE_UNAVAILABLE",
    "commercial_review_required": "PRICING_REFERENCE_UNAVAILABLE",
    "exchange_rate_invalid": "PRICING_REFERENCE_UNAVAILABLE",
    "profile_invalid": "PRICING_REFERENCE_UNAVAILABLE",  # generation guard; a draft never reaches it
}


class DesignReader(Protocol):
    def read(self, workspace_id: str, request_id: str, sha256: str) -> bytes | None: ...


class ArtifactStore(Protocol):
    def put(self, request: RequestRecord, kind: str, content: bytes, sha256: str) -> None: ...


class StepFailed(RuntimeError):
    """A core result no table row covers; raised so the runner never records a silent ok."""


class QuoteDetailsUnavailable(Exception):
    """The quote details source has no usable company details for this request."""


@dataclass(frozen=True)
class RenderedBatch:
    """Private rendered bytes and the template identity the shared renderer used."""

    files: dict[str, bytes]
    provenance: dict[str, str | int]


@dataclass(frozen=True)
class FeatureCores:
    """The shared feature code the steps call (`webapp/server.py` in the app, fakes nowhere)."""

    draft: Callable[..., Any]            # draft_quote_core(payload, auth_session, *, before_analysis, raise_provider_unavailable, for_api_quote)
    validate_designs: Callable[[dict[str, Any]], Any]  # raises design_error for unusable media
    design_error: type
    design_copies: Callable[[], ContextManager[Any]]  # one draft's AI copies (DraftImageCopies.scope)
    price: Callable[..., Any]            # price_line_items(payload, auth_session)
    generation_defaults: Callable[..., dict[str, Any]]
    generation_errors: Callable[..., list[str]]
    resolve_pricing: Callable[..., dict[str, Any] | None]
    render: Callable[..., Any]           # render_quote_files(...)
    render_type: type
    input_binding: Callable[..., dict[str, Any]]  # service_export_input_binding(render.inputs, payload)
    work_root: Callable[[], Path]
    work_scope: Callable[[], ContextManager[Any]]  # one step's database work (RequestWork.scope)
    no_connection_through_ai: Callable[[], ContextManager[Any]]  # end the stage before each AI call
    pricing_unavailable_messages: frozenset[str]
    # bind_spend(operation): every gateway made inside reserves and settles its sends on it (None: none).
    bind_spend: Callable[[Any], ContextManager[Any]]
    outcome: Callable[[dict[str, Any]], dict[str, Any]]  # draft_quote_outcome(draft): the #334 outcome
    # project_deferred_pricing(payload, rows, auth_session, *, offer): price-later offers and receipts.
    defer: Callable[..., list[dict[str, Any]]]
    # payload_with_unlisted_keywords_dropped(payload): what the offers are asked for on.
    drop_unlisted_keywords: Callable[[dict[str, Any]], dict[str, Any]]
    # rows_for_unanswered_basis_lines(sections, rows): an unpriced row for each line the rows leave out.
    unanswered_rows: Callable[..., list[dict[str, Any]]]
    # price_list(payload, auth_session): the live rows with their digest, as the request keeps them, or None.
    price_list: Callable[..., dict[str, Any] | None]
    pin_price_list: Callable[[dict[str, Any], dict[str, Any]], dict[str, Any]]  # run a payload on those rows
    grants: ServicePriceGrants  # the catalogue prices a price job may use, held for its export

    @classmethod
    def from_server(cls, server) -> "FeatureCores":
        return cls(
            draft=server.draft_quote_core,
            validate_designs=server.validate_draft_references,
            design_error=server.OpenAIAnalysisError,
            design_copies=server.DraftImageCopies.scope,
            price=server.price_line_items,
            generation_defaults=server.generation_payload_with_profile_defaults,
            generation_errors=server.validate_generation_payload,
            resolve_pricing=server.payload_with_database_pricing_reference_detail,
            render=server.render_quote_files,
            render_type=server.QuoteRender,
            input_binding=server.service_export_input_binding,
            work_root=server.configured_tmp_root,
            work_scope=server.RequestWork.scope,
            no_connection_through_ai=server.RequestWork.end_stage_before_ai_calls,
            pricing_unavailable_messages=frozenset({
                server.PRICING_REFERENCE_SELECTION_ERROR_MESSAGE,
                server.QUOTE_COMMERCIAL_REVIEW_MESSAGE,
                server.PROFILE_SELECTION_ERROR_MESSAGE,
            }),
            bind_spend=lambda operation: _bound(server.QUOTE_SPEND_CONTEXT, operation),
            outcome=server.draft_quote_outcome,
            defer=server.project_deferred_pricing,
            drop_unlisted_keywords=server.payload_with_unlisted_keywords_dropped,
            unanswered_rows=server.rows_for_unanswered_basis_lines,
            price_list=server.service_price_list,
            pin_price_list=server.payload_pinned_to_price_list,
            grants=ServicePriceGrants(server),
        )


@contextlib.contextmanager
def _bound(variable, value):
    """Set a context variable for the block. Page batches copy the context, so they see it too."""
    token = variable.set(value)
    try:
        yield value
    finally:
        variable.reset(token)


def _needs(code: str) -> StepOutcome:
    return StepOutcome("needs_input", error_code=code)


def _needs_quote_details(step):
    """A step whose request has no usable company details ends needs_input; details are read before any send."""
    @functools.wraps(step)
    def run(self, *args, **kwargs):
        try:
            return step(self, *args, **kwargs)
        except QuoteDetailsUnavailable:
            return _needs("PRICING_REFERENCE_UNAVAILABLE")
    return run


# The rich text a service quote takes from the captured profile: the company's own. The generator prints
# rich text in place of the plain detail, so a client, project or date text saved in a profile must
# never reach a service request's payload.
COMPANY_RICH_TEXT = frozenset({
    "acceptanceText", "companyDateLabel", "companySignatory", "companyTitle", "dateLabel", "headerDetails",
    "notesHeading", "paymentTerms", "personLabel", "quoteCompanyName", "stampLabel", "standardNotes",
    "termsHeading",
})


def service_session_view(request: RequestRecord) -> dict[str, Any]:
    """The session view the shared cores select workspace storage with, for a service request.

    It carries no staff identity or role; the request is already scoped by the service and runner."""
    return {"auth_mode": "service", "user": {"subject": request.owner_subject, "platform": {
        "workspace": {"workspaceId": request.workspace_id},
    }}}


class FeatureSteps:
    """`QuoteSteps` over the shared feature cores. Holds no state of its own between calls."""

    def __init__(self, *, cores: FeatureCores, designs: DesignReader, artifacts: ArtifactStore,
                 session_view: Callable[[RequestRecord], dict[str, Any]],
                 quote_details: Callable[[RequestRecord], dict[str, Any]]):
        self._cores = cores
        self._designs = designs
        self._artifacts = artifacts
        self._session_view = session_view
        self._quote_details = quote_details

    # Payload ------------------------------------------------------------------------------

    def _payload(self, request: RequestRecord) -> dict[str, Any]:
        """The staff feature payload for this request, without design files.

        The captured pricing reference and profile are workspace records (source `company`); the
        quote details (client, project, company text) come from the injected source, never defaults.
        """
        details = self._quote_details(request)
        if not isinstance(details, dict):
            raise StepFailed("quote details source returned no mapping")
        payload = {key: value for key, value in details.items()
                   if key not in {"images", "quote_session", "line_items", "quote_basis", "quote_basis_sections"}
                   and not key.startswith("_")}
        payload.update({
            "pricing_reference_id": request.pricing_reference_id,
            "pricing_reference_source": "company",
            "pricing_reference": {"id": request.pricing_reference_id, "source": "company"},
            "profile_id": request.profile_id,
            "profile_source": "company",
        })
        if request.notes is not None:
            project = dict(payload.get("project") or {}) if isinstance(payload.get("project"), dict) else {}
            project["known_details"] = request.notes
            payload["project"] = project
        return payload

    def _images(self, request: RequestRecord) -> list[dict[str, str]] | None:
        """Every design file the request lists, read and checked again; None when any is unusable."""
        inputs = request.json("inputs_json") or {}
        if isinstance(inputs, dict) and inputs.get("private_uploads") is True:
            return None
        designs = inputs.get("designs") if isinstance(inputs, dict) else None
        if not isinstance(designs, list) or not designs:
            return None
        images = []
        for design in designs:
            if not isinstance(design, dict):
                return None
            digest, size, media_type = design.get("sha256"), design.get("bytes"), design.get("media_type")
            if type(digest) is not str or type(size) is not int or type(media_type) is not str:
                return None
            content = self._designs.read(request.workspace_id, request.request_id, digest)
            if (not isinstance(content, bytes) or len(content) != size
                    or hashlib.sha256(content).hexdigest() != digest):
                return None
            images.append({"name": str(design.get("name") or digest[:16]), "type": media_type,
                           "data_url": f"data:{media_type};base64," + base64.b64encode(content).decode("ascii")})
        return images

    def _workspace_view(self, request):
        if request.auth_mode == "service" and request.has_private_uploads():
            return service_session_view(request)
        return self._session_view(request)

    # Steps --------------------------------------------------------------------------------
    # Each step shares its database connections across its reads, as a staff request or job stage does.

    @_needs_quote_details
    def draft(self, request: RequestRecord, *, spend=None) -> StepOutcome:
        """spend: the service job's send accounting (ServiceSpendOperation); None for staff."""
        with self._cores.work_scope(), self._cores.no_connection_through_ai(), self._cores.design_copies():
            return self._draft(request, spend)

    @_needs_quote_details
    def draft_private(self, request: RequestRecord, contents: tuple[bytes, ...], *, before_analysis,
                      spend=None) -> StepOutcome:
        """Use originals preflighted by the current job's private manifest."""
        with self._cores.work_scope(), self._cores.no_connection_through_ai(), self._cores.design_copies():
            payload = self._private_payload(request, contents)
            return self._draft_payload(request, payload, before_analysis, spend)

    def _private_payload(self, request, contents):
        from webapp.server import MAX_REFERENCE_IMAGES

        payload = {**self._payload(request), "images": []}
        evidence = None
        model_types = {media for media, _ in model_intake.DESIGN_FORMATS.values()}
        for design, content in zip(request.json("inputs_json")["designs"], contents, strict=True):
            media, name = design["media_type"], design["name"]
            if media in model_types:
                try:
                    evidence = model_intake.read_design(content, name=name)
                except model_intake.IntakeRefused:
                    raise ServiceError("DESIGN_REQUIRED") from None
            else:
                payload["images"].append({"name": name, "type": media, "data_url":
                                          f"data:{media};base64," + base64.b64encode(content).decode("ascii")})
        if evidence is not None:
            payload = model_intake.apply_design_evidence(payload, evidence, max_images=MAX_REFERENCE_IMAGES)
        return payload

    @_needs_quote_details
    def price(self, request: RequestRecord) -> StepOutcome:
        with self._cores.work_scope():
            return self._price(request)

    @_needs_quote_details
    def export(self, request: RequestRecord, formats: tuple[str, ...], tax_rate: str | None) -> StepOutcome:
        with self._cores.work_scope():
            return self._export(request, formats, tax_rate)

    @_needs_quote_details
    def export_private(self, request, formats, contents, *, attempt_id, before_render):
        """Render the leased private batch, leaving publication to the runner."""
        with self._cores.work_scope():
            payload = self._private_payload(request, contents)
            if not payload.get("images"):
                return _needs("DESIGN_REQUIRED")
            try:
                self._cores.validate_designs(payload)
            except self._cores.design_error:
                return _needs("DESIGN_REQUIRED")
            return self._export(request, formats, request.tax_rate, payload=payload,
                                attempt_id=attempt_id, before_render=before_render)

    def _draft(self, request: RequestRecord, spend) -> StepOutcome:
        images = self._images(request)
        if images is None:
            return _needs("DESIGN_REQUIRED")
        payload = {**self._payload(request), "images": images}
        return self._draft_payload(request, payload, lambda: None, spend)

    def _draft_payload(self, request, payload, before_analysis, spend):
        try:
            # The draft's own media check (type, size, decode, count), run before any send.
            self._cores.validate_designs(payload)
        except self._cores.design_error:
            return _needs("DESIGN_REQUIRED")
        # Bound for the whole analysis (None for staff, so no outer binding leaks in): the gateway
        # reserves each send on it once every guard has passed.
        with self._cores.bind_spend(spend):
            drafted = self._cores.draft(payload, self._workspace_view(request),
                                        before_analysis=before_analysis,
                                        raise_provider_unavailable=True,
                                        for_api_quote=request.auth_mode == "service")
        if drafted.refusal:
            code = DRAFT_REFUSALS.get(drafted.refusal)
            if code is None:
                raise StepFailed("unmapped draft refusal")
            return _needs(code)
        result = drafted.result
        status = result.get("status")
        if status == "drafted":
            if result.get("ai_failed"):
                # A local starter draft is not an analysis of the design files.
                return StepOutcome("failed", error_code="ANALYSIS_FAILED")
            return StepOutcome("ok", {key: value for key, value in result.items() if not key.startswith("_")})
        if status == "blocked":
            if result.get("reason_code") == "no_quote_basis":
                # The AI replied that the files show no booth.
                return _needs("DESIGN_REQUIRED")
            if result.get("error_reference"):
                # The provider replied, but the reply could not be used.
                return StepOutcome("failed", error_code="ANALYSIS_FAILED")
            if self._pricing_unavailable(result):
                return _needs("PRICING_REFERENCE_UNAVAILABLE")
        raise StepFailed("unmapped draft result")

    def _price(self, request: RequestRecord) -> StepOutcome:
        """Price the confirmed basis and keep, with the rows, the basis and the price list they were
        priced on and the #334 quote outcome, which the caller's estimate money is read from. One copy
        of the list serves the whole job, so an edit that lands meanwhile never mixes two lists.

        The shared price core returns no row for a line nobody accepted. Each such line gets an unpriced
        row here, so the estimate holds and counts it and the export stops on it."""
        basis = request.json("basis_json")
        if not isinstance(basis, dict):
            raise StepFailed("request has no basis to price")
        auth_session = self._workspace_view(request)
        payload = {**self._payload(request), **confirmed_basis(basis)}
        price_list = self._cores.price_list(payload, auth_session)
        if price_list is None:
            return _needs("PRICING_REFERENCE_UNAVAILABLE")
        payload, grants = self._cores.grants.issue(
            self._cores.pin_price_list(payload, price_list), basis.get("pricing_analysis_seal"), auth_session)
        payload = self._accept_price_later(request, self._cores.grants.hold(payload, grants), auth_session)
        pricing = self._cores.price(payload, auth_session)
        if pricing.blocked is not None:
            # Every refusal of the pricing chain is the reference's: review, exchange rate or authority.
            return _needs("PRICING_REFERENCE_UNAVAILABLE")
        sections = payload.get("quote_basis_sections") or []
        rows = [*pricing.line_items, *self._cores.unanswered_rows(sections, pricing.line_items)]
        project = basis.get("project") if isinstance(basis.get("project"), dict) else {}
        outcome = self._cores.outcome({"project": project, "quote_basis_sections": sections,
                                       "lines_to_check": flagged_line_ids(basis),
                                       "line_items": rows})
        return StepOutcome("ok", {"line_items": rows, "quote_basis_sections": sections,
                                  "outcome": outcome, "price_list": price_list, "price_grants": grants})

    def _accept_price_later(self, request, payload, auth_session):
        """Accept each line the server offers to price later, as the staff page's accept does.

        A service request has no person to accept a line the reference has no row for, or to pick or
        refuse the listed row a line only resembles (a straight-through one has no confirm call, and a
        confirm-first caller confirms the basis, not each offer), so its confirmed basis accepts the
        server's own offers: the line becomes an accepted custom line and its row carries the offer as
        its receipt. The generator then shows it "Price to be discussed", out of every total. The
        receipt binds the request in place of a staff quote session (`deferral_session_id`).
        """
        payload = self._cores.drop_unlisted_keywords({**payload, "session_id": deferral_session_id(request)})
        offered = self._cores.defer(payload, payload.get("line_items") or [], auth_session, offer=True)
        receipts = {row["source_basis_line_id"]: row["unmatched_pricing_offer"] for row in offered
                    if isinstance(row, dict) and isinstance(row.get("unmatched_pricing_offer"), str)
                    and isinstance(row.get("source_basis_line_id"), str)}
        if not receipts:
            return payload
        rows = [{**row, "deferred_pricing": receipts[row["source_basis_line_id"]]}
                if isinstance(row, dict) and row.get("source_basis_line_id") in receipts else row for row in offered]
        sections = [{**section, "lines": [
            {**line, "tag": "Custom", "custom_pricing": True, "custom_confirmed": True}
            if isinstance(line, dict) and receipts.keys() & {line.get("id"), line.get("source_line_item_id")}
            else line for line in section.get("lines") or []]}
            for section in payload.get("quote_basis_sections") or []]
        return {**payload, "quote_basis_sections": sections, "line_items": rows}

    def _export(self, request, formats, tax_rate, *, payload=None, attempt_id=None, before_render=None):
        priced = request.json("priced_json")
        basis = request.json("basis_json")
        if not isinstance(priced, dict) or not isinstance(basis, dict):
            raise StepFailed("request has no priced rows to export")
        price_list = priced.get("price_list")
        if not isinstance(price_list, dict):
            raise StepFailed("request keeps no price list to export on")
        if not formats or any(kind not in ARTIFACT_FILES for kind in formats):
            raise StepFailed("unknown export format")
        if payload is None:
            images = self._images(request)
            if images is None:
                return _needs("DESIGN_REQUIRED")
            payload = {**self._payload(request), "images": images}
        auth_session = self._workspace_view(request)
        payload = {**payload, **confirmed_basis(basis),
                   "line_items": priced.get("line_items") or []}
        if "quote_basis_sections" in priced:
            # The basis the rows were priced on, with any line accepted to be priced later.
            payload["quote_basis_sections"] = priced["quote_basis_sections"]
        payload["session_id"] = deferral_session_id(request)
        if unpriced_row_ids(basis, priced):
            return _needs("NEEDS_INPUT")
        # Admission checked the live rows were still these; an edit since then does not reach this export.
        # While they are the same, the live copy is used, for the reference's current tax label.
        live = self._cores.price_list(payload, auth_session)
        payload = self._cores.pin_price_list(
            payload, live if live is not None and live["digest"] == price_list["digest"] else price_list)
        payload = self._cores.grants.hold(payload, priced.get("price_grants"))
        payload = self._cores.generation_defaults(payload, auth_session)
        if request.auth_mode == "service" and isinstance(payload.get("rich_text"), dict):
            # The staff defaults fill in every rich text the profile holds, another client's included.
            payload["rich_text"] = {key: value for key, value in payload["rich_text"].items()
                                    if key in COMPANY_RICH_TEXT}
        errors = self._cores.generation_errors(payload, auth_session)
        if errors:
            if self._cores.pricing_unavailable_messages.intersection(errors):
                return _needs("PRICING_REFERENCE_UNAVAILABLE")
            return _needs("NEEDS_INPUT")
        resolved = self._cores.resolve_pricing(payload, auth_session)
        if resolved is None:
            return _needs("PRICING_REFERENCE_UNAVAILABLE")
        reference_tax = (resolved.get("pricing_reference") or {}).get("tax") if isinstance(
            resolved.get("pricing_reference"), dict) else None
        label = reference_tax.get("label", "") if isinstance(reference_tax, dict) else ""
        brief_tax = {"blank": True} if tax_rate is None else {"label": label, "rate": float(tax_rate)}

        scratch = None
        if attempt_id is None:
            job_id = f"svc-{request.request_id}-r{request.basis_revision}-{uuid.uuid4().hex[:12]}"
            root = self._cores.work_root().resolve() / job_id
        else:
            before_render()
            job_id = private_render_name(attempt_id)
            scratch = PrivateRenderScratch(self._cores.work_root())
            root, identity = scratch.create(attempt_id)
        job_tmp, output_dir = root / "work", root / job_id
        if attempt_id is None:
            job_tmp.mkdir(parents=True)
        try:
            if attempt_id is not None:
                job_tmp.mkdir(mode=0o700)
            render = self._cores.render(resolved, job_id=job_id, job_tmp=job_tmp, output_dir=output_dir,
                                        pdf_mode="workbook" if "pdf" in formats else "none",
                                        auth_session=auth_session, brief_tax=brief_tax,
                                        **({"private_result": True} if attempt_id is not None else {}))
            if not isinstance(render, self._cores.render_type):
                if render.category == "profile_layout_unavailable":
                    return _needs("PRICING_REFERENCE_UNAVAILABLE")
                raise StepFailed("render stopped: " + render.category)
            status = render.result.get("status")
            if status == "needs_confirmation":
                return _needs("NEEDS_INPUT")
            if status != "completed":
                raise StepFailed("generator failed")
            binding = self._cores.input_binding(render.inputs, resolved)
            if attempt_id is not None:
                template = render.quote_template_resolution.record
                provenance = {key: template[key] for key in ("id", "source", "save_number", "sha256")
                              if type(template.get(key)) in (str, int)}
                reference = resolved.get("pricing_reference")
                digest = reference.get("digest_sha256") if isinstance(reference, dict) else None
                if type(digest) is str and len(digest) == 64 and all(char in "0123456789abcdef" for char in digest):
                    provenance["reference_sha256"] = digest
                provenance["input_binding"] = private_input_binding(binding)
                return RenderedBatch(private_render_files(root, output_dir, formats), provenance)
            artifacts = {}
            for kind in formats:
                name, media_type = ARTIFACT_FILES[kind]
                path = output_dir / name
                if not path.is_file():
                    raise StepFailed("generator wrote no " + kind)
                content = path.read_bytes()
                digest = hashlib.sha256(content).hexdigest()
                self._artifacts.put(request, kind, content, digest)
                artifacts[kind] = {"name": name, "media_type": media_type, "bytes": len(content), "sha256": digest}
            return StepOutcome("ok", {"artifacts": artifacts, "input_binding": export_binding(binding, request)})
        finally:
            if scratch is None:
                shutil.rmtree(root, ignore_errors=True)
            else:
                scratch.remove(attempt_id, identity)

    def _pricing_unavailable(self, result: dict[str, Any]) -> bool:
        errors = result.get("errors") if isinstance(result.get("errors"), list) else []
        return "quoteCommercialReview" in result or bool(self._cores.pricing_unavailable_messages.intersection(errors))


def private_render_name(attempt_id):
    if len(attempt_id) != 32 or any(char not in "0123456789abcdef" for char in attempt_id):
        raise StepFailed("Invalid private render identity")
    return "private-result-" + attempt_id


class PrivateRenderScratch:
    """Own one opaque directory under the configured private work root."""

    def __init__(self, work_root):
        self._root = work_root.resolve() / "quote-api-results"

    @staticmethod
    def _identity(path):
        properties = path.lstat()
        if path.resolve() != path or not stat.S_ISDIR(properties.st_mode):
            raise StepFailed("Invalid private scratch directory")
        return properties.st_dev, properties.st_ino

    def create(self, attempt_id):
        self._root.mkdir(mode=0o700, parents=True, exist_ok=True)
        root_identity = self._identity(self._root)
        path = self._root / private_render_name(attempt_id)
        path.mkdir(mode=0o700)
        return path, (root_identity, self._identity(path))

    def remove(self, attempt_id, identity):
        path = self._root / private_render_name(attempt_id)
        if self._identity(self._root) != identity[0] or self._identity(path) != identity[1]:
            raise StepFailed("Private scratch ownership changed")
        shutil.rmtree(path)

    def leftovers(self):
        """Every entry under the root as (attempt_id, identity); (None, None) for one that is not a render folder."""
        if not self._root.exists():
            return []
        found = []
        try:
            root_identity = self._identity(self._root)
        except StepFailed:
            return [(None, None)]
        for path in sorted(self._root.iterdir()):
            attempt_id = path.name.rpartition("-")[2]
            try:
                if private_render_name(attempt_id) != path.name:
                    raise StepFailed("Not a render folder")
                found.append((attempt_id, (root_identity, self._identity(path))))
            except (OSError, StepFailed):
                found.append((None, None))
        return found

    def reconcile(self, attempt_id, *, identity, disposition):
        """Recovery requires positive custodian evidence of ownership, no hold and writer exit."""
        try:
            if identity is None or disposition(attempt_id, identity) is not True:
                return "pending"
            self.remove(attempt_id, identity)
        except (OSError, StepFailed):
            return "pending"
        return "reconciled"


def private_render_files(root, output_dir, formats):
    from webapp.server import MAX_QUOTE_ARTIFACT_BYTES

    if root.resolve() != root or output_dir.resolve() != output_dir or not output_dir.is_dir():
        raise StepFailed("Invalid render directory")
    expected = {ARTIFACT_FILES[kind][0] for kind in formats}
    sidecars = {"pricing_matches.csv", "export_status.txt"}
    if formats == ("pdf",):
        # The workbook renderer uses XLSX as its PDF conversion input.
        sidecars.add("quotation.xlsx")
    if {path.name for path in output_dir.iterdir()} - sidecars != expected:
        raise StepFailed("Render output does not match requested formats")
    files = {}
    for kind in formats:
        path = output_dir / ARTIFACT_FILES[kind][0]
        properties = path.lstat()
        if (not stat.S_ISREG(properties.st_mode) or properties.st_nlink != 1
                or not 0 < properties.st_size <= MAX_QUOTE_ARTIFACT_BYTES):
            raise StepFailed("Invalid render file")
        with path.open("rb") as stream:
            if not os.path.samestat(properties, os.fstat(stream.fileno())):
                raise StepFailed("Render file identity changed")
            content = stream.read(MAX_QUOTE_ARTIFACT_BYTES + 1)
        if len(content) != properties.st_size:
            raise StepFailed("Render file changed during read")
        if kind == "xlsx":
            _verify_workbook(content, MAX_QUOTE_ARTIFACT_BYTES)
        elif not (content.startswith(b"%PDF-") and content.rstrip().endswith(b"%%EOF")):
            raise StepFailed("Invalid rendered PDF")
        files[kind] = content
    return files


def _verify_workbook(content, limit):
    from io import BytesIO

    try:
        with zipfile.ZipFile(BytesIO(content)) as workbook:
            names = workbook.namelist()
            required = {"[Content_Types].xml", "_rels/.rels", "xl/workbook.xml"}
            if (not required.issubset(names) or not any(name.startswith("xl/worksheets/sheet") for name in names)
                    or len(set(names)) != len(names)
                    or sum(entry.file_size for entry in workbook.infolist()) > 4 * limit
                    or workbook.testzip() is not None):
                raise StepFailed("Invalid rendered workbook")
    except (zipfile.BadZipFile, NotImplementedError, RuntimeError) as exc:
        raise StepFailed("Invalid rendered workbook") from exc


def export_binding(binding: dict[str, Any], request: RequestRecord) -> dict[str, Any]:
    """An export's input binding with the service's own draft version and commercial state.

    A quote session's draft version and commercial-state digest have no service counterpart by those names: the
    request's basis revision and a digest of the priced rows the export rendered (its `priced_json`) bind the same
    things, so a later reader can tell which basis and prices made the files.
    """
    priced = request.priced_json if isinstance(request.priced_json, str) else ""
    return {**binding, "basis_revision": request.basis_revision,
            "priced_digest": hashlib.sha256(priced.encode("utf-8")).hexdigest() if priced else ""}


# The binding fields a private attempt row does not already hold. The row binds the request, profile and reference
# ids, the basis and priced revisions and the priced rows' digest; the provenance keeps the template and the rest.
# render_provenance holds at most 1024 characters, so ids (up to 128 each) stay on the row.
PRIVATE_BINDING_FIELDS = {"profile": ("digest", "layout_digest", "layout_rules_digest"),
                          "pricing_reference": ("digest", "currency", "catalogue_file_sha256")}


def private_input_binding(binding: dict[str, Any]) -> dict[str, Any]:
    return {section: {key: binding[section][key] for key in keys} for section, keys in PRIVATE_BINDING_FIELDS.items()}


def flagged_line_ids(basis: dict[str, Any]) -> list[str]:
    """The lines the draft's own notes flag as likely duplicates (`DuplicateRowCheck`), by id.

    Staff read those notes on the page; a caller sees no findings, so its lines go to `review` instead."""
    return [line_id for finding in basis.get("analysis_findings") or [] if isinstance(finding, dict)
            for line_id in finding.get("line_ids") or [] if isinstance(line_id, str)]


def deferral_session_id(request: RequestRecord) -> str:
    """The quote-session id a service request's price-later receipts bind to.

    The staff page binds a receipt to its quote session; a service request has none, so the receipt
    binds this id, fixed for the request and shaped unlike any staff session id (`quote-` and 24
    hex). It names no stored session: nothing reads or writes a quote session under it.
    """
    digest = hashlib.sha256("\0".join(("sqag.quote-service.deferral.v1", request.workspace_id,
                                         request.request_id)).encode("utf-8")).hexdigest()
    return "quote-svc-" + digest[:40]


def unpriced_row_ids(basis: dict[str, Any], priced: dict[str, Any]) -> set[str]:
    """The drafted rows the price job returned no row for.

    The server prices only approved lines, so a line it neither priced nor offered to price later
    (the reference has a near match a person should look at) has no row. The staff page shows that
    line as still to settle; a service quote stops for a person instead of printing without it."""
    drafted, kept = ({row.get("source_basis_line_id") for row in source.get("line_items") or [] if isinstance(row, dict)}
                     for source in (basis, priced))
    return {row_id for row_id in drafted - kept if row_id}


def confirmed_basis(basis: dict[str, Any]) -> dict[str, Any]:
    """The drafted basis as the staff page sends it once every line is accepted.

    Confirming a basis revision (or a straight-through policy) accepts each line the analysis asked
    to confirm and sets the page's `confirmed` flag; lines already included, custom or excluded keep
    their tag.
    """
    sections = []
    for section in basis.get("quote_basis_sections") or []:
        if not isinstance(section, dict):
            continue
        lines = [{**line, "tag": "Include"} if isinstance(line, dict) and line.get("tag") == "Confirm" else line
                 for line in section.get("lines") or []]
        sections.append({**section, "lines": lines})
    confirmed = {"quote_basis_sections": sections, "line_items": list(basis.get("line_items") or []),
                 "confirmed": True}
    if not sections:
        # With sections the server derives the summary from them; a stale copy would disagree.
        confirmed["quote_basis"] = basis.get("quote_basis") or {}
    return confirmed
