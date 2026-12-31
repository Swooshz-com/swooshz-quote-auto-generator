# Privacy, PDPA, and GDPR Baseline

This document is the product privacy baseline for the Swooshz Quote Generator. Production implementation, deployment, database design, AI-provider integration, logging, and user-facing UI must conform to this baseline unless the change is reviewed and this document is updated in the same change.

This is an engineering and product baseline, not legal advice. Before external launch, have counsel review the live deployment, customer contracts, sub-processors, retention periods, and cross-border transfer terms.

## Scope

This baseline covers:

- Uploaded booth render/reference images.
- Customer, project, quotation, company header, and quotation output data.
- Pricing references and profile presets.
- AI analysis prompts, model responses, and generated quote basis/output rows.
- Local and production logs, usage records, error references, and support diagnostics.

## Required Production Behaviors

- Only collect data required to analyze booth images, draft quote basis rows, manage pricing references, and generate quotation files.
- Show users a privacy notice before production use and keep it accessible from the app shell.
- Publish reviewed Terms of Use and data-handling/legal notices before external or customer-facing use; do not expose this internal test app publicly until those product-facing legal surfaces are approved.
- Treat uploaded images, customer details, generated quotations, and pricing references as confidential business data.
- Do not expose internal cost, markup, hidden pricing reference fields, stack traces, secrets, raw prompts, raw provider errors, request headers, or private file paths in customer-facing UI.
- Use role-based access control for pricing reference management, profile management, usage records, and support diagnostics.
- Keep destructive actions reversible where practical, or require explicit confirmation when they cannot be undone.
- Assign support-safe error or ticket references for user-visible failures; keep detailed diagnostics server-side only.
- Keep logs privacy-minimized and redact secrets, tokens, API keys, Authorization headers, cookies, raw images, and long customer text.
- Staff email in logs: only a logged failure with an error reference records a staff email, in its own `staff_email` field, so support can tell who hit it. It is the email of the person signed in when the failure happened. A refused sign-in has nobody signed in, so it records the typed email only when that is an approved staff email; anything else typed there, a password included, is never logged. Ordinary log lines, AI usage records, AI log summaries and the forensic tables keep the coded ID. The email never reaches a page, an error message or a Quotation API answer, and it is removed with its log line under the 90-day limit. `docs/hosted-observability-policy.json` names this one exception and `scripts/verify_hosted_observability.py` checks it.
- Store usage records per authenticated user/account in production, including provider, model, mode, image count, token usage when available, estimated cost, status, and error reference.
- Use AI usage records for abuse prevention, cost control, security review, support diagnostics, and billing/entitlement enforcement.
- Usage records must be sufficient to identify and block abusive users or accounts, but must not store raw prompts, raw uploaded files, raw generated quotations, API keys, cookies, Authorization headers, or long customer text.
- SQAG telemetry is a separate metadata-only forensic record. Its allowlist is limited to workspace and pseudonymous actor references, safe action/run/session/support references, bounded event/status/failure fields, deployment revision, duration, AI provider/model/reasoning/purpose/route, retry lineage, truthful usage/cost metadata, quota/rate-limit/abuse decisions, digests, and retention/lifecycle state.
- Telemetry must not store raw prompts, quote contents, briefs, uploads/images/PDFs, customer/company details, pricing or profile payloads, provider requests/responses, model outputs, arbitrary free-form text or JSON, credentials, tokens, cookies, authorization headers, connection strings, or private filesystem/provider metadata.
- Token and cost fields are nullable evidence: unavailable usage or cost remains unavailable and is never manufactured as zero. Existing logs remain transport-only and must not become a second telemetry store.
- Support user-level and account-level AI rate limits, spend caps, temporary blocks, and audit records for block/unblock decisions.
- Define and enforce retention periods for uploads, generated files, AI payloads, usage records, and logs before production launch.
- Provide a user support path for access, correction, deletion, portability, restriction/objection, and consent withdrawal requests where applicable.
- Do not add analytics, trackers, pixels, external scripts, or third-party embeds without explicit privacy review and user notice/consent where required.
- Document every AI provider and infrastructure sub-processor before production launch.
- Review cross-border transfer requirements before sending personal data or confidential business data to any provider outside the user's jurisdiction.

## Current Behavior

- The internal app has staff sign-in, keeps profiles, pricing references and quotes as database rows per workspace, and keeps files in object storage. Retention periods for records and files are in `docs/internal-alpha-retention-policy.json`, and for live logs in `docs/hosted-observability-policy.json`; an operator runs the deletion tools in `docs/platform-scoped-storage-mode.md`, and nothing schedules them.
- The privacy notice (`/privacy`) and terms (`/terms`) pages are served by the app and open without sign-in.
- In local mode the app writes generated files under local repo output directories and diagnostics under the root `_logs` folder.
- A quote's one 3D design file is kept with the quote's other files, deleted with the quote, and never sent back to the browser. The page does not take one yet.
- When a staff quote with a 3D file is analysed, the file itself and its name never go to the AI provider. What was read from it does: pictures of the model (made by the 3D converter, or the ones inside a design package; a `.glb` with a picture or PDF beside it adds none), the names and types of its parts, their labels, materials and counts, the booth's open sides and height limit where the file states them, sizes of the booth and its parts where the file's sizes can be trusted, and the app's own notes about the reading. Names, labels and materials are text the designer typed into the file, so they can hold a client's name.
- The 3D converter is the app's own Blender helper, not an outside provider. It gets the file and its type, with no quote, customer or file name. What it answered (pictures and measurements) is kept in the app's memory for at most two unused hours, or until a quote that used it is deleted or no longer holds the file.
- The Quotation API takes design packages and `.glb` files on its own route; nothing above changes what it sends.
- Uploaded images, uploaded PDFs, rendered PDF page images, and quote data may be sent to the configured AI provider when analysis is run. The client's name, address and contact person, the quotation title, the company profile and the names of uploaded files are never part of that request; staff's own words in Known details, and whatever a file shows, are.
- All maintained AI inference uses the OpenRouter Responses gateway, with an explicitly configured model and provider endpoint for each operation and no direct OpenAI or DeepSeek inference transport or provider/model fallback.
- Pricing references saved in local mode are stored as packs in the git-ignored `_pricing-references` folder unless another folder is set.
- Error UI should show a short retry/support message with an error reference, while detailed provider errors stay in server-side logs.

## Public Launch Checklist

Parts of this list exist for the internal app; check each one again before any
external launch.

- Publish the current privacy notice and link it from the app shell.
- Publish reviewed Terms of Use and any required data-handling notice or agreement before external customer access.
- Replace local-only role simulation with authenticated users and durable account/user IDs.
- Add database-backed user/account data partitioning with row-level access controls.
- Add privacy-minimized usage/cost logging per user and account, plus an owner/admin usage view for abuse detection, cost control, and billing support.
- Add retention/deletion jobs for uploads, generated quotes, logs, and AI payload records.
- Finalize support contact details and data request workflow.
- Complete AI provider data processing and sub-processor review.
- Review PDPA/GDPR lawful basis, consent/notice language, data transfer clauses, and DPA/SCC needs with counsel.
