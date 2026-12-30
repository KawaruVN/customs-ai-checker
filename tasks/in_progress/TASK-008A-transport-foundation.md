# TASK-008A — Transport Extraction Foundation & Contracts

Status: IN_PROGRESS<br>
Priority: P1<br>
Parent: TASK-008<br>
Developer: Codex — Main Developer<br>
Reviewer for integrated V1: Gemini<br>
Final Approver: ChatGPT — Project Leader / Architect<br>
Dependencies: TASK-007 DONE; documentation amendment closed (commit c8032cc); separate implementation authorization required<br>
Reported pre-task baseline: 1422 passed / 0 failed / 0 skipped / 2 warnings (Python 3.13.14, pytest 9.1.1); not rerun by the docs-only amendment

Development started: 2026-10-30 under Project Leader authorization.<br>
Base: `df9cf1b7aa17ea74d573e23829b25594fc183829` (latest fetched origin/main; amendment closure verified).<br>
Branch: `task/008a-transport-foundation-v2`; original local/remote 008A branch preserved at `bb7ce06`.<br>
Independently run baseline before source changes: **1422 collected, 1422 passed, 0 failed, 0 skipped, 2 warnings, 47.70s** (Python 3.13.14, pytest 9.1.1). Default sandbox runs encountered temp-directory setup errors and an asyncio socketpair hang; the complete baseline passed outside that sandbox with a fresh explicit writable `--basetemp`. No existing tests were modified.

---

## 1. OBJECTIVE

Establish the foundational configuration, multilingual alias dictionaries (EN, VI, ZH), strict CWD-independent configuration loader, and provider-neutral typed result contracts for Bill of Lading and Air Waybill extraction, without implementing document interpretation or parser routing.

---

## 2. AUTHORITATIVE INPUTS & GOVERNANCE

- Follow `PROJECT_CONSTITUTION.md`, `MASTER_SPEC.md` (Section 13, Sections 54–56), `ARCHITECTURE.md` (Section 61), and `docs/DATA_SCHEMA.md`.
- `TransportDocument`, `CanonicalField`, `Party`, and `ValueOrigin` in `src/customs_ai/domain/schema.py` remain the authoritative canonical source of truth.
- Preserve existing Commercial Invoice and Packing List configurations, models, and test baselines.
- Reuse established primitives: `normalize_alias`, `parse_decimal`, `parse_date`, `ExtractionStatus`, `ExtractionIssue`, `ExtractionCandidate`.
- Read [ADR-004](../../docs/decisions/ADR-004-arrival-declaration-source-policy.md), [document inventory](../../docs/DOCUMENT_INVENTORY.md) and [source matrix](../../docs/DECLARATION_FIELD_SOURCE_MATRIX.md) for source-authority and future coverage boundaries. Approved Owner policy does not expand this foundation's paths or imply that a transport extraction result is shipment PASS.
- **Start gate**: satisfied on 2026-10-30: closure `df9cf1b` verified on fetched origin/main, explicit Project Leader development authorization received, pristine full baseline passed; task moved to IN_PROGRESS before implementation.

---

## 3. IN SCOPE & DELIVERABLES

1. **Configuration Specification (`config/transport_extraction.yaml`)**:
   - Comprehensive multilingual aliases (English, Vietnamese, Traditional/Simplified Chinese) for ocean (B/L) and air (AWB) shipping.
   - Target header paths (24 paths):
     - Document ID: `document_number` (B/L No, AWB No, Waybill No)
     - Parties: `shipper.name`, `shipper.tax_id`, `shipper.address`, `consignee.name`, `consignee.tax_id`, `consignee.address`, `notify_party.name`, `notify_party.tax_id`, `notify_party.address`
     - Transport details: `vessel`, `voyage`, `flight`
     - Locations: `port_of_loading`, `port_of_discharge`, `place_of_receipt`, `place_of_delivery`
     - Dates: `etd`, `eta`
     - Cargo summary: `package_count`, `package_type`, `gross_weight`, `volume`
     - Commercial terms: `freight_term` (Prepaid, Collect)
   - Logistics reference list paths (2 paths):
     - `container_numbers`, `seal_numbers`
   - These are exact approved sets: no additional AN fields/aliases, no omitted party `tax_id`, and no relaxed exact-path validator. General Waybill labels apply only within authorized AWB/B/L context and never authorize Sea Waybill/AN/standalone manifest input.
   - Non-header boundary labels (`_NON_HEADER_LABELS`) to prevent party/logistics cross-contamination.

