# SQAG Documentation Index

This index describes the active documentation set for the internal SQAG/SAQG
quote-generator module. SQAG owns the quote-specific local workflow. Future
platform concerns belong in `Swooshz-com/swooshz-platform`.

All rights are reserved: see [LICENSE](../LICENSE).

## Source Map

See [the repo map](repo-map.md) (`docs/repo-map.md`) for parts, entry points, sources of truth and ownership.

## Current Docs

- `docs/README.md`: this index. Every file in `docs/` has a line here.
- `docs/ARCHITECTURE.md`: how drafting, pricing, the quote service, request
  database work, access checks, publication and generation records fit together.
- [Plan limits](plan-limits.md): everything a purchased plan could change, with today's values, and
  the safety limits staff can meet. Made from `webapp/plan_limits.py`, the one home of those values.
- [Error codes](error-codes.md): the one list, and every place staff see a failure.
- [Quotation API contract proposal](quotation-api-v1.md) and
  [machine-readable spec](quotation-api-v1.openapi.json): proposed server-to-server
  estimates, confirmation, safe projections and offline fake-backed contract tests;
  no API runtime is implemented by these documents.
  `docs/api/quotation-api-v1-baseline.json` is the frozen copy the contract
  tests compare against.
- `docs/ui-design-standard.md`: how new or changed screens look and are
  checked, taken from the existing UI (type, colour, spacing, buttons, forms,
  containers, status, review checklist).
- `docs/blender-helper.md`: the locked-down Blender helper service that turns 3D files into
  pictures, measurements and a `.glb` (contract, controls, pinned files, measurements).
- `docs/testing-plan.md`: validation expectations for product, frontend,
  import/export, security, CI, and smoke-test changes.
- `docs/quote-engine-score.md`: how a person labels a job from its renders, and what
  `scripts/score_quote_engine.py` reports about an AI quote against those labels.
  Its made-up example files are `docs/examples/quote-engine-score/confirmed.json`,
  `links.json`, `mapped.json`, `pricing-reference.json`, `results.json` and
  `scope.json` in the same folder.
- `docs/quote-template-schema.md`: the quote template definition admins build in
  Settings > Quote Templates, and the rules every template must keep.
- `docs/trade-know-how-pack.md`: the trade tips the AI draft reads, one pack per
  industry.
- `docs/ai-gateway.md`: the one route for AI calls, its settings, limits and errors.
- `docs/internal-uat.md`: release UAT checklist the agent runs twice in a
  release, on the copy of live before the deploy and on live after it; the
  owner checks only its gaps.
- `docs/internal-uat-controls-allowlist.json`: screen controls the release UAT
  checklist leaves out, with the reason for each.
- `docs/internal-uat-deploy-auth-readiness.md`: existing gated single-instance
  internal UAT deploy/auth readiness notes, boundaries, smoke checks, and
  non-production limitations.
- `docs/internal-password-auth-mode.md`: canonical temporary staff password mode, admission, session revocation, and readiness contract.
- `docs/internal-uat-coolify-deploy.md`: release runbook for the internal app
  (rehearsal, live-data test, deploy, rollback).
- `docs/platform-launch-mode.md`: first SQAG-side Swooshz Platform launch
  consume adapter boundary, env flags and safe consume shape.
- `docs/platform-uat-smoke-runbook.md`: smoke test of the Platform to SQAG
  handoff.
- `docs/platform-integration-contract.md`: SQAG-side audit of the expected
  Swooshz Platform launch/auth/workspace contract, canonical `appKey=sqag`,
  completed Platform app-key migration, fail-closed behavior, and live hosted
  integration gaps.
- `docs/platform-scoped-storage-mode.md`: platform-workspace-scoped SQAG app
  data storage boundary, migration command, local-vs-database mode notes, and
  the draft file, retention and log maintenance tools.
- `docs/postgres-migration-runbook.md`: immutable PostgreSQL migration manifest,
  checksum ledger, read-only preflight, future operator sequence, and rollback
  constraints.
- `docs/runtime-privilege-contract.md` and `docs/runtime-privilege-contract.json`:
  the database rights the running app and the maintenance role may hold.
- `docs/internal-alpha-retention-policy.json`: how long records and files are
  kept, read by the retention checks. Its log period is for local testing only.
- `docs/hosted-observability-policy.json`: allowed log and monitoring fields
  and the 90 days live logs are kept, read by the synthetic hosted monitoring check.
- `docs/pricing-catalog-import.md`: current pricing-reference import behavior,
  AI normalization/enrichment contracts, save behavior, ordering, and deferred
  import items.
- `docs/ai-basis-chat-test-playbook.md`: AI basis chat test scope, mocked checks,
  live smoke guidance, and prompt/response expectations.
- `docs/privacy-pdpa-gdpr-baseline.md`: privacy and legal engineering baseline.
  Treat production and account-related entries there as future launch/platform
  blockers, not internal RC implementation work.
- `docs/current-cicd-status.md`: active GitHub Actions workflow, CI checks, and
  maintenance rule for CI/CD changes.
- `docs/pr-checks/quote-generator-pr-checklist.md`: PR review checklist and
  SQAG module boundary reminder.

Removed docs stay in Git history only.

## Scope

Current scope and what stays out of scope without the owner's explicit request
are in `AGENTS.md`. Platform-shell, app-registry and cross-app concerns belong
in `Swooshz-com/swooshz-platform`.

## Runtime And Private Asset Reminder

Internal SQAG testing should use clean local/runtime storage:

```powershell
QUOTE_DATA_ROOT=<local-runtime-data-root>
```

Private profile and pricing files stay outside the repository:

- `<private-profile-json-outside-repo>`
- `<private-pricing-xlsx-outside-repo>`

Do not commit runtime stores, private uploads, generated workbooks, generated
PDFs, real logos, workbook rows/cells, bank/payment data, customer data, or
private local paths.
