"""Local shipment workspace; immutable drafts and stale-check detection."""

from hashlib import sha256
import json
import os
from pathlib import Path

from customs_ai.application.composition import build_classification_service, build_invoice_extraction_service, build_packing_extraction_service
from customs_ai.application.parsing import DocumentParsingService
from customs_ai.application.declaration_preview import declaration_layout
from customs_ai.application.paths import resolve_source_path
from customs_ai.domain.dossier import DossierInput, DocumentMeta, InvoiceEvidence, PackingEvidence, SupportingEvidence, TransportEvidence, canonical_fields
from customs_ai.domain.enums import ValueOrigin
from customs_ai.domain.schema import CanonicalField
from customs_ai.extraction.arrival import extract_arrival_notice
from customs_ai.extraction.enums import ExtractionStatus
from customs_ai.extraction.supporting import read_supporting_evidence
from customs_ai.extraction.workflow_evidence import explicit_bill_hierarchy, read_transport_context, read_weight_unit
from customs_ai.normalization.core import normalize_unit
from customs_ai.parsers.errors import ParserError
from customs_ai.parsers.models import ParsedWorkbook
from customs_ai.repositories.document_extractions import DocumentExtractionRepository
from customs_ai.repositories.source_documents import SourceDocumentRepository
from customs_ai.repositories.workflow import WorkflowConflict, WorkflowRepository


def _file_hash(source):
    path = resolve_source_path(source.stored_path)
    digest = sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    if path.stat().st_size != source.file_size or digest.hexdigest() != source.file_hash:
        raise WorkflowConflict("Source bytes changed; upload a revision and reprocess.")
    return digest.hexdigest()


def current_co_scan(repo, source, *, fingerprint=None):
    scan = repo.get_co_scan(source.document_id)
    if scan is None or source.detected_document_type not in {None, "UNKNOWN", "OTHER", "CERTIFICATE_OF_ORIGIN"}:
        return None
    if scan.shipment_id != source.shipment_id or scan.source_hash != (fingerprint or _file_hash(source)):
        raise WorkflowConflict("C/O scan differs from the current uploaded source.")
    return scan


