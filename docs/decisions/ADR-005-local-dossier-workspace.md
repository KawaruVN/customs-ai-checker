# ADR-005 — Local dossier contracts and storage

Status: Proposed. Implemented on `codex/v1-completion` for independent review.
Date: 2026-12-04.

The integrated V1 workspace needs to bind current document facts, a structured
declaration and each check to a reproducible source snapshot. It also needs to
read existing SQLite extraction history.

| Version domain | Implementation |
|---|---|
| Canonical data | Existing schema 0.1. Uses Party, CanonicalField and the original document models. |
| Document extraction | Existing Invoice v1 and Packing List v2, plus Transport v3 for B/L and AWB in the existing extraction table. |
| Arrival Notice | Separate `arrival-evidence/1` storage with a typed result and candidate-value tags. No transport envelope assignment. |
| Workspace | `dossier/1` binds document IDs, active extraction IDs, source hashes, operations evidence and manually supplied declaration facts. |
| Policy and rules | `OP-AN-DECL:1` controls source authority and gates. `data-validation:1` supplies versioned arithmetic checks. |

The workflow repository creates additive tables for shipments, AN evidence, draft
versions, reports, history and exception receipts. The repository's shipment
draft version is the concurrency token for saves, reports and exception actions.
The declaration object carries its own intake identity and supplied revision.
An expected-version check protects saved drafts against lost updates. The
report represents one immutable draft and source snapshot. Policy/configuration,
source and draft changes make prior reports stale.

The existing transport classifier is a routing hint. The transport service
requires independent safe source content to establish B/L or AWB and refuses
Arrival Notice, standalone manifest, Sea Waybill and conflicting kind evidence.
Document bytes and stored extraction evidence govern EXTRACTED claims. A reviewer
credential is required to save a proposal that changes or deletes extracted fields.
Manual proposals are recorded in the draft without physical extraction claims.
The checker reads the original fields and blocks readiness while a proposal remains
unresolved. Structured declaration intake accepts MANUAL fields without extraction claims.

Packing List totals are reconciled with AN at the same scope. Gross-weight unit
evidence for the Packing List and transport document is parsed separately from
the original file on the same sheet or page as gross weight. The canonical models
and extraction envelopes retain their existing shapes. Explicit master/house
labels require a scope mapping beyond this workspace and prevent readiness.

The workspace can reconcile net weight when both AN and Packing List supply
comparable evidence, and compare seal references as independent lists.
Optional declared item codes/model identifiers are keyed by the exact
declaration-line reference in the dossier contract. Conditional document
identity requires a supported title and physical reference on the original
file, followed by an explicit applicability and scope decision. These
observations do not establish the legal validity of a document.

The loopback workspace assumes trusted local operators and local file access.
Optional configured operator credentials protect draft writes and exception
requests. The verified actor is recorded in the draft history.
Exception acceptance additionally requires a configured reviewer credential.
The acceptance receipt binds the reviewer, exact exception facts and policy to
the current input hash. A report preserves the underlying discrepancy even
when an authorized exception permits readiness. Public hosting would require
its own authentication, authorization and deployment design.
