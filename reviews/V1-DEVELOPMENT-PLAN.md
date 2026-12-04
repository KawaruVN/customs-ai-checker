# V1 integrated implementation — developer plan

Date: 2026-12-03 (Asia/Saigon)
State: IN_PROGRESS; Gemini independent review pending.
Base: df9cf1b7aa17ea74d573e23829b25594fc183829
Branch: codex/v1-completion

Owner authorized completion of the full V1 application and Git publication. This
supersedes the earlier per-child stop-before-next-task instruction for development;
it does not invent independent approval or change business source requirements.
All existing uncommitted TASK-008A files are preserved.

## Implementation order and acceptance

1. Preserve 008A's exact 24+2 config/contracts; complete 008B–E headers/references,
   exact-kind safety gate, transport v3 persistence and native integration tests.
2. TASK-016: separate ArrivalNotice evidence, conservative SEA/AIR extraction and
   lifecycle/scope/unit distinctions. No AN aliases in transport config.
3. TASK-017: typed manual/structured declaration intake and immutable draft history.
4. TASK-009–012: deterministic normalization, explicit relationship/item matching,
   versioned checks, required-source decisions, coverage and separate reconciliation /
   declaration compliance / readiness outcomes.
5. TASK-013–015: local API/UI, evidence report, correction/recheck with stale report
   detection, synthetic golden integration and full regression.
6. Development harness records reproducible actual checks. No dependency installation
   or production orchestration framework is needed.

## Technical boundaries for review

- Existing canonical schema 0.1 and extraction envelopes Invoice v1 / Packing v2
  remain intact. Planned Transport v3 extends the existing strict codec. AN and
  declaration workflow snapshots use a separate explicit dossier contract, not an
  invented transport envelope or silent mutation of historical extraction payloads.
- Additive workflow SQLite tables retain versioned drafts, reports and audit events.
  Explicit expected-version checks prevent lost updates; reports become stale when
  inputs, extraction or source fingerprints change. Old evidence remains inspectable.
- User-supplied catalog versions and mapping evidence are required for SEA declaration
  loading-place mapping. Unknown mapping, unit, scope or active revision is BLOCK.
- No unverified legal conclusions. Conditional permit applicability, HS responsibility,
  insured value vs premium, and included freight/insurance costs stay explicit.
- Local interface is an internal decision-support prototype, not authenticated public
  hosting or automatic VNACCS transmission. Any unsupported critical check is visible
  as NOT_CHECKED + BLOCK, never silently counted as PASS.

## Required evidence

Focused module tests, native file/persistence tests, golden AIR/SEA policy cases,
API create/upload/process/draft/check/report/correct/recheck tests, backward-compatible
full pytest and git diff --check. Actual results and open limitations are recorded
after execution; none is assumed in this plan. Gemini independently reviews final diff.
