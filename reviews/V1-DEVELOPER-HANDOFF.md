# V1 developer handoff for Gemini

Date: 2026-12-04. Review status: **PENDING**.
Base: `df9cf1b7aa17ea74d573e23829b25594fc183829` (verified against `origin/main`).
Branch: `codex/v1-completion`.

## Local acceptance candidate

After the QA fix at `2fcf5c2`, the V1 branch adds native-file SEA acceptance
coverage alongside AIR, net-weight reconciliation, exact declared item code
and model comparisons, independent seal checks, and conditional document
reference evidence. The UI allows explicit revision exclusion and re-selection,
groups report findings and links them to file locations. Excel and JSON exports
preserve historical readiness and mark stale results. Excel writes document text
as text cells, even when it starts with a formula character. Configured
operator credentials can protect draft writes without changing canonical or
legacy extraction formats.

- Regressions include SEA wrong place → BLOCK → correct place → READY,
  current and stale Excel reports with physical evidence, C/O and permit
  reference mismatch/absence, protected draft writes and false secondary
  declaration identifiers.
- Browser smoke test: created a local synthetic dossier, saved an item model
  with leading zeros, saw grouped blocking findings and downloaded Excel.
- Final full run: `scripts/verify.ps1` on Windows, Python 3.13.14, pytest 9.1.1.
  **1825 collected and passed, 0 failed, 0 skipped, 2 existing warnings in
  75.76s.** Git whitespace and embedded JavaScript syntax checks passed.
- Independent re-review and authorized real-document acceptance remain pending.
  The local workflow abstains on unsupported PDF line tables and unresolved
  master/house or split scopes. Official catalogs and legal validation are
  supplied or made by the responsible operator.

## Response to independent review

Independent QA returned REQUEST CHANGES on `82964c2`. The developer reproduced
both blocking HTTP cases before changing the code. The results below describe
the follow-up patch, which awaits independent re-review.

- Packing List counts, package kind and gross weight now compare with AN at an
  established scope. The gross-weight unit must come from a separate explicit
  label on the same page or sheet. Missing units or split scopes block. In the
  native regression, Packing List 7 pieces / 999 kg versus AN and AWB 2 / 113
  returns lane A ERROR with original PDF/XLSX grounding. Net exceeding gross on
  the same document also blocks.
- A source edit requires a configured reviewer credential. A claimed extraction
  page, cell, method or confidence on a manual change is refused. A valid
  credential can record a proposal, with the authenticated actor in history.
  The checker still uses the stored originals and blocks readiness until the
  proposal is resolved. The 108/113 kg case retains AN 113 kg on page 1 and the
  discrepancy after the proposed manual change to 108 kg.
- Explicit master/house labels require a scope mapping and cannot be relabeled
  as direct by the client. Combined AN weight labels now emit a review issue
  instead of silently disappearing.

Final patch verification on Windows, Python 3.13.14 and pytest 9.1.1:

| Check | Collected | Passed | Failed | Skipped | Warnings | Runtime |
|---|---:|---:|---:|---:|---:|---:|
| Eight focused test files | 392 | 392 | 0 | 0 | 2 | 17.85s |
| Full pytest through `scripts/harness_pytest.py` | 1814 | 1814 | 0 | 0 | 2 | 67.63s |

The reviewer’s original H1 and H3 probes also passed. H2 now has a native-file
regression that expects rejection of fabricated provenance and verifies both
unauthenticated and authenticated correction attempts. Git whitespace and
`node --check` passed. The earlier results below apply to the original review commit.

| Task | Implementation submitted for review | Main evidence and open coverage |
|---|---|---|
| TASK-008A–E | 24 transport header paths and 2 reference-list paths, strict configuration, B/L/AWB extraction, kind gate and envelope v3 | Transport unit and storage/native-file tests. `GAP-CLASSIFIER-008` is addressed at the service gate. The general classifier enum and behavior are unchanged. |
| TASK-016A–D | Separate SEA/AIR AN, physical provenance, candidate/issues history and persisted evidence | Real AN upload and original byte retention. Exact one-bill/one-AN scope is supported. Cross-level and split relationships need additional evidence or design. |
| TASK-017 | Structured/manual intake, honest origin, versioned draft snapshots and declaration context/catalog evidence | Strict models and HTTP history, CAS, source ownership and forged provenance regressions. The policy field matrix serves as the coverage reference. Separate registry metadata and unsupported intake fields remain review points. |
| TASK-009–011 | Conservative exact normalization and matching, versioned YAML arithmetic rules | Decimal precision, unit conversion, ambiguity and multiple invoices with explicit line references. Configurable legal evaluation remains unchecked absent verified applicability and sources. |
| TASK-012 | Separate source reconciliation, declaration compliance and readiness across DF-01 to DF-26 | Synthetic SEA/AIR policy cases, missing/revised AN, unit/role conflicts, and stale or unauthorized exceptions. Unsupported tax/seal reconciliation blocks. |
| TASK-013–014 | Loopback UI and API, provenance and actions in report, JSON export, revisions and recheck | Browser create/save/check smoke test. API tests cover export, stale reports and credential-bound exception request/acceptance. |
| TASK-015 | Synthetic risk cases and regression, including a full native-file AIR dossier | XLSX Invoice + XLSX Packing + PDF AWB + PDF AN → process → wrong gross weight BLOCK → save correction → READY. Positive SEA through HTTP uses persisted synthetic extraction evidence. Representative authorized real-document acceptance data are pending. |

See [ADR-005](../docs/decisions/ADR-005-local-dossier-workspace.md) for version
boundaries and [local workspace instructions](../docs/V1_LOCAL_WORKSPACE.md) for
operator flow and limitations. The original task specs preserve their planning
criteria. This table records the implementation submitted for review, with
independent approval and closure pending.

## Verification

- Windows, Python 3.13.14, pytest 9.1.1.
- Focused suite before the last golden test addition: 380 passed, 0 failed,
  0 skipped, 2 warnings, 14.08s. The final full suite includes the golden test.
- Full: `.\scripts\verify.ps1 -OutputDirectory <new-absolute-directory-outside-repo>`.
  Collected 1805, passed 1805, failed 0, skipped 0, 2 warnings, pytest 65.30s.
  Both warnings are existing Starlette TestClient/httpx/AnyIO deprecations.
  The harness saves actual summary JSON, JUnit and pytest log outside the repository.
- Browser: created a synthetic AIR dossier, saved version 1, and saw BLOCK and
  NOT_CHECKED with missing evidence. The native end-to-end fixture also verifies
  the saved export after correction. No customer data were used.
- Embedded JavaScript passed `node --check`. Git whitespace checks passed for
  staged and working changes. All 26 local links in the nine staged Markdown
  files resolved. The final launch returned HTTP 200 and health status `ok`.

## Independent review focus

1. Challenge false readiness with wrong source kind, scope, units, active revision,
   unsupported fields and explicit exclusions. Try source text or OCR candidates
   that mention a transport identifier without establishing its document type.
2. Check exact party roles and document-to-line relationships. Verify that
   mismatched references, unknown catalogs and critical incomplete findings block.
3. Exercise replacement of an active extraction, old report staleness and
   independent exception acceptance. Compare Invoice v1, Packing v2 and Transport
   v3 history and ensure the database retains source values.
4. Review the documented gaps against V1 production acceptance. Pay particular
   attention to authenticated multi-user deployment, official catalog provenance
   and real-document coverage before operational rollout.
