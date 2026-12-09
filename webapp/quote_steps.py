"""The quote service's feature steps: the staff app's own feature cores behind `QuoteSteps` (#306 D2b-2).

`FeatureSteps` builds a feature payload from a quote request (its design files, notes, captured
pricing reference, profile and tax), calls the shared core for the step and turns the core's
result into a `StepOutcome` through one table per step. Before any paid call the draft step reads
every design file the request lists, checks its size, SHA-256 and media, and the draft core runs its
pricing-reference and quote-detail guards; a refusal ends `needs_input` without calling the
provider or marking spend. When the provider gives no answer to any send (no connection or reply,
an HTTP error status, no or a malformed credential), single or batched (a render PDF past 12 pages
is sent in page batches, then one synthesis send), the core raises `ProviderUnavailableError`; a
reply that arrived but was unusable is `ANALYSIS_FAILED`. The private draft preflights its uploads
before the paid marker. After that mark, an uncertain draft ends as `RECOVERY_REQUIRED` (never a
second paid call). Unpaid price and export exceptions can retry. No database connection stays open
through a paid call: the draft step ends its
database stage right before the analysis, before the page batches (sent from pool threads) and
before each send on its own thread.

The app does not compose this yet. The private upload store supplies originals to the private draft.
Export renders files only: it never writes a staff quote session,
publication or forensic run.
"""
from __future__ import annotations

import base64
from dataclasses import dataclass
import hashlib
import shutil
from pathlib import Path
from typing import Any, Callable, ContextManager, Protocol
import uuid

from webapp import model_intake
from webapp.quote_service import RequestRecord, ServiceError, StepOutcome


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


class SpendRecorder(Protocol):
    def record(self, request: RequestRecord) -> None: ...


class StepFailed(RuntimeError):
    """A core result no table row covers; raised so the runner never records a silent ok."""


@dataclass(frozen=True)
class FeatureCores:
    """The shared feature code the steps call (`webapp/server.py` in the app, fakes nowhere)."""

    draft: Callable[..., Any]            # draft_quote_core(payload, auth_session, *, before_analysis, raise_provider_unavailable)
    validate_designs: Callable[[dict[str, Any]], Any]  # raises design_error for unusable media
    design_error: type
    price: Callable[..., Any]            # price_line_items(payload, auth_session)
    generation_defaults: Callable[..., dict[str, Any]]
    generation_errors: Callable[..., list[str]]
    resolve_pricing: Callable[..., dict[str, Any] | None]
    render: Callable[..., Any]           # render_quote_files(...)
    render_type: type
    work_root: Callable[[], Path]
    work_scope: Callable[[], ContextManager[Any]]  # one step's database work (RequestWork.scope)
    no_connection_through_ai: Callable[[], ContextManager[Any]]  # end the stage before each AI call
    pricing_unavailable_messages: frozenset[str]

    @classmethod
    def from_server(cls, server) -> "FeatureCores":
        return cls(
            draft=server.draft_quote_core,
            validate_designs=server.validate_draft_references,
            design_error=server.OpenAIAnalysisError,
            price=server.price_line_items,
            generation_defaults=server.generation_payload_with_profile_defaults,
            generation_errors=server.validate_generation_payload,
            resolve_pricing=server.payload_with_database_pricing_reference_detail,
            render=server.render_quote_files,
            render_type=server.QuoteRender,
            work_root=server.configured_tmp_root,
            work_scope=server.RequestWork.scope,
            no_connection_through_ai=server.RequestWork.end_stage_before_ai_calls,
            pricing_unavailable_messages=frozenset({
                server.PRICING_REFERENCE_SELECTION_ERROR_MESSAGE,
                server.QUOTE_COMMERCIAL_REVIEW_MESSAGE,
                server.PROFILE_SELECTION_ERROR_MESSAGE,
            }),
        )


def _needs(code: str) -> StepOutcome:
    return StepOutcome("needs_input", error_code=code)