2. **Configuration Loader & Validator (`src/customs_ai/extraction/transport_config.py`)**:
   - CWD-independent default configuration loading using `pathlib.Path(__file__)`.
   - Strict validation: exact approved path coverage, rejection of unknown/missing keys, malformed YAML, non-string/blank aliases, duplicate aliases, and within-context alias collisions.
   - Immutable configuration dataclass/model.

3. **Typed Result Contracts (`src/customs_ai/extraction/transport_models.py`)**:
   - `TransportExtractionResult` (and/or `TransportHeaderExtractionResult`) holding canonical `TransportDocument`, explicit `ExtractionStatus`, list of `ExtractionIssue`, and list of `ExtractionCandidate`.
   - Strict field definitions with no unauthorized business fields or mutable shared default containers.

4. **Comprehensive Unit Test Suite**:
   - `tests/unit/test_transport_config.py`: configuration validation, path verification, alias conflict detection, CWD independence.
   - `tests/unit/test_transport_models.py`: result contract instantiation, status invariants, candidate preservation, immutability.

---

## 4. ARCHITECTURAL BOUNDARIES & SAFETY INVARIANTS

1. **Canonical Schema Stability**:
   - Zero changes to `src/customs_ai/domain/schema.py` and zero changes to the SQLite database schema.
   - `etd` and `eta` are typed `CanonicalField[date]`; `package_count`, `gross_weight`, and `volume` are typed `CanonicalField[Decimal]`.
   - `container_numbers` and `seal_numbers` are `list[CanonicalField[str]]`.

2. **Sea Waybill Classification Gap**:
   - `SEA_WAYBILL` is not present in `DocumentType`. Do NOT add `SEA_WAYBILL` to the enum or silently alias it to `BILL_OF_LADING`. Document this boundary explicitly.
   - Existing keyword-based classification can confuse unsupported documents containing Bill/AWB references. The exact-kind gate and any necessary separately approved classifier change are dependencies for TASK-008D/E, not classification implementation in TASK-008A.

3. **Party Role Separation**:
   - `shipper`, `consignee`, and `notify_party` represent distinct transport roles and must never be conflated with commercial `seller`/`buyer` or customs `importer`/`exporter`.

4. **No Container-Seal Pairing Assumption**:
   - Position in `container_numbers` does not imply pairing with the same position in `seal_numbers`.

5. **No Document Interpretation**:
   - No PDF or Excel parsing, no OCR invocation, no persistence calls, and no external AI services in TASK-008A.

---

## 5. OUT OF SCOPE

- Document parsing or extractor implementations (deferred to TASK-008B and TASK-008C).
- Persistence integration or database operations (deferred to TASK-008D).
- Classification engine alterations or new classification rules.
- AN extraction, AN aliases/contracts, standalone manifest or road/rail/multimodal extraction; required-source policy execution and declaration intake (planned in [TASK-016](../todo/TASK-016-arrival-notice-evidence.md), [TASK-017](../todo/TASK-017-declaration-intake.md) and downstream checking tasks).
- Cross-document validation, matching, or normalization.
- UI, CLI endpoints, or REST API controllers.

---

## 6. ACCEPTANCE CRITERIA

- [ ] AC-01: Canonical `TransportDocument` remains authoritative without modification.
- [ ] AC-02: `config/transport_extraction.yaml` covers all 24 approved header paths and 2 reference list paths in EN, VI, and ZH.
- [ ] AC-03: `transport_config.py` enforces exact path sets, rejects malformed/duplicate aliases, and resolves CWD-independently.
- [ ] AC-04: `transport_models.py` defines strict result contracts reusing canonical types, `ExtractionStatus`, `ExtractionIssue`, and `ExtractionCandidate`.
- [ ] AC-05: Unit tests pass 100% and pre-existing 1422 tests remain fully green.
- [ ] AC-06: Zero changes to production parsing, classification, or persistence code.
- [ ] AC-07: Exact 24-header/2-list path-set tests retain the three party tax IDs, reject extra/missing paths and prevent AN aliases from entering this configuration; no source-authority/business PASS is inferred from a valid extraction contract.

---

## 7. REVIEW & APPROVAL GATES

- **Before Development**: documentation amendment closed (commit c8032cc, closure df9cf1b); separate Project Leader authorization and baseline verified; task IN_PROGRESS. Independent review/approval remains pending.
- **Developer Handoff**: Codex must present implementation diff, test evidence, and self-review.
- **Independent Technical Review**: Antigravity reviews code, contract compliance, and executes adversarial probes.
- **Project Leader Approval**: ChatGPT approves for Pull Request creation and merge.
- TASK-008B begins only after this child is approved and merged, with separate authorization. This docs amendment does not mark any implementation criterion complete.

