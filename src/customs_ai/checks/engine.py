"""Evidence-based document and declaration checks for the local V1 workflow.

Owner operational policy is separate from legal correctness. Every applicable
critical missing/unsupported check blocks readiness. No declaration is changed.
"""

from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
import re
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from customs_ai.domain.dossier import DossierInput, canonical_fields
from customs_ai.domain.enums import ValueOrigin
from customs_ai.matching.core import match_items
from customs_ai.normalization.core import exact_product, exact_sum, normalize_currency, normalize_identifier, normalize_unit, weight_in_kg
from customs_ai.rules.engine import POLICY_VERSION, evaluate_rule, load_rule_registry


class SourceValue(BaseModel):
    model_config = ConfigDict(extra="forbid")
    document_id: str
    extraction_id: str | None
    field_path: str
    raw_value: str | None
    value: Any
    source_hash: str | None
    origin: ValueOrigin | None = None
    reviewed_by: str | None = None
    page: int | None = None
    sheet: str | None = None
    cell: str | None = None


class CheckFinding(BaseModel):
    model_config = ConfigDict(extra="forbid")
    finding_key: str
    field_id: str
    rule_id: str
    policy_version: str = POLICY_VERSION
    lane: Literal["A", "B", "C"]
    status: Literal["PASS", "ERROR", "NOT_CHECKED", "NOT_APPLICABLE"]
    severity: str = "HIGH"
    critical: bool = True
    declaration_value: Any = None
    source_values: list[SourceValue] = Field(default_factory=list)
    required_source: str | None = None
    required_value: Any = None
    calculation: dict[str, Any] | None = None
    reason: str
    evidence_ids: list[str] = Field(default_factory=list)
    discrepancy_state: Literal["OPEN", "NONE"] = "NONE"
    exception_values: dict[str, str] | None = None
    accepted_exception_id: str | None = None
    next_action: str


class CheckReport(BaseModel):
    model_config = ConfigDict(extra="forbid")
    check_id: str
    input_hash: str
    source_input_hash: str
    policy_version: str = POLICY_VERSION
    registry_version: str | None = None
    created_at: datetime
    declaration_compliance: Literal["PASS", "BLOCK"]
    document_reconciliation: Literal["RECONCILED", "OPEN", "OPEN_ACCEPTED", "NOT_CHECKED"]
    readiness: Literal["READY", "BLOCK"]
    checks: list[CheckFinding]
    coverage: dict[str, str]
    limitations: list[str]


def dossier_fingerprint(dossier: DossierInput) -> str:
    payload = dossier.model_dump(mode="json")
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()


def source_snapshot_hash(dossier: DossierInput) -> str:
    payload = dossier.model_dump(mode="json", exclude={"exceptions"})
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()


def value(field):
    return field.normalized_value if field is not None else None


def _evidence(text):
    return type(text) is str and bool(text.strip())


def _field(obj, path):
    for name in path.split("."):
        obj = getattr(obj, name, None)
        if obj is None:
            break
    return obj


def _source(record, obj, path):
    item = _field(obj, path)
    if item is None or isinstance(item, list):
        return None
    return SourceValue(document_id=record.meta.document_id, extraction_id=record.meta.extraction_id,
                       field_path=path, raw_value=item.raw_value, value=value(item),
                       source_hash=record.meta.source_hash, origin=item.origin, reviewed_by=getattr(record.meta, "reviewed_by", None),
                       page=item.page, sheet=item.sheet, cell=item.cell)


def _list_sources(record, obj, path):
    items = _field(obj, path) or []
    return [SourceValue(document_id=record.meta.document_id, extraction_id=record.meta.extraction_id,
                        field_path=f"{path}[{i}]", raw_value=item.raw_value, value=value(item),
                        source_hash=record.meta.source_hash, origin=item.origin, reviewed_by=getattr(record.meta, "reviewed_by", None),
                        page=item.page, sheet=item.sheet, cell=item.cell)
            for i, item in enumerate(items)]


def _trusted(record, field):
    if field is None or value(field) is None or field.source_document_id != record.meta.document_id:
        return False
    if field.origin == ValueOrigin.EXTRACTED:
        valid_page = type(field.page) is int and field.page >= 1
        valid_cell = (_evidence(field.sheet) and type(field.cell) is str
                      and re.fullmatch(r"[A-Z]{1,3}[1-9][0-9]*", field.cell) is not None)
        if field.page is not None and not valid_page:
            return False
        return bool(field.raw_value and (valid_page or valid_cell))
    if field.origin == ValueOrigin.MANUAL:
        # A source correction is attributed by the local application's saved audit
        # history. A manually entered declaration is separate and needs no source ID.
        reviewer = getattr(record.meta, "reviewed_by", None)
        return bool(type(reviewer) is str and reviewer.strip() and record.meta.active_confirmed
                    and record.meta.active_evidence and record.meta.extraction_id and record.meta.source_hash)
    return False


def _eligible(record, scope):
    meta = record.meta
    return bool(meta.active_confirmed and meta.active_evidence and meta.extraction_id and meta.source_hash
                and meta.shipment_scope == scope and meta.hierarchy != "UNKNOWN" and not meta.requires_review
                and all(_trusted(record, item) for item in canonical_fields(record)))


def _packing_invoice_refs(record):
    return {normalize_identifier(value(item)) for item in record.packing_list.invoice_references}