class FeatureSteps:
    """`QuoteSteps` over the shared feature cores. Holds no state of its own between calls."""

    def __init__(self, *, cores: FeatureCores, designs: DesignReader, artifacts: ArtifactStore,
                 spend: SpendRecorder, session_view: Callable[[RequestRecord], dict[str, Any]],
                 quote_details: Callable[[RequestRecord], dict[str, Any]]):
        self._cores = cores
        self._designs = designs
        self._artifacts = artifacts
        self._spend = spend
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

    # Steps --------------------------------------------------------------------------------
    # Each step shares its database connections across its reads, as a staff request or job stage does.

    def draft(self, request: RequestRecord) -> StepOutcome:
        with self._cores.work_scope(), self._cores.no_connection_through_ai():
            return self._draft(request)

    def draft_private(self, request: RequestRecord, contents: tuple[bytes, ...], *, before_analysis) -> StepOutcome:
        """Use originals preflighted by the current job's private manifest."""
        from webapp.server import MAX_REFERENCE_IMAGES

        with self._cores.work_scope(), self._cores.no_connection_through_ai():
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

            def admit_analysis():
                before_analysis()
                self._spend.record(request)

            return self._draft_payload(request, payload, admit_analysis)

    def price(self, request: RequestRecord) -> StepOutcome:
        with self._cores.work_scope():
            return self._price(request)

    def export(self, request: RequestRecord, formats: tuple[str, ...], tax_rate: str | None) -> StepOutcome:
        with self._cores.work_scope():
            return self._export(request, formats, tax_rate)

    def _draft(self, request: RequestRecord) -> StepOutcome:
        images = self._images(request)
        if images is None:
            return _needs("DESIGN_REQUIRED")
        payload = {**self._payload(request), "images": images}
        return self._draft_payload(request, payload, lambda: self._spend.record(request))

    def _draft_payload(self, request, payload, before_analysis):
        try:
            # The draft's own media check (type, size, decode, count), run before the spend mark.
            self._cores.validate_designs(payload)
        except self._cores.design_error:
            return _needs("DESIGN_REQUIRED")
        # Spend is marked once every guard passed, before the analysis.
        drafted = self._cores.draft(payload, self._session_view(request),
                                    before_analysis=before_analysis,
                                    raise_provider_unavailable=True)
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
            if result.get("error_reference"):
                # The provider replied, but the reply could not be used.
                return StepOutcome("failed", error_code="ANALYSIS_FAILED")
            if self._pricing_unavailable(result):
                return _needs("PRICING_REFERENCE_UNAVAILABLE")
        raise StepFailed("unmapped draft result")

    def _price(self, request: RequestRecord) -> StepOutcome:
        basis = request.json("basis_json")
        if not isinstance(basis, dict):
            raise StepFailed("request has no basis to price")
        payload = {**self._payload(request), **confirmed_basis(basis)}
        pricing = self._cores.price(payload, self._session_view(request))
        if pricing.blocked is not None:
            # Every refusal of the pricing chain is the reference's: review, exchange rate or authority.
            return _needs("PRICING_REFERENCE_UNAVAILABLE")
        return StepOutcome("ok", {"line_items": pricing.line_items})

    def _export(self, request: RequestRecord, formats: tuple[str, ...], tax_rate: str | None) -> StepOutcome:
        priced = request.json("priced_json")
        basis = request.json("basis_json")
        if not isinstance(priced, dict) or not isinstance(basis, dict):
            raise StepFailed("request has no priced rows to export")
        if not formats or any(kind not in ARTIFACT_FILES for kind in formats):
            raise StepFailed("unknown export format")
        images = self._images(request)
        if images is None:
            return _needs("DESIGN_REQUIRED")
        auth_session = self._session_view(request)
        payload = {**self._payload(request), **confirmed_basis(basis), "images": images,
                   "line_items": priced.get("line_items") or []}
        payload = self._cores.generation_defaults(payload, auth_session)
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

        job_id = f"svc-{request.request_id}-r{request.basis_revision}-{uuid.uuid4().hex[:12]}"
        root = self._cores.work_root() / job_id
        job_tmp, output_dir = root / "work", root / job_id
        job_tmp.mkdir(parents=True)
        try:
            render = self._cores.render(resolved, job_id=job_id, job_tmp=job_tmp, output_dir=output_dir,
                                        pdf_mode="workbook" if "pdf" in formats else "none",
                                        auth_session=auth_session, brief_tax=brief_tax)
            if not isinstance(render, self._cores.render_type):
                if render.category == "profile_layout_unavailable":
                    return _needs("PRICING_REFERENCE_UNAVAILABLE")
                raise StepFailed("render stopped: " + render.category)
            status = render.result.get("status")
            if status == "needs_confirmation":
                return _needs("NEEDS_INPUT")
            if status != "completed":
                raise StepFailed("generator failed")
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
            return StepOutcome("ok", {"artifacts": artifacts})
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def _pricing_unavailable(self, result: dict[str, Any]) -> bool:
        errors = result.get("errors") if isinstance(result.get("errors"), list) else []
        return "quoteCommercialReview" in result or bool(self._cores.pricing_unavailable_messages.intersection(errors))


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