## 8. DEVELOPER COMPLETION REPORT — 2026-10-30

READY FOR INDEPENDENT REVIEW — NOT YET APPROVED

Status remains IN_PROGRESS. Antigravity review and Project Leader approval are
pending; no task is marked DONE, no TASK-008B work is started.

### Preflight and implementation

- No AGENTS.md found. Read the Constitution, current Master/Architecture/schema,
  TASK-008/008A, accepted ADR-004, canonical models and existing extraction primitives.
- Pristine working tree before changes. `git fetch origin` verified latest main and
  closure `df9cf1b7aa17ea74d573e23829b25594fc183829`; accepted amendment commit
  `c8032cc507a658e76fd7dc481ac683f8e61c428d` is its ancestor. Base SHA is `df9cf1b`.
- Local/remote `task/008a-transport-foundation` were both at `bb7ce06` with no unique
  commits beyond main. Preserved them and created `task/008a-transport-foundation-v2`
  directly from fetched origin/main; no force/reset/stash/clean used.
- Added only the five authorized implementation/test files:
  `config/transport_extraction.yaml`,
  `src/customs_ai/extraction/transport_config.py`,
  `src/customs_ai/extraction/transport_models.py`,
  `tests/unit/test_transport_config.py`, `tests/unit/test_transport_models.py`.
  Documentation changes are this task's TODO→IN_PROGRESS move, parent child-status
  consistency and README current work/results. No approved specification was changed.
- YAML has exactly 24 header paths and 2 reference-list paths; all three transport
  parties retain name/tax_id/address. Every path has EN/VI/ZH vocabulary with explicit
  simplified/traditional alternatives where applicable. Boundary labels are fences,
  not extra canonical paths; default vocabulary has no AN title/field aliases.
- Public config roots: `headers`, `reference_lists`, `boundary_labels`. The loader
  resolves its default using `Path(__file__)`; explicit relative paths use caller CWD.
  Safe YAML rejects duplicate/non-string mapping keys, merge keys, unsafe tags,
  malformed/nonmapping/invalid-UTF8 content. Exact paths, required roots, nonempty
  string aliases and normalized collisions fail explicitly, with no silent overwrite.
- Headers/references share a future label-search namespace, so exact normalized
  collisions between either map or boundary labels are rejected. Specific prefix
  overlaps and literal punctuation remain distinct under the existing `normalize_alias`.
  This defines vocabulary only; it does not implement matching or longest-label parsing.
- Config is frozen with detached mapping proxies and tuple aliases/boundaries. Its
  serializers return detached plain dictionaries/lists for JSON and revalidation.
- `TransportExtractionResult` has exactly `transport_document`, `status`, `issues`,
  `candidates`. It reuses the canonical model/status/issue/candidate types and revalidates
  detached nested snapshots, including mutated instances. EXTRACTED rejects empty or
  present-but-unresolved canonical values and review-required issues. Optional fields
  remain None/empty lists; no fake confidence, geometry, business PASS or pairing.

### Actual environment and verification

Windows 11 (10.0.26200), Python 3.13.14, pytest 9.1.1, Pydantic 2.13.5,
PyYAML 6.0.3. No dependencies added; no existing tests modified.

| Run | Collected | Passed | Failed | Skipped | Warnings | Runtime |
|---|---:|---:|---:|---:|---:|---:|
| Pristine full baseline | 1422 | 1422 | 0 | 0 | 2 | 47.70s |
| Focused config + result contracts | 151 | 151 | 0 | 0 | 0 | 2.68s |
| Full regression after implementation | 1573 | 1573 | 0 | 0 | 2 | 65.57s |

The 151 added cases are 86 config and 65 model cases. Baseline agrees with the
reported 1422; final total is exactly 1422 + 151. No skipped/xfail cases conceal failures.
The same two pre-existing warnings occur in baseline/regression: Starlette's httpx
TestClient deprecation and AnyIO BlockingPortal alias deprecation. No warning suppression
or dependency change was used.

Final static checks: `git diff --check` exit 0; index diff exit 0; protected source/
specification and all existing-test diffs exit 0. The five new source/test/YAML files
also have no trailing whitespace. Read-only checks verified 16 documentation links,
31 unique task IDs, the single moved 008A task and JSON Schema generation for both
new models. A first ad hoc task-header scan was corrected to read existing UTF-8 BOM
files (`utf-8-sig`); no existing task document was changed to satisfy that check.