def run_checks(dossier: DossierInput, *, authorized_acceptors: frozenset[str] = frozenset(), source_corrections=()) -> CheckReport:
    # Revalidate caller mutations instead of trusting mutable model instances.
    dossier = DossierInput.model_validate(dossier.model_dump(mode="python", warnings="error"))
    findings: list[CheckFinding] = []
    draft = dossier.declaration
    canonical = draft.canonical if draft else None

    def add(fid, lane, status, reason, *, key=None, rule="OP-READY-01", declared=None,
            sources=(), required=None, expected=None, critical=True, allow_exception=False, calculation=None):
        observed = [item for item in sources if item is not None]
        finding = CheckFinding(
            finding_key=key or f"{fid}:{lane}:{len(findings)}", field_id=fid, lane=lane,
            status=status, rule_id=rule, reason=reason, declaration_value=declared,
            source_values=observed, required_source=required, required_value=expected,
            calculation=calculation,
            critical=critical, discrepancy_state="OPEN" if lane == "A" and status == "ERROR" else "NONE",
            evidence_ids=[f"{s.document_id}/{s.extraction_id}/{s.field_path}/{s.page or s.sheet or ''}/{s.cell or ''}" for s in observed],
            next_action="Inspect evidence and resolve the discrepancy." if status == "ERROR" else "Supply current applicable evidence and recheck." if status == "NOT_CHECKED" else "No correction required for this check.",
        )
        if allow_exception and lane == "A" and status == "ERROR" and len({s.document_id for s in observed}) >= 2:
            expected_values = {s.document_id + ":" + s.field_path: str(s.value) for s in observed}
            if declared is not None:
                expected_values["declaration"] = str(declared)
            finding.exception_values = expected_values
            for exception in dossier.exceptions:
                if (exception.finding_key == finding.finding_key and fid in exception.field_ids
                    and exception.accepted_by in authorized_acceptors and exception.authority_confirmed
                    and exception.policy_version == POLICY_VERSION and exception.input_hash == source_snapshot_hash(dossier)
                    and exception.accepted_at <= datetime.now(timezone.utc)
                    and set(exception.document_ids) == {s.document_id for s in observed}
                    and exception.differing_values == expected_values and exception.evidence and exception.reason.strip()):
                    finding.accepted_exception_id = exception.exception_id
                    finding.next_action = "Authorized exception retained; discrepancy remains OPEN."
                    break
        findings.append(finding)
        return finding

    def compare(fid, declared, record, obj, path, *, rule="OP-READY-01", extra=(), normalizer=lambda x: x):
        source = _source(record, obj, path) if record else None
        expected = value(_field(obj, path)) if obj is not None else None
        if record is None or not _eligible(record, dossier.scope) or not _trusted(record, _field(obj, path)):
            return add(fid, "B", "NOT_CHECKED", "Required source/value is missing, unverified, reviewable or outside the active shipment scope.",
                       rule=rule, declared=declared, sources=[source, *extra], required=record.meta.document_id if record else None)
        left, right = normalizer(declared), normalizer(expected)
        status = "NOT_CHECKED" if left is None or right is None else "PASS" if left == right else "ERROR"
        return add(fid, "B", status, "Declaration follows the required source." if status == "PASS" else "Declaration does not establish the required value.",
                   rule=rule, declared=declared, sources=[source, *extra], required=record.meta.document_id, expected=expected)

    try:
        registry = load_rule_registry()
        add("RULE-REGISTRY", "C", "PASS", "Versioned deterministic validation registry loaded; operational AN policy remains protected.", rule="DATA-REGISTRY-01")
    except ValueError:
        registry = None
        add("RULE-REGISTRY", "C", "NOT_CHECKED", "Validation rule registry is invalid or unavailable; no success is inferred.", rule="DATA-REGISTRY-01")

    transports = [r for r in dossier.transports if _eligible(r, dossier.scope)]
    notices = [r for r in dossier.arrival_notices if _eligible(r, dossier.scope) and r.mode == dossier.mode]
    bill = transports[0] if len(transports) == 1 else None
    an = notices[0] if len(notices) == 1 else None
    invoices = [r for r in dossier.invoices if _eligible(r, dossier.scope)]
    packing = [r for r in dossier.packing_lists if _eligible(r, dossier.scope)]
    records = [*dossier.invoices, *dossier.packing_lists, *dossier.transports, *dossier.arrival_notices]
    invalid = [r for r in records if not _eligible(r, dossier.scope)]
    add("SOURCE-GATES", "C", "ERROR" if invalid else "PASS", "Every supplied source must have active revision evidence, source hash/extraction identity and exact shipment scope.", rule="OP-GATE-01")
    for correction in source_corrections:
        original = correction["original"]
        proposal = correction["proposed"]
        observed = SourceValue(
            document_id=correction["document_id"], extraction_id=correction["extraction_id"],
            field_path=correction["field_path"], raw_value=original["raw_value"],
            value=original["normalized_value"], source_hash=correction["source_hash"],
            origin=original["origin"], page=original["page"], sheet=original["sheet"], cell=original["cell"],
        ) if original else None
        add("SOURCE-CORRECTION", "C", "NOT_CHECKED",
            "Source correction is an audit proposal. Reconcile or reprocess the original before relying on changed facts.",
            rule="OP-GATE-01", sources=[observed],
            calculation={"source_document_id": correction["document_id"], "field_path": correction["field_path"],
                         "proposed_value": proposal["normalized_value"] if proposal else None})
    nonnegative = []
    integral_counts = []
    for record in dossier.arrival_notices:
        nonnegative.extend(value(getattr(record, name)) for name in ("actual_pieces", "gross_weight", "net_weight", "chargeable_weight"))
        integral_counts.append(value(record.actual_pieces))
    for record in dossier.transports:
        doc = record.transport_document
        nonnegative.extend(value(getattr(doc, name)) for name in ("package_count", "gross_weight", "volume"))
        integral_counts.append(value(doc.package_count))
    for record in dossier.packing_lists:
        doc = record.packing_list
        nonnegative.extend(value(getattr(doc, name)) for name in ("package_count", "gross_weight", "net_weight", "volume"))
        integral_counts.append(value(doc.package_count))
        for item in doc.items:
            nonnegative.extend(value(getattr(item, name)) for name in ("quantity", "gross_weight", "net_weight"))
    for record in dossier.invoices:
        for item in record.invoice.items:
            nonnegative.extend([value(item.quantity), value(item.weight)])
    if draft:
        nonnegative.extend([value(draft.actual_pieces), value(draft.gross_weight)])
        nonnegative.extend(value(item.quantity) for item in draft.canonical.items)
        integral_counts.append(value(draft.actual_pieces))
    invalid_numbers = any(number is not None and (type(number) is not Decimal or number < 0) for number in nonnegative)
    invalid_numbers = invalid_numbers or any(number is not None and (type(number) is not Decimal or number != number.to_integral_value()) for number in integral_counts)
    add("NUMERIC-GATES", "C", "ERROR" if invalid_numbers else "PASS",
        "Physical quantities and weights cannot be negative; piece/package counts must be whole numbers. Zero remains valid.", rule="DATA-NONNEGATIVE-01")
    if draft is None:
        add("DECLARATION", "C", "NOT_CHECKED", "No declaration draft was supplied.")
    identity_ok = bool(bill and an and bill.meta.hierarchy == an.meta.hierarchy == "DIRECT"
                       and _trusted(bill, bill.transport_document.document_number) and _trusted(an, an.bill_number)
                       and normalize_identifier(value(bill.transport_document.document_number)) == normalize_identifier(value(an.bill_number)))
    add("DF-01", "A", "PASS" if identity_ok else "ERROR", "AN and Bill must identify the actual same lot and hierarchy; master/house mapping is never guessed.",
        key="bill-identity", rule="OP-GATE-01", sources=[_source(bill, bill.transport_document, "document_number") if bill else None, _source(an, an, "bill_number") if an else None])
    compare("DF-01", value(draft.bill_number) if draft else None, bill, bill.transport_document if bill else None, "document_number", normalizer=normalize_identifier)
    if canonical and canonical.transport_references:
        declared_bills = [normalize_identifier(value(field)) for field in canonical.transport_references]
        expected_bill = normalize_identifier(value(bill.transport_document.document_number)) if bill and identity_ok else None
        status = "NOT_CHECKED" if expected_bill is None or None in declared_bills else "PASS" if declared_bills == [expected_bill] else "ERROR"
        add("DF-01", "B", status, "Explicit declaration transport references must agree with the verified bill for this lot.",
            key="declared-bill-references", declared=declared_bills, expected=expected_bill,
            sources=[_source(bill, bill.transport_document, "document_number") if bill else None])
    if not identity_ok:
        # Refuse source priority when mandatory AN identity is not established.
        an = None

    if dossier.mode == "SEA":
        source = _source(an, an, "loading_place") if an else None
        place = value(an.loading_place) if an else None
        catalog_ready = (_evidence(dossier.location_catalog_version)
                         and _evidence(dossier.location_catalog_evidence)
                         and _evidence(dossier.location_catalog_reviewed_by)
                         and dossier.location_field_definition == "SEA_DECLARATION_LOADING_PLACE")
        mapped = dossier.location_catalog.get(place) if place is not None and catalog_ready else None
        mapped = normalize_identifier(mapped)
        grounded = an is not None and _trusted(an, an.loading_place)
        status = "NOT_CHECKED" if not grounded or mapped is None or draft is None else "PASS" if value(draft.loading_place_code) == mapped else "ERROR"
        add("DF-02", "B", status, "SEA loading-place indicator follows AN through the supplied exact-field catalog/version; no port/storage equivalence.",
            rule="OP-SEA-01", declared=value(draft.loading_place_code) if draft else None, sources=[source], required=an.meta.document_id if an else None, expected=mapped,
            calculation={"operator": "EXACT_FIELD_CATALOG_LOOKUP", "field_definition": dossier.location_field_definition,
                         "catalog_version": dossier.location_catalog_version, "catalog_evidence": dossier.location_catalog_evidence,
                         "reviewed_by": dossier.location_catalog_reviewed_by})
        if draft and draft.loading_place_name is not None:
            declared_place = normalize_identifier(value(draft.loading_place_name))
            expected_place = normalize_identifier(place)
            status = "NOT_CHECKED" if not grounded or not declared_place or not expected_place else "PASS" if declared_place == expected_place else "ERROR"
            add("DF-02", "B", status, "If supplied, the declared loading-place name must match the required AN place.",
                key="declared-loading-place-name", declared=declared_place, expected=expected_place,
                required=an.meta.document_id if an else None, sources=[source])
        bill_place = value(bill.transport_document.port_of_loading) if bill else None
        add("DF-02", "A", "NOT_CHECKED" if place is None or bill_place is None else "PASS" if place == bill_place else "ERROR",
            "AN loading-place and B/L loading-location evidence differ or agree as recorded; a difference requires semantic reconciliation, never automatic port/storage-code equivalence.",
            key="sea-loading-place", rule="OP-SEA-01", sources=[source, _source(bill, bill.transport_document, "port_of_loading") if bill else None],
            declared=value(draft.loading_place_code) if draft else None, allow_exception=True)
    else:
        add("DF-02", "B", "NOT_APPLICABLE", "SEA loading-place policy does not apply to AIR.")

    bill_doc = bill.transport_document if bill else None
    for fid_air, fid_sea, field, bill_field in [("DF-03", "DF-05", "actual_pieces", "package_count"), ("DF-04", "DF-06", "gross_weight", "gross_weight")]:
        fid = fid_air if dossier.mode == "AIR" else fid_sea
        source_an = _source(an, an, field) if an else None
        source_bill = _source(bill, bill_doc, bill_field) if bill else None
        left = value(getattr(an, field)) if an else None
        right = value(getattr(bill_doc, bill_field)) if bill_doc else None
        declared = value(getattr(draft, field)) if draft else None
        calculation = None
        unit_sources = []
        if field == "gross_weight":
            calculation = {"operator": "WEIGHT_TO_KG", "factor_catalog": "weight-units:1", "rounding": "NONE",
                           "source_units": {"AN": value(an.weight_unit) if an else None,
                                            "Bill": value(bill.weight_unit) if bill else None,
                                            "Declaration": value(draft.weight_unit) if draft else None}}
            unit_sources = [_source(an, an, "weight_unit") if an else None, _source(bill, bill, "weight_unit") if bill else None]
            left = weight_in_kg(left, value(an.weight_unit)) if an and _trusted(an, an.weight_unit) else None
            right = weight_in_kg(right, value(bill.weight_unit)) if bill and _trusted(bill, bill.weight_unit) else None
            declared = weight_in_kg(declared, value(draft.weight_unit)) if draft else None
        else:
            # Piece counts cannot be compared across different package kinds.
            kinds = [normalize_unit(value(x.package_type)) for x in [an, bill_doc, draft] if x is not None]
            if len(kinds) != 3 or None in kinds or len(set(kinds)) != 1:
                left = right = declared = None
        safe = bool(an and bill and _trusted(an, getattr(an, field)) and _trusted(bill, getattr(bill_doc, bill_field)))
        reconciled = safe and left is not None and right is not None and left == right
        add(fid, "A", "NOT_CHECKED" if not safe or left is None or right is None else "PASS" if reconciled else "ERROR",
            "Bill and AN totals are reconciled at explicit kind/unit/scope. AIR disagreement remains OPEN; SEA conflict has no automatic winner.",
            key=f"{fid}:totals", rule="OP-AIR-01" if dossier.mode == "AIR" else "OP-SEA-02", sources=[source_an, source_bill, *unit_sources],
            allow_exception=dossier.mode == "AIR", calculation=calculation)
        eligible = safe and left is not None and (dossier.mode == "AIR" or reconciled)
        status = "NOT_CHECKED" if not eligible or declared is None else "PASS" if declared == left else "ERROR"
        add(fid, "B", status, "Required actual pieces/gross source is AN for AIR without an extra weigh-ticket prerequisite; SEA Bill totals require AN agreement.",
            rule="OP-AIR-01" if dossier.mode == "AIR" else "OP-SEA-02", declared=declared, sources=[source_an, source_bill, *unit_sources],
            required=an.meta.document_id if an and dossier.mode == "AIR" else bill.meta.document_id if eligible else None, expected=left if eligible else None, calculation=calculation)

    pack_record = packing[0] if len(packing) == 1 and packing[0].meta.hierarchy == "DIRECT" else None
    pack_doc = pack_record.packing_list if pack_record else None
    pieces_id, weight_id = ("DF-03", "DF-04") if dossier.mode == "AIR" else ("DF-05", "DF-06")
    pack_pieces = value(pack_doc.package_count) if pack_doc else None
    an_pieces = value(an.actual_pieces) if an else None
    pack_kind = normalize_unit(value(pack_doc.package_type)) if pack_doc else None
    an_kind = normalize_unit(value(an.package_type)) if an else None
    package_status = "NOT_CHECKED"
    if pack_pieces is not None and an_pieces is not None and pack_kind and an_kind:
        package_status = "PASS" if pack_pieces == an_pieces and pack_kind == an_kind else "ERROR"
    add(pieces_id, "A", package_status,
        "Packing List totals must match the Arrival Notice count and package kind at the same scope. Split lists require explicit aggregation evidence.",
        key=f"{pieces_id}:packing-totals", required=an.meta.document_id if an else None, expected=an_pieces,
        sources=[_source(pack_record, pack_doc, "package_count") if pack_record else None,
                 _source(pack_record, pack_doc, "package_type") if pack_record else None,
                 _source(an, an, "actual_pieces") if an else None,
                 _source(an, an, "package_type") if an else None])
    pack_unit = value(pack_record.weight_unit) if pack_record else None
    an_unit = value(an.weight_unit) if an else None
    pack_gross = weight_in_kg(value(pack_doc.gross_weight), pack_unit) if pack_doc else None
    an_gross = weight_in_kg(value(an.gross_weight), an_unit) if an else None
    weight_status = "NOT_CHECKED" if pack_gross is None or an_gross is None else "PASS" if pack_gross == an_gross else "ERROR"
    add(weight_id, "A", weight_status,
        "Packing List gross weight must reconcile to the Arrival Notice using explicit units and matching scope.",
        key=f"{weight_id}:packing-totals", required=an.meta.document_id if an else None, expected=an_gross,
        sources=[_source(pack_record, pack_doc, "gross_weight") if pack_record else None,
                 _source(pack_record, pack_record, "weight_unit") if pack_record else None,
                 _source(an, an, "gross_weight") if an else None, _source(an, an, "weight_unit") if an else None],
        calculation={"operator": "WEIGHT_TO_KG", "factor_catalog": "weight-units:1", "rounding": "NONE",
                     "source_units": {"Packing List": pack_unit, "AN": an_unit}})
    for record, document, unit in [(r, r, value(r.weight_unit)) for r in notices] + [
        (r, r.packing_list, value(r.weight_unit)) for r in packing
    ]:
        net = value(document.net_weight)
        if net is None:
            continue
        gross = weight_in_kg(value(document.gross_weight), unit)
        net_kg = weight_in_kg(net, unit)
        add("WEIGHT-NET-GROSS", "A", "NOT_CHECKED" if gross is None or net_kg is None else "PASS" if net_kg <= gross else "ERROR",
            "Net weight must not exceed gross weight on the same document and verified unit basis.",
            key=f"net-gross:{record.meta.document_id}", sources=[
                _source(record, document, "net_weight"), _source(record, document, "gross_weight"), _source(record, record, "weight_unit")])
    an_net = value(an.net_weight) if an else None
    packing_net = value(pack_doc.net_weight) if pack_doc else None
    any_net = any(value(r.net_weight) is not None for r in notices) or any(
        value(r.packing_list.net_weight) is not None for r in packing
    )
    if any_net:
        left, right = weight_in_kg(an_net, an_unit), weight_in_kg(packing_net, pack_unit)
        comparable = left is not None and right is not None
        add("WEIGHT-NET-RECONCILIATION", "A",
            "NOT_CHECKED" if not comparable else "PASS" if left == right else "ERROR",
            "Compare declared-scope net weights only when both AN and Packing List provide comparable net evidence.",
            critical=an_net is not None and packing_net is not None,
            sources=[_source(an, an, "net_weight") if an else None,
                     _source(an, an, "weight_unit") if an else None,
                     _source(pack_record, pack_doc, "net_weight") if pack_record else None,
                     _source(pack_record, pack_record, "weight_unit") if pack_record else None],
            calculation={"operator": "WEIGHT_TO_KG", "factor_catalog": "weight-units:1", "rounding": "NONE",
                         "arrival_notice": left, "packing_list": right})

    movement = ["vessel", "voyage"] if dossier.mode == "SEA" else ["flight"]
    for field in movement + ["eta"] + (["actual_arrival"] if dossier.require_actual_arrival else []):
        fid = "DF-09" if field in ("eta", "actual_arrival") else "DF-07" if dossier.mode == "SEA" else "DF-08"
        compare(fid, value(getattr(draft, field)) if draft else None, an, an, field)
        if field not in ("actual_arrival",) and bill_doc is not None:
            av, bv = value(getattr(an, field)) if an else None, value(getattr(bill_doc, field))
            add(fid, "A", "NOT_CHECKED" if av is None or bv is None else "PASS" if av == bv else "ERROR",
                "Movement/estimated arrival must reconcile against AN; ETA never supplies actual arrival.",
                key=f"{fid}:{field}", sources=[_source(an, an, field) if an else None, _source(bill, bill_doc, field)], allow_exception=True)
    if not dossier.require_actual_arrival:
        evidence = dossier.applicability_evidence.get("actual_arrival")
        add("DF-09-ACTUAL", "B", "NOT_APPLICABLE" if evidence and evidence.strip() else "NOT_CHECKED",
            "Estimated-arrival-only context requires explicit applicability evidence; a client flag cannot silently waive actual arrival.")

    if dossier.mode == "SEA" or (an and an.containers) or (draft and draft.containers) or (bill_doc and bill_doc.container_numbers):
        containers_an = sorted(str(value(x)) for x in an.containers) if an else []
        containers_bill = sorted(str(value(x)) for x in bill_doc.container_numbers) if bill_doc else []
        containers_draft = sorted(str(value(x)) for x in draft.containers) if draft else []
        status = "NOT_CHECKED" if not containers_an or not containers_bill else "PASS" if containers_an == containers_bill else "ERROR"
        container_sources = [*(_list_sources(an, an, "containers") if an else []), *(_list_sources(bill, bill_doc, "container_numbers") if bill else [])]
        add("DF-10", "A", status, "Container identifiers reconcile independently; no positional seal pairing.", key="containers", sources=container_sources, allow_exception=True)
        add("DF-10", "B", "NOT_CHECKED" if not containers_an or not containers_draft else "PASS" if containers_draft == containers_an else "ERROR",
            "Declared containers must follow matching AN evidence.", declared=containers_draft, required=an.meta.document_id if an else None, expected=containers_an, sources=container_sources)
    else:
        add("DF-10", "B", "NOT_APPLICABLE", "AIR context has no container identifiers; no ocean container is invented.")
    bill_seals = sorted(str(value(x)) for x in bill_doc.seal_numbers) if bill_doc else []
    an_seals = sorted(str(value(x)) for x in an.seals) if an else []
    declared_seals = [normalize_identifier(value(x)) for x in draft.seals] if draft else []
    if bill_seals or an_seals or declared_seals:
        sources = [*(_list_sources(bill, bill_doc, "seal_numbers") if bill else []),
                   *(_list_sources(an, an, "seals") if an else [])]
        status = "NOT_CHECKED" if not bill_seals or not an_seals else "PASS" if bill_seals == an_seals else "ERROR"
        add("DF-10-SEALS", "A", status,
            "Compare seal references independently at the same scope. List order establishes no container-to-seal relationship.",
            key="seal-reconciliation", sources=sources)
        status = "NOT_CHECKED" if not an_seals or not declared_seals or None in declared_seals else "PASS" if sorted(declared_seals) == an_seals else "ERROR"
        add("DF-10-SEALS", "B", status,
            "Supplied seal references require matching Arrival Notice evidence.",
            key="declared-seals", sources=sources, declared=declared_seals,
            required=an.meta.document_id if an else None, expected=an_seals)

    inv_refs = [normalize_identifier(value(r.invoice.invoice_number)) for r in invoices]
    declared_refs = [normalize_identifier(value(x)) for x in canonical.invoice_references] if canonical else []
    refs_ok = bool(invoices and len(invoices) == len(dossier.invoices) and None not in inv_refs and len(set(inv_refs)) == len(inv_refs))
    add("DF-13", "B", "NOT_CHECKED" if not refs_ok or not declared_refs or None in declared_refs else "PASS" if sorted(inv_refs) == sorted(declared_refs) else "ERROR",
        "All declaration Invoice references must match identified active commercial invoices exactly.", declared=declared_refs, expected=inv_refs,
        sources=[_source(r, r.invoice, "invoice_number") for r in invoices])
    if draft and set(draft.invoice_dates).difference(inv_refs):
        add("DF-14", "B", "ERROR", "Declared invoice dates contain references outside the eligible invoices in this dossier.",
            key="unexpected-invoice-date-reference", declared=sorted(draft.invoice_dates),
            sources=[_source(r, r.invoice, "invoice_number") for r in invoices])
    for record in invoices:
        inv = record.invoice
        ref = value(inv.invoice_number)
        date_declared = value(draft.invoice_dates.get(ref)) if draft and ref else None
        compare("DF-14", date_declared, record, inv, "invoice_date")
        compare("DF-15", value(canonical.currency) if canonical else None, record, inv, "currency", normalizer=normalize_currency)
        compare("DF-16", value(canonical.delivery_term) if canonical else None, record, inv, "incoterm", normalizer=normalize_identifier)
        if packing:
            found = any(normalize_identifier(ref) in _packing_invoice_refs(r) for r in packing)
            add("DF-13", "A", "PASS" if found else "ERROR", "Packing List must identify its commercial invoice relationship.", key=f"packing-invoice:{ref}")
    for record in packing:
        linked_invoices = _packing_invoice_refs(record)
        add("DF-13", "A", "PASS" if linked_invoices and None not in linked_invoices and linked_invoices <= set(inv_refs) else "ERROR",
            "Packing references must identify eligible invoices in this dossier.", key=f"packing-refs:{record.meta.document_id}",
            sources=_list_sources(record, record.packing_list, "invoice_references"))
    if not invoices:
        for fid in ["DF-14", "DF-15", "DF-16"]:
            add(fid, "B", "NOT_CHECKED", "No eligible Invoice evidence.")

    def reconcile_party(fid, key, declaration_role, sources):
        declared = normalize_identifier(value(_field(canonical, f"{declaration_role}.tax_id")))
        source_ids = [normalize_identifier(source.value) if source else None for source in sources]
        roles_ready = bool(declared and invoices and all(source_ids) and _evidence(dossier.relation_evidence))
        status = "NOT_CHECKED" if not roles_ready else "PASS" if all(identity == declared for identity in source_ids) else "ERROR"
        add(fid, "A", status,
            "Check each distinct role against the declared identity and documented relationships. A legitimate difference requires a named authorized exception.",
            key=key, allow_exception=True, declared=declared, sources=sources)
        add(fid, "B", "PASS" if roles_ready else "NOT_CHECKED",
            "Declaration identity requires a supplied tax ID and evidence for every applicable party relationship.", declared=declared, sources=sources)

    reconcile_party("DF-11", "party-relationships", "importer", [
        *(_source(r, r.invoice, "buyer.tax_id") for r in invoices),
        _source(bill, bill_doc, "consignee.tax_id") if bill else None,
        _source(an, an, "notify_party.tax_id") if an else None,
    ])
    reconcile_party("DF-12", "exporter-relationships", "exporter", [
        *(_source(r, r.invoice, "seller.tax_id") for r in invoices),
        _source(bill, bill_doc, "shipper.tax_id") if bill else None,
    ])

    invoice_totals = [value(r.invoice.total_amount) for r in invoices]
    included = dossier.included_costs
    basis = draft.value_basis if draft else "UNKNOWN"
    values_ok = bool(invoice_totals and all(type(x) is Decimal for x in invoice_totals)
                     and _evidence(dossier.valuation_evidence) and basis != "UNKNOWN")
    expected_total = exact_sum(invoice_totals) if values_ok else None
    adjustments_ok = values_ok
    for name, fid in [("freight", "DF-18"), ("insurance", "DF-19")]:
        flag = included.get(name)
        if flag is None or not _evidence(dossier.valuation_evidence):
            status = "NOT_CHECKED"; adjustments_ok = False
        elif flag is True:
            declared_adjustment = value(getattr(canonical, name)) if canonical else None
            status = "PASS" if declared_adjustment in (None, Decimal("0")) else "ERROR"
        elif basis != "INVOICE_PLUS_ADJUSTMENTS":
            status = "NOT_CHECKED"; adjustments_ok = False
        else:
            charges = [value(getattr(r.invoice, name)) for r in invoices]
            premium_ok = name != "insurance" or dossier.cost_kinds.get("insurance") == "PREMIUM"
            known = bool(charges and all(type(x) is Decimal for x in charges) and premium_ok)
            source_charge = exact_sum(charges) if known else None
            declared_adjustment = value(getattr(canonical, name)) if canonical else None
            status = "NOT_CHECKED" if source_charge is None or declared_adjustment is None else "PASS" if declared_adjustment == source_charge else "ERROR"
            if expected_total is not None and source_charge is not None:
                expected_total = exact_sum([expected_total, source_charge])
            adjustments_ok = adjustments_ok and known
        add(fid, "B", status, "Only independently evidenced charges not already included may be added. Insured value is never an insurance premium.",
            sources=[_source(r, r.invoice, name) for r in invoices],
            calculation={"operator": "EXCLUDE_INCLUDED_COST" if flag is True else "SUM_ELIGIBLE_CHARGES", "cost": name,
                         "included_in_price": flag, "valuation_evidence": dossier.valuation_evidence,
                         "cost_kind": dossier.cost_kinds.get(name), "rounding": "NONE", "version": "exact-decimal:1"})
        adjustments_ok = adjustments_ok and status == "PASS"
    declared_total = value(canonical.total_value) if canonical else None
    add("DF-17", "B", "NOT_CHECKED" if not adjustments_ok or declared_total is None else "PASS" if declared_total == expected_total else "ERROR",
        "Declaration value reconciles to Invoice totals plus eligible traceable adjustments; no cost is counted twice.", declared=declared_total, expected=expected_total,
        sources=[_source(r, r.invoice, name) for r in invoices for name in ("total_amount", "freight", "insurance")],
        calculation={"operator": "SUM_INVOICE_TOTALS_PLUS_NOT_INCLUDED_COSTS", "value_basis": basis,
                     "included_costs": dossier.included_costs, "rounding": "NONE", "version": "exact-decimal:1"})
    add("DF-20", "B", "NOT_CHECKED" if canonical and value(canonical.exchange_rate) is not None else "NOT_APPLICABLE",
        "An exchange rate needs a separately approved dated rate source; no unverified conversion is executed.")

    invoice_rows = [(r, item) for r in invoices for item in r.invoice.items]
    packing_rows = [(r, item) for r in packing for item in r.packing_list.items]
    invoice_items = [item for _, item in invoice_rows]
    packing_items = [item for _, item in packing_rows]
    matches = match_items(invoice_items, packing_items)
    decl_items = canonical.items if canonical else []
    item_known = bool(invoice_items and len(matches) == len(packing_items) and len(decl_items) == len(invoice_items))
    item_refs = []
    for record, item in invoice_rows:
        local_ref = normalize_identifier(value(item.item_number))
        invoice_ref = normalize_identifier(value(record.invoice.invoice_number))
        item_refs.append(f"{invoice_ref}:{local_ref}" if len(invoices) > 1 and invoice_ref and local_ref else local_ref if len(invoices) == 1 else None)
    declaration_refs = [normalize_identifier(value(item.line_reference)) for item in decl_items]
    item_known = bool(item_known and None not in item_refs and len(item_refs) == len(set(item_refs))
                      and None not in declaration_refs and len(declaration_refs) == len(set(declaration_refs))
                      and set(item_refs) == set(declaration_refs))
    # Check completeness separately from evidence on each proven pair. A missing
    # declaration row cannot erase an Invoice/PL discrepancy on another line.
    pairs = {}
    for index, match in enumerate(matches):
        if match.packing_index is None:
            continue
        packing_record, packing_item = packing_rows[match.packing_index]
        invoice_id = normalize_identifier(value(invoice_rows[index][0].invoice.invoice_number))
        if invoice_id and invoice_id in _packing_invoice_refs(packing_record):
            pairs[index] = packing_record, packing_item
    row_numbers = {id(item): index for records, name in ((invoices, "invoice"), (packing, "packing_list"))
                   for record in records for index, item in enumerate(getattr(record, name).items)}

    def row_sources(record, item, names):
        result = []
        for name in names:
            source = _source(record, item, name)
            if source:
                source.field_path = f"items[{row_numbers[id(item)]}].{name}"
                result.append(source)
        return result

    def facts(row, names):
        return {key: normalize_unit(value(row.unit)) if key == "unit" else value(getattr(row, key))
                for key in names}

    if not item_known or len(pairs) != len(invoice_rows):
        references = [source for record, item in invoice_rows
                      for source in row_sources(record, item, ("item_number", "item_code"))]
        references.extend(source for record, item in packing_rows
                          for source in row_sources(record, item, ("item_code",)))
        incomplete = [("DF-21", "A"), ("DF-22", "A")]
        if not item_known:
            incomplete.extend([("DF-21", "B"), ("DF-22", "B"), ("DF-26", "B")])
        for fid, lane in incomplete:
            add(fid, lane, "NOT_CHECKED", "Chưa đủ căn cứ ghép toàn bộ dòng hàng. Kiểm tra số dòng gốc, dòng trùng hoặc thiếu.",
                sources=references, calculation={"invoice_lines": item_refs, "declaration_lines": declaration_refs,
                                                 "packing_count": len(packing_rows), "linked_pairs": len(pairs)})
    hs_ok = bool(decl_items)
    declarations_by_ref = dict(zip(declaration_refs, decl_items)) if item_known else {}
    for i, (record, item) in enumerate(invoice_rows):
        declaration = declarations_by_ref.get(item_refs[i])
        match = matches[i]
        packing_record, packed = pairs.get(i, (None, None))
        if declaration and draft and (identifiers := draft.item_identifiers.get(item_refs[i])):
            invoice_index = row_numbers[id(item)]
            for name, field in identifiers:
                if field is None:
                    continue
                expected = normalize_identifier(value(getattr(item, name)))
                declared = normalize_identifier(value(field))
                evidence = _source(record, item, name)
                if evidence:
                    evidence.field_path = f"items[{invoice_index}].{name}"
                status = "NOT_CHECKED" if declared is None or expected is None else "PASS" if declared == expected else "ERROR"
                add("DF-22-IDENTIFIER", "B", status,
                    "Supplied item code and model are compared exactly with the matched Invoice line.",
                    key=f"declared-item:{i}:{name}", declared=declared, expected=expected,
                    required=record.meta.document_id, sources=[evidence],
                    calculation={"line_reference": item_refs[i], "identifier": name})
        line = {"line_reference": item_refs[i], "match_method": match.method}
        # A compares only the two sources. B uses an agreed value on a proven link.
        for fid, names in (("DF-21", ("quantity", "unit")), ("DF-22", ("description",))):
            left = facts(item, names)
            right = facts(packed, names) if packed else {}
            observed = row_sources(record, item, ("item_number", "item_code", *names))
            if packed:
                observed.extend(row_sources(packing_record, packed, ("item_code", *names)))
            known = packed is not None and all(v not in (None, "") for v in (*left.values(), *right.values()))
            status = "NOT_CHECKED" if not known else "PASS" if left == right else "ERROR"
            add(fid, "A", status, "Đối chiếu dòng hóa đơn với dòng phiếu đóng gói đã ghép.",
                sources=observed, calculation=line)
            if declaration is None:
                continue
            declared = facts(declaration, names)
            if fid == "DF-22":
                left["origin"] = value(item.origin)
                declared["origin"] = value(declaration.origin)
                observed.extend(row_sources(record, item, ("origin",)))
            comparable = status == "PASS" and all(v not in (None, "") for v in (*left.values(), *declared.values()))
            add(fid, "B", "NOT_CHECKED" if not comparable else "PASS" if declared == left else "ERROR",
                "Đối chiếu dòng khai với chứng từ. Thiếu liên kết hoặc nguồn chưa thống nhất thì chưa thể kết luận.",
                declared=declared, expected=left if status == "PASS" else None, sources=observed, calculation=line)

        if declaration is None:
            continue
        amount, price, qty = value(item.amount), value(item.unit_price), value(item.quantity)
        declared_amount = value(declaration.item_value)
        known = registry and all(type(x) is Decimal for x in (amount, price, qty, declared_amount))
        correct = (known and evaluate_rule(registry.rule("DV-ITEM-AMOUNT"), exact_product(qty, price), amount) == "PASS"
                   and amount == declared_amount)
        add("DF-26", "B", "NOT_CHECKED" if not known else "PASS" if correct else "ERROR",
            "Kiểm tra số lượng nhân đơn giá và trị giá khai của dòng hóa đơn.", declared=declared_amount,
            expected=amount, required=record.meta.document_id, calculation=line,
            sources=row_sources(record, item, ("item_number", "quantity", "unit_price", "amount")))
    for item in decl_items:
        hs = value(item.hs_code)
        hs_ok = bool(hs_ok and type(hs) is str and re.fullmatch(r"[0-9]{6,10}", hs))
    add("DF-23", "B", "PASS" if hs_ok else "NOT_CHECKED", "HS presence/identifier shape only. The declarant decides classification; legal HS correctness is not certified.")
    if any(item.tax_fields for item in decl_items):
        add("DF-26-TAX", "C", "NOT_CHECKED", "Supplied tax fields require an applicable verified legal/rate rule; arithmetic/HS shape checks cannot certify them.")
    for record in invoices:
        amounts = [value(item.amount) for item in record.invoice.items]
        total = value(record.invoice.total_amount)
        valid = bool(amounts and all(type(x) is Decimal for x in [*amounts, total]))
        add("DF-17", "A", evaluate_rule(registry.rule("DV-INVOICE-TOTAL"), amounts, total) if valid and registry else "NOT_CHECKED",
            "Each Invoice's own line totals must reconcile to its document total; offsetting errors in other invoices cannot cancel it.",
            key="invoice-arithmetic:" + record.meta.document_id, rule="DV-INVOICE-TOTAL",
            sources=[_source(record, record.invoice, "total_amount"), *(s for item in record.invoice.items for s in row_sources(record, item, ("amount",)))],
            expected=exact_sum(amounts) if valid else None, required=record.meta.document_id,
            calculation={"operator": "SUM", "input_field_paths": [f"items[{i}].amount" for i in range(len(amounts))], "version": "exact-decimal:1", "rounding": "NONE"})

    for name, kind in [("certificate_of_origin", "CERTIFICATE_OF_ORIGIN"), ("permits", "PERMIT"), ("specialized_inspection", "SPECIALIZED_INSPECTION")]:
        applicable = dossier.conditional_requirements.get(name)
        evidence = dossier.applicability_evidence.get(name)
        supporting = [r for r in dossier.supporting_documents if r.kind == kind and _eligible(r, dossier.scope)]
        source_references = {normalize_identifier(value(item)) for r in supporting for item in r.references}
        if kind == "CERTIFICATE_OF_ORIGIN":
            declared_references = {normalize_identifier(value(item)) for item in draft.origin_certificate_references} if draft else set()
            matches = source_references == declared_references
        else:
            declared_references = {normalize_identifier(value(item)) for line in decl_items for item in line.permit_references}
            matches = source_references <= declared_references
        references_known = bool(supporting and source_references and declared_references
                                and None not in source_references and None not in declared_references)
        if applicable is None or not _evidence(evidence):
            status = "NOT_CHECKED"
        elif applicable is False:
            status = "ERROR" if kind == "CERTIFICATE_OF_ORIGIN" and declared_references else "NOT_APPLICABLE"
        else:
            status = "NOT_CHECKED" if not references_known else "PASS" if matches else "ERROR"
        sources = [field for record in supporting for field in _list_sources(record, record, "references")]
        add("DF-24", "C", status,
            "Confirm applicability and bind the declared reference to the actual document. This check covers presence and identity.",
            key=f"conditional:{name}", sources=sources, declared=sorted(str(ref) for ref in declared_references))
    all_declared_permits = {normalize_identifier(value(item)) for line in decl_items for item in line.permit_references}
    if all_declared_permits:
        bound_refs = {normalize_identifier(value(item)) for r in dossier.supporting_documents
                      if r.kind in ("PERMIT", "SPECIALIZED_INSPECTION") and _eligible(r, dossier.scope) for item in r.references}
        add("DF-24", "B", "NOT_CHECKED" if None in all_declared_permits or not bound_refs else "PASS" if all_declared_permits <= bound_refs else "ERROR",
            "Every declared permit/specialized reference must bind to eligible actual supporting evidence.", key="declared-supporting-references", declared=sorted(str(x) for x in all_declared_permits))
    procedure = normalize_identifier(value(canonical.declaration_type)) if canonical else None
    office = normalize_identifier(value(canonical.customs_office)) if canonical else None
    context_catalog_ready = (_evidence(dossier.context_catalog_version) and _evidence(dossier.context_catalog_evidence)
                             and _evidence(dossier.context_catalog_reviewed_by))
    context_ok = bool(context_catalog_ready and procedure in dossier.declaration_type_catalog and office in dossier.customs_office_catalog
                      and _evidence(dossier.declaration_type_catalog.get(procedure)) and _evidence(dossier.customs_office_catalog.get(office)))
    add("DF-25", "B", "PASS" if context_ok else "NOT_CHECKED",
        "Declaration procedure/office require membership in explicitly evidenced, reviewed versioned catalogs; arbitrary nonblank codes are insufficient.",
        calculation={"operator": "CATALOG_MEMBERSHIP", "catalog_version": dossier.context_catalog_version,
                     "catalog_evidence": dossier.context_catalog_evidence, "reviewed_by": dossier.context_catalog_reviewed_by})

    inapplicable = {"DF-05", "DF-06", "DF-07"} if dossier.mode == "AIR" else {"DF-03", "DF-04", "DF-08"}
    for fid in sorted(inapplicable):
        add(fid, "C", "NOT_APPLICABLE", "This source rule belongs to the other transport mode.")

    blockers = [f for f in findings if f.critical and f.status in ("ERROR", "NOT_CHECKED") and f.accepted_exception_id is None]
    open_findings = [f for f in findings if f.lane == "A" and f.status == "ERROR"]
    coverage = {}
    for finding in findings:
        previous = coverage.get(finding.field_id)
        priority = {"NOT_CHECKED": 4, "ERROR": 3, "PASS": 2, "NOT_APPLICABLE": 1}
        if previous is None or priority[finding.status] > priority[previous]:
            coverage[finding.field_id] = finding.status
    return CheckReport(
        check_id=str(uuid4()), input_hash=dossier_fingerprint(dossier), source_input_hash=source_snapshot_hash(dossier),
        created_at=datetime.now(timezone.utc), registry_version=registry.registry_version if registry else None, checks=findings, coverage=coverage,
        declaration_compliance="BLOCK" if any(f.lane == "B" for f in blockers) else "PASS",
        document_reconciliation="OPEN" if any(f.accepted_exception_id is None for f in open_findings) else "OPEN_ACCEPTED" if open_findings else "NOT_CHECKED" if any(f.critical and f.lane == "A" and f.status == "NOT_CHECKED" for f in findings) else "RECONCILED",
        readiness="BLOCK" if blockers else "READY",
        limitations=["Owner operational policy, not universal law.", "HS checks cover supplied identifier shape, not legal classification.",
                     "Exact local catalogs, applicability and revision evidence remain operator responsibilities.",
                     "No declaration is automatically edited or transmitted."],
    )