def source_fingerprint(shipment_id):
    repo = WorkflowRepository()
    sources = SourceDocumentRepository()
    extractions = DocumentExtractionRepository()
    snapshot = []
    for row in repo.documents(shipment_id):
        source = sources.get_by_document_id(row["document_id"])
        active = extractions.get_active(source.document_id)
        arrival = repo.get_evidence_result(source.document_id)
        fingerprint = _file_hash(source)
        scan = current_co_scan(repo, source, fingerprint=fingerprint)
        snapshot.append((source.model_dump(mode="json"), fingerprint,
                         active.model_dump(mode="json") if active else None,
                         arrival.model_dump(mode="json") if arrival else None,
                         scan.model_dump(mode="json") if scan else None))
    # A policy/configuration change invalidates old readiness just like source edits.
    from customs_ai.rules.engine import POLICY_VERSION
    from customs_ai.rules import engine as current_rules
    from customs_ai.checks import engine as current_checker
    package = Path(__file__).resolve().parents[1]
    policy_modules = (
        "api/routes/workspace.py", "application/workspace.py", "extraction/transport_safety.py",
        "classification/document_purpose.py", "parsers/workbook_safety.py",
        "checks/engine.py", "rules/engine.py", "normalization/core.py", "matching/core.py", "domain/dossier.py",
        "extraction/workflow_evidence.py", "extraction/arrival.py", "extraction/supporting.py",
        "application/co_scan.py", "extraction/co_scan.py", "repositories/workflow.py",
        "application/transport_extraction.py", "parsers/excel.py", "application/declaration_preview.py",
    )
    policy_code = [(name, sha256((package / name).read_bytes()).hexdigest()) for name in policy_modules]
    policy = {"version": POLICY_VERSION, "checker_version": current_checker.POLICY_VERSION, "code": policy_code,
              "acceptors": sorted(set(filter(None, (value.strip() for value in os.environ.get("CHECKER_AUTHORIZED_ACCEPTORS", "").split(","))))),
              "reviewer_configuration_hash": sha256(os.environ.get("CHECKER_REVIEWER_TOKENS", "").encode()).hexdigest()}
    try:
        registry_hash = sha256(Path(current_rules.DEFAULT_RULE_REGISTRY_PATH).read_bytes()).hexdigest()
    except OSError:
        registry_hash = "UNAVAILABLE"
    policy["registry"] = {"path": str(Path(current_rules.DEFAULT_RULE_REGISTRY_PATH).resolve()), "hash": registry_hash}
    return sha256(json.dumps({"sources": snapshot, "policy": policy, "authorizations": repo.authorizations(shipment_id)}, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _field_map(value, prefix=""):
    from pydantic import BaseModel
    if isinstance(value, CanonicalField):
        return {prefix: value.model_dump(mode="json")}
    result = {}
    children = value if isinstance(value, list) else list(value) if isinstance(value, BaseModel) else []
    if isinstance(value, list):
        for index, child in enumerate(children):
            result.update(_field_map(child, f"{prefix}[{index}]"))
    else:
        for name, child in children:
            result.update(_field_map(child, f"{prefix}.{name}"))
    return result


def _requires_review(result):
    return result.status != ExtractionStatus.EXTRACTED or any(issue.is_review_required for issue in result.issues)


def _uses_xls_formula(document, observed):
    if not isinstance(document, ParsedWorkbook) or document.file_type != "xls":
        return False
    formula_cells = {(sheet.name, cell.coordinate) for sheet in document.sheets for cell in sheet.cells if cell.is_formula}
    return bool(formula_cells) and any(field.origin == ValueOrigin.EXTRACTED and
                                      (field.sheet, field.cell) in formula_cells for field in canonical_fields(observed))


def verify_dossier_sources(shipment_id, dossier, *, project_originals=False):
    """Compare a draft against stored evidence. Check execution sees original facts only."""
    if dossier.scope != shipment_id:
        raise WorkflowConflict("Dossier checking scope differs from the current shipment.")
    source_repo = SourceDocumentRepository()
    parser = DocumentParsingService(source_repo)
    extraction_repo = DocumentExtractionRepository()
    workflow = WorkflowRepository()
    if dossier.mode != workflow.get(shipment_id)["mode"]:
        raise WorkflowConflict("Dossier transport mode differs from the current shipment.")
    records = [*dossier.invoices, *dossier.packing_lists, *dossier.transports, *dossier.arrival_notices, *dossier.supporting_documents]
    uploaded = {row["document_id"] for row in workflow.documents(shipment_id)}
    supplied = {record.meta.document_id for record in records}
    excluded = set(dossier.excluded_documents)
    if (supplied | excluded) - uploaded:
        raise ValueError("Dossier evidence or exclusions contain a foreign or unknown document.")
    if supplied | excluded != uploaded or supplied & excluded:
        raise WorkflowConflict("Every uploaded document must be reviewed in the dossier or explicitly excluded with a recorded reason.")
    corrections = []
    for item in records:
        source = source_repo.get_by_document_id(item.meta.document_id)
        if source is None or source.shipment_id != shipment_id:
            raise ValueError("Dossier evidence must belong to an uploaded document in this shipment.")
        fingerprint = _file_hash(source)
        if item.meta.source_hash != fingerprint:
            raise WorkflowConflict("Evidence fingerprint differs from uploaded source.")
        if isinstance(item, SupportingEvidence):
            scan = current_co_scan(workflow, source, fingerprint=fingerprint)
            if scan is not None and scan.evidence is not None:
                if extraction_repo.get_active(source.document_id) or workflow.get_evidence_result(source.document_id):
                    raise WorkflowConflict("C/O scan conflicts with another current evidence role.")
                grounded = scan.evidence
            elif source.detected_document_type in {"CERTIFICATE_OF_ORIGIN", "OTHER", "UNKNOWN"}:
                parsed = _read_current_source(parser, source.document_id)
                grounded = read_supporting_evidence(parsed, source_hash=fingerprint, shipment_id=shipment_id)
            else:
                raise ValueError("Conditional evidence cannot override the current source role.")
            if (grounded is None or item.kind != grounded.kind or item.meta.extraction_id != grounded.meta.extraction_id
                    or item.references != grounded.references):
                raise ValueError("Conditional document kind and reference must match physical source evidence.")
            item.meta.requires_review = item.meta.requires_review or grounded.meta.requires_review
            continue
        active = extraction_repo.get_active(source.document_id)
        attribute = next((key for key in ("invoice", "packing_list", "transport_document") if hasattr(item, key)), None)
        if attribute:
            expected_kind = {"invoice": "COMMERCIAL_INVOICE", "packing_list": "PACKING_LIST",
                             "transport_document": "BILL_OF_LADING" if dossier.mode == "SEA" else "AIR_WAYBILL"}[attribute]
            if source.detected_document_type != expected_kind:
                raise WorkflowConflict("Current source classification is incompatible with this dossier role or mode.")
            if active is None or item.meta.extraction_id != active.extraction_id or not hasattr(active.result, attribute):
                raise WorkflowConflict("Extraction changed; reload current evidence.")
            if active.source_file_hash != fingerprint:
                raise WorkflowConflict("Extraction source changed; reprocess the current document.")
            item.meta.requires_review = item.meta.requires_review or _requires_review(active.result)
            supplied = getattr(item, attribute)
            original = getattr(active.result, attribute)
            parsed = None
            if source.file_type == "xls" or attribute in {"transport_document", "packing_list"}:
                parsed = _read_current_source(parser, source.document_id)
                item.meta.requires_review = item.meta.requires_review or _uses_xls_formula(parsed, original)
            if attribute == "transport_document":
                # The v3 discriminator covers both kinds. A later metadata change
                # must not relabel a historical B/L extraction as AWB or vice versa.
                kind, hierarchy, observed_unit = read_transport_context(parsed, active.result, expected_kind)
                if kind != expected_kind:
                    raise WorkflowConflict("Original transport content does not establish the required document kind.")
                if hierarchy:
                    raise WorkflowConflict("Explicit master or house transport scope requires a supported lot mapping.")
            if isinstance(item, (PackingEvidence, TransportEvidence)):
                if attribute == "packing_list":
                    observed_unit = read_weight_unit(parsed, original.gross_weight)
                if item.weight_unit is not None:
                    unit = item.weight_unit
                    if unit != observed_unit and not (
                        observed_unit and unit.origin == ValueOrigin.MANUAL
                        and unit.source_document_id == source.document_id
                        and not _has_physical_claim(unit.model_dump())
                        and normalize_unit(unit.normalized_value) == observed_unit.normalized_value
                        and (unit.raw_value is None or normalize_unit(unit.raw_value) == observed_unit.normalized_value)
                    ):
                        raise ValueError("Weight unit must match an unambiguous label on the original source.")
                item.weight_unit = observed_unit
        else:
            arrival = workflow.get_evidence_result(source.document_id)
            if arrival is None or item.mode != dossier.mode:
                raise ValueError("Arrival Notice kind must be established from the uploaded source before manual review.")
            original = arrival.arrival_notice
            if (item.mode != original.mode or item.meta.extraction_id != original.meta.extraction_id
                    or original.meta.source_hash != fingerprint):
                raise WorkflowConflict("Arrival extraction changed; reload current evidence.")
            item.meta.requires_review = item.meta.requires_review or original.meta.requires_review or _requires_review(arrival)
            if explicit_bill_hierarchy(_read_current_source(parser, source.document_id)):
                raise WorkflowConflict("Explicit master or house Arrival Notice scope requires a supported lot mapping.")
            supplied = item
        actual = _field_map(original)
        proposed = _field_map(supplied)
        for path in sorted(actual.keys() | proposed.keys()):
            before, after = actual.get(path), proposed.get(path)
            if before == after:
                continue
            if after is not None and (after["origin"] != ValueOrigin.MANUAL.value or _has_physical_claim(after)):
                raise ValueError("A source correction must use MANUAL origin without claimed extraction coordinates or confidence.")
            corrections.append({"document_id": item.meta.document_id, "extraction_id": item.meta.extraction_id,
                                "source_hash": item.meta.source_hash, "field_path": path.lstrip("."),
                                "original": before, "proposed": after})
        if project_originals:
            if attribute:
                setattr(item, attribute, original)
            else:
                for name, value in original:
                    if name not in {"meta", "mode"}:
                        setattr(item, name, value)
    return corrections


def _has_physical_claim(field):
    return any(field[name] is not None for name in (
        "page", "sheet", "cell", "bounding_box", "extraction_method", "confidence",
    ))


def _read_current_source(parser, document_id):
    try:
        return parser.parse_document_readonly(document_id)
    except ParserError:
        raise WorkflowConflict("Original source could not be verified; review and reprocess it.") from None


def draft_candidate(shipment_id):
    repo = WorkflowRepository()
    shipment = repo.get(shipment_id)
    result = DossierInput(mode=shipment["mode"], scope=shipment_id)
    extractions = DocumentExtractionRepository()
    sources = SourceDocumentRepository()
    parser = DocumentParsingService(sources)
    for row in repo.documents(shipment_id):
        active = extractions.get_active(row["document_id"])
        meta = DocumentMeta(document_id=row["document_id"], source_hash=row["file_hash"],
                            extraction_id=active.extraction_id if active else None,
                            shipment_scope=shipment_id, requires_review=bool(active and _requires_review(active.result)))
        if active:
            payload = active.result
            if hasattr(payload, "invoice"):
                if row["file_type"] == "xls":
                    try:
                        parsed = parser.parse_document_readonly(row["document_id"])
                        meta.requires_review = meta.requires_review or _uses_xls_formula(parsed, payload.invoice)
                    except (ParserError, ValueError):
                        meta.requires_review = True
                result.invoices.append(InvoiceEvidence(meta=meta, invoice=payload.invoice))
            elif hasattr(payload, "packing_list") or hasattr(payload, "transport_document"):
                is_packing = hasattr(payload, "packing_list")
                document = payload.packing_list if is_packing else payload.transport_document
                unit = None
                try:
                    parsed = parser.parse_document_readonly(row["document_id"])
                    meta.requires_review = meta.requires_review or _uses_xls_formula(parsed, document)
                    if is_packing:
                        unit = read_weight_unit(parsed, document.gross_weight)
                    else:
                        expected = "BILL_OF_LADING" if shipment["mode"] == "SEA" else "AIR_WAYBILL"
                        kind, hierarchy, unit = read_transport_context(parsed, payload, expected)
                        if kind != expected or row["detected_document_type"] != expected:
                            meta.requires_review = True
                        if hierarchy:
                            meta.hierarchy, meta.requires_review = hierarchy, True
                except (ParserError, ValueError):
                    meta.requires_review = True
                if is_packing:
                    result.packing_lists.append(PackingEvidence(meta=meta, packing_list=payload.packing_list, weight_unit=unit))
                else:
                    result.transports.append(TransportEvidence(meta=meta, transport_document=payload.transport_document, weight_unit=unit))
        arrival = repo.get_evidence_result(row["document_id"])
        if arrival:
            notice = arrival.arrival_notice
            notice.meta.requires_review = notice.meta.requires_review or _requires_review(arrival)
            result.arrival_notices.append(notice)
        elif not active:
            try:
                source = sources.get_by_document_id(row["document_id"])
                scan = current_co_scan(repo, source)
                if scan is not None and scan.evidence is not None:
                    supporting = scan.evidence
                elif row["detected_document_type"] in {"CERTIFICATE_OF_ORIGIN", "OTHER", "UNKNOWN"}:
                    parsed = parser.parse_document_readonly(row["document_id"])
                    supporting = read_supporting_evidence(parsed, source_hash=row["file_hash"], shipment_id=shipment_id)
                else:
                    supporting = None
                if supporting:
                    result.supporting_documents.append(supporting)
            except (ParserError, ValueError):
                continue
    return DossierInput.model_validate(result)


def process_documents(shipment_id):
    repo = WorkflowRepository()
    shipment = repo.get(shipment_id)
    sources = SourceDocumentRepository()
    parser = DocumentParsingService(sources)
    outcomes = []
    for row in repo.documents(shipment_id):
        doc_id = row["document_id"]
        try:
            source = sources.get_by_document_id(doc_id)
            fingerprint = _file_hash(source)
            scan = current_co_scan(repo, source, fingerprint=fingerprint)
            if scan is not None and scan.evidence is not None:
                outcomes.append({"document_id": doc_id, "kind": "CERTIFICATE_OF_ORIGIN", "status": scan.status.value,
                                 "issues": [{"code": code} for code in scan.issues]})
                continue
            parsed = parser.parse_document_readonly(doc_id)
            if layout := declaration_layout(parsed):
                outcomes.append({"document_id": doc_id, "kind": layout, "status": "NEEDS_REVIEW",
                                 "code": "CONFIRM_DECLARATION_PREVIEW"})
                continue
            arrival = extract_arrival_notice(parsed, mode=shipment["mode"],
                meta=DocumentMeta(document_id=doc_id, source_hash=fingerprint, shipment_scope=shipment_id))
            codes = {issue.code for issue in arrival.issues}
            # Wrong-kind AN abstention does not authorize transport; its own gate decides.
            if not codes.intersection({"ARRIVAL_KIND_NOT_ESTABLISHED", "INVALID_ARRIVAL_SOURCE"}):
                _file_hash(source)
                repo.save_evidence(doc_id, fingerprint, arrival)
                outcomes.append({"document_id": doc_id, "kind": "ARRIVAL_NOTICE", "status": arrival.status.value,
                                 "issues": [issue.model_dump() for issue in arrival.issues]})
                continue
            classification = build_classification_service(sources).classify_document(doc_id)
            kind = classification.document_type.value
            if kind in {"CERTIFICATE_OF_ORIGIN", "OTHER", "UNKNOWN"}:
                supporting = read_supporting_evidence(parsed, source_hash=fingerprint, shipment_id=shipment_id)
                if supporting:
                    _file_hash(source)
                    outcomes.append({"document_id": doc_id, "kind": supporting.kind,
                                     "status": "NEEDS_REVIEW" if supporting.meta.requires_review else "EXTRACTED"})
                    continue
            existing = DocumentExtractionRepository().get_active(doc_id)
            expected = {"expected_active_extraction_id": existing.extraction_id} if existing else {}
            if kind == "COMMERCIAL_INVOICE":
                outcome = build_invoice_extraction_service(sources).extract_document(doc_id, **expected)
            elif kind == "PACKING_LIST":
                outcome = build_packing_extraction_service(sources).extract_document(doc_id, **expected)
            elif kind in {"BILL_OF_LADING", "AIR_WAYBILL"}:
                from customs_ai.application.transport_extraction import build_transport_extraction_service
                outcome = build_transport_extraction_service(sources).extract_transport_document(doc_id, **expected)
            else:
                outcomes.append({"document_id": doc_id, "kind": kind, "status": "NEEDS_REVIEW", "code": "UNSUPPORTED_OR_UNCERTAIN_DOCUMENT_KIND"})
                continue
            outcomes.append({"document_id": doc_id, "kind": kind, "status": outcome.result.status.value,
                             "persisted": outcome.persisted, "issues": [issue.model_dump() for issue in outcome.result.issues]})
        except Exception:
            # This boundary returns no raw customer text, path or provider exception.
            outcomes.append({"document_id": doc_id, "status": "NEEDS_REVIEW", "code": "PROCESSING_FAILED_OR_SOURCE_CHANGED"})
    return {"outcomes": outcomes, "candidate": draft_candidate(shipment_id).model_dump(mode="json")}