Commands (from repository root, each with a verified new writable temporary directory):

```powershell
python -m pytest -q -o faulthandler_timeout=60 --basetemp="$taskBaselineTemp"
python -m pytest tests/unit/test_transport_config.py tests/unit/test_transport_models.py -q --basetemp="$taskFocusedTemp"
python -m pytest -q -o faulthandler_timeout=60 --basetemp="$taskRegressionTemp"
git diff --check
git diff --cached --quiet
git diff --quiet HEAD -- src/customs_ai/domain src/customs_ai/classification src/customs_ai/parsers src/customs_ai/repositories src/customs_ai/application config/invoice_extraction.yaml config/packing_extraction.yaml tests/unit/extraction PROJECT_CONSTITUTION.md MASTER_SPEC.md ARCHITECTURE.md docs/DATA_SCHEMA.md
```

Temporary directories were under the permitted external visualization workspace
`C:\Users\Admin\.codex\visualizations\2026\10\28\01a18212-ed4e-7e31-965f-795818366de2`:
baseline `pytest-008a-baseline-native-325d1163ca4a4e41a50ecc2f877a937d`, focused
`pytest-008a-focused-b8026c84bd34408a98eb6bca377240b8`, regression
`pytest-008a-regression-3d8573067d3d4d0da8460d321eee1a3c`.
Do not reuse an existing pytest basetemp containing needed files.

Initial default-sandbox baseline was interrupted after repeated setup errors creating
numbered pytest temp directories; diagnostic `python -m pytest -x -q --tb=short` gave
1 setup error and 2 warnings in 1.60s. With a writable temp directory, the sandbox then
hung at the existing health TestClient. A 15-second faulthandler trace showed asyncio
waiting in `socket._fallback_socketpair`/`accept`. Those runs were incomplete environment
diagnostics, not passing baselines or assertion regressions. Complete baseline/regression
were run outside that Windows sandbox with explicit fresh basetemp; focused tests needed
only the writable basetemp. No source/test workaround was made.

### Acceptance and self-review evidence (developer verification only)

| Criterion | Developer evidence; independent review pending |
|---|---|
| AC-01 | Canonical schema untouched; config paths resolve to existing TransportDocument/Party; canonical aggregate compatibility covered. |
| AC-02 | Independent exact 24+2 sets, all field languages, three tax IDs, representative simplified/traditional labels tested. |
| AC-03 | Unknown/missing roots/paths, duplicate aliases and valid-config duplicate YAML keys, unsafe/malformed input, CWD independence and deep config immutability tested. |
| AC-04 | Exactly four result fields; canonical date/Decimal/string/list types, status/issues/candidates/provenance, default/caller isolation and nested mutation rejection tested. |
| AC-05 | Focused151 and full1573 pass; pristine1422 independently verified with no failures/skips. |
| AC-06 | Protected parser/classifier/repository/application/domain paths and old Invoice/Packing config/tests unchanged; no new runtime imports into services. |
| AC-07 | Exact paths reject extras/missing fields; default config excludes AN aliases; no source-authority/PASS fields or classifier implementation introduced. |

Internal read-only QA also ran focused tests and malformed YAML/type/collision probes;
it found no blocking defect. This is developer self-review, not Antigravity approval.

### Limits and independent review targets

- No document content interpretation, source verification, parser/OCR/provider calls,
  classification/enum/schema/DB/codec/service/API/UI or later-task logic is implemented.
  GAP-CLASSIFIER-008 remains OPEN after 008C/before 008D; not a dependency on 016B.
- The structural loader cannot prove the semantic meaning of arbitrary custom alias
  strings. Default aliases exclude AN; later field-role and exact-kind gates must reject
  invalid use. Do not interpret a valid config/result as shipment authority or PASS.
- Result freeze is intentionally shallow: nested canonical models and required lists
  keep existing mutable contracts. Inputs are detached; consumers must revalidate at
  boundaries after mutation. Config alias containers themselves are deeply immutable.
- Existing candidate union types are preserved in Python-mode validation. Plain JSON
  is not a lossless discriminator for every union scalar type; no storage tags or new
  envelope version are invented here. Future 008D codec design owns that boundary.
- Antigravity should independently check all new files, exact paths/aliases and YAML
  duplicate-key behavior, immutability and unsafe-copy revalidation, nested type/status/
  provenance preservation, scope limits and full regression under a usable environment.
- No commit, push, PR, merge or task closure. No implementation of TASK-008B or a
  classifier fix. Handoff stops at independent review.
