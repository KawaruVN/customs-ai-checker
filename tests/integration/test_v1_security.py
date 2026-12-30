"""Independent adversarial HTTP checks; only synthetic evidence is used."""

from datetime import datetime, timezone
from hashlib import sha256
import importlib.util
from io import BytesIO
import json
from pathlib import Path

from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook
import pytest

from customs_ai.checks.engine import source_snapshot_hash
from customs_ai.config import settings
from customs_ai.domain.dossier import AcceptedException, DossierInput
from customs_ai.domain.enums import ValueOrigin
from customs_ai.extraction.enums import ExtractionStatus
from customs_ai.extraction.models import InvoiceHeaderExtractionResult
from customs_ai.extraction.packing_models import PackingListHeaderExtractionResult
from customs_ai.extraction.transport_models import TransportExtractionResult
from customs_ai.ingestion.enums import ProcessingStatus
from customs_ai.ingestion.models import SourceDocument
from customs_ai.main import app
from customs_ai.repositories.document_extractions import DocumentExtractionRepository
from customs_ai.repositories.extraction_models import ExtractionAttempt
from customs_ai.repositories.source_documents import SourceDocumentRepository
from customs_ai.repositories.workflow import WorkflowRepository


def _helpers(relative):
    path = Path(__file__).parents[1] / relative
    spec = importlib.util.spec_from_file_location("_security_" + path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


checking = _helpers("unit/test_v1_checking.py")
workspace = _helpers("integration/test_v1_workspace.py")


@pytest.fixture
def client():
    with TestClient(app) as value:
        yield value


def seed(client, mode="AIR", *, transport_title=None, buyer_id=None, exporter_disagrees=False, reference_field=None):
    """Persist trusted synthetic extraction fixtures, then test the HTTP boundary.

    This deliberately isolates draft/check security from extraction algorithms;
    those have separate native-file production-path integration tests.
    """
    shipment = workspace.create(client, mode)
    dossier = checking.case(mode)
    dossier.scope = shipment
    if buyer_id:
        dossier.invoices[0].invoice.buyer.tax_id = checking.source(buyer_id, "INV")
    if exporter_disagrees:
        dossier.invoices[0].invoice.seller.tax_id = checking.source("ACTUAL-SELLER-OTHER-ROLE", "INV")
        dossier.transports[0].transport_document.shipper.tax_id = checking.source("ACTUAL-SHIPPER-OTHER-ROLE", "BILL")
    if reference_field:
        setattr(dossier.transports[0].transport_document, reference_field, [checking.source("EXPLICIT-REF-0001", "BILL")])
    records = [*dossier.invoices, *dossier.packing_lists, *dossier.transports, *dossier.arrival_notices]
    sources = SourceDocumentRepository()
    storage = DocumentExtractionRepository()
    for record in records:
        meta = record.meta
        meta.shipment_scope = shipment
        meta.reviewed_by = "local-reviewer"
        meta.active_confirmed = True
        attribute = next((name for name in ("invoice", "packing_list", "transport_document") if hasattr(record, name)), None)
        kind = {"invoice": "COMMERCIAL_INVOICE", "packing_list": "PACKING_LIST", "transport_document": "AIR_WAYBILL" if mode == "AIR" else "BILL_OF_LADING"}.get(attribute, "OTHER")
        path = settings.upload_root / shipment / meta.document_id / "original.pdf"
        path.parent.mkdir(parents=True, exist_ok=True)
        title = transport_title if attribute == "transport_document" and transport_title else kind.replace("_", " ")
        raw = workspace.native_pdf([title, "Synthetic recorded evidence", "WEIGHT UNIT: KG"])
        path.write_bytes(raw)
        source = SourceDocument(document_id=meta.document_id, shipment_id=shipment, original_filename="synthetic.pdf",
            file_type="pdf", mime_type="application/pdf", file_hash=sha256(raw).hexdigest(), file_size=len(raw), stored_path=str(path.resolve()),
            upload_time=datetime.now(timezone.utc), processing_status=ProcessingStatus.CLASSIFIED,
            detected_document_type=kind, classification_confidence=0.9)
        sources.create(source)
        meta.source_hash = source.file_hash
        if attribute:
            model = {"invoice": InvoiceHeaderExtractionResult, "packing_list": PackingListHeaderExtractionResult,
                     "transport_document": TransportExtractionResult}[attribute]
            result = model(**{attribute: getattr(record, attribute), "status": ExtractionStatus.EXTRACTED})
            saved = storage.save_attempt(ExtractionAttempt(document_id=meta.document_id, source_file_hash=source.file_hash,
                expected_processing_status=source.processing_status, result=result))
            meta.extraction_id = saved.extraction_id
        else:
            WorkflowRepository().save_evidence(meta.document_id, source.file_hash, record)
            stored = WorkflowRepository().get_evidence(meta.document_id)
            meta.extraction_id = stored["meta"]["extraction_id"]
    # Existing TransportDocument has no source unit field. The local operator's
    # explicit reviewed observation is MANUAL, never a forged EXTRACTED fact.
    for record in [*dossier.transports, *dossier.packing_lists]:
        record.weight_unit = checking.manual("KG")
        record.weight_unit.source_document_id = record.meta.document_id
    return shipment, dossier


def saved_checked(client, mode="AIR"):
    shipment, dossier = seed(client, mode)
    saved = workspace.save(client, shipment, dossier.model_dump(mode="json"))
    assert saved.status_code == 200, saved.text
    checked = client.post(f"/v1/shipments/{shipment}/checks")
    assert checked.status_code == 200, checked.text
    assert checked.json()["report"]["readiness"] == "READY", [
        (f["field_id"], f["status"], f["reason"]) for f in checked.json()["report"]["checks"] if f["status"] not in ("PASS", "NOT_APPLICABLE")]
    return shipment, checked.json()


@pytest.mark.parametrize("mode", ["SEA", "AIR"])
def test_complete_reviewed_dossier_is_reachable_through_http_without_forged_units(client, mode):
    shipment, checked = saved_checked(client, mode)
    assert checked["report"]["declaration_compliance"] == "PASS"
    stored = client.get(f"/v1/shipments/{shipment}/draft").json()["dossier"]
    assert stored["transports"][0]["weight_unit"]["origin"] == "EXTRACTED"
    assert stored["transports"][0]["weight_unit"]["page"] == 1
    assert stored["transports"][0]["meta"]["reviewed_by"] == "local-reviewer"


def native_dossier(client, *, packing_pieces="2", packing_gross="113", transport_gross="113.00",
                   house_marker=False, mode="AIR", supporting=None, seals=False):
    shipment = workspace.create(client, mode)
    base = f"/v1/shipments/{shipment}"
    uploaded = {}

    def upload_book(filename, rows):
        workbook = Workbook()
        workbook.active.title = "Source"
        for row in rows:
            workbook.active.append(row)
        data = BytesIO()
        workbook.save(data)
        response = client.post(f"/shipments/{shipment}/documents", files={"file": (
            filename, data.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})
        assert response.status_code == 201, response.text
        uploaded[response.json()["document_id"]] = data.getvalue()

    upload_book("invoice.xlsx", [
        ["COMMERCIAL INVOICE"], ["INVOICE NO", "000INV"], ["INVOICE DATE", "2026-01-02"],
        ["SELLER TAX ID", "000456"], ["BUYER TAX ID", "000123"], ["CURRENCY", "USD"],
        ["INCOTERM", "CIF"], ["TOTAL AMOUNT", "10.00"], [],
        ["ITEM NO", "ITEM CODE", "DESCRIPTION", "QTY", "UNIT", "UNIT PRICE", "AMOUNT", "ORIGIN", "MODEL"],
        ["1", "000P", "Pump", "2", "PCS", "5.00", "10.00", "VN", "000M"],
    ])
    upload_book("packing.xlsx", [
        ["PACKING LIST"], ["PACKING LIST NO", "000002"], ["INVOICE NO", "000INV"],
        ["TOTAL PACKAGES", packing_pieces], ["TOTAL GROSS WEIGHT", packing_gross], ["PACKAGE TYPE", "PCS"],
        ["WEIGHT UNIT", "KG"], [], ["ITEM CODE", "DESCRIPTION", "QTY", "UNIT"], ["000P", "Pump", "2", "PCS"],
    ])
    is_air = mode == "AIR"
    reference = "AWB NO: 000BILL" if is_air else "B/L NO: 000BILL"
    movement = ["FLIGHT NO: XX123"] if is_air else ["VESSEL: Synthetic Vessel", "VOYAGE: 0001E", "CONTAINER NO: CSQU3054383"]
    transport_title, kind = ("AIR WAYBILL", "AIR_WAYBILL") if is_air else ("BILL OF LADING", "BILL_OF_LADING")
    transport = [transport_title, reference, "SHIPPER TAX ID: 000456", "CONSIGNEE TAX ID: 000123",
                 "NO. OF PIECES: 2", "PACKAGE TYPE: PCS", f"GROSS WEIGHT: {transport_gross}", "WEIGHT UNIT: KG",
                 *movement, "ETA: 2026-01-04"]
    arrival = ["ARRIVAL NOTICE", "HAWB NO: 000BILL" if house_marker else reference, "ACTUAL PIECES: 2", "PACKAGE TYPE: PCS",
               "GROSS WEIGHT: 113.00", "WEIGHT UNIT: KG", *movement, "ETA: 2026-01-04",
               "ACTUAL ARRIVAL DATE: 2026-01-05", "NOTIFY PARTY TAX ID: 000123"]
    if not is_air:
        arrival.append("LOADING PLACE: AN PLACE A")
        transport.append("PORT OF LOADING: AN PLACE A")
    if seals:
        arrival.append("SEAL NO: 00027A")
        transport.append("SEAL NO: 00027A")
    uploaded.update([workspace.upload(client, shipment, transport, "transport.pdf"),
                     workspace.upload(client, shipment, arrival, "an.pdf")])
    if supporting:
        uploaded.update([workspace.upload(client, shipment, supporting, "supporting.pdf")])
    processed = client.post(base + "/process").json()
    expected_kinds = {
        "COMMERCIAL_INVOICE", "PACKING_LIST", kind, "ARRIVAL_NOTICE",
    }
    if supporting:
        expected_kinds.add("CERTIFICATE_OF_ORIGIN" if supporting[0] == "CERTIFICATE OF ORIGIN" else "PERMIT")
    assert {row.get("kind") for row in processed["outcomes"]} == expected_kinds, processed["outcomes"]
    candidate = DossierInput.model_validate(processed["candidate"])
    assert candidate.invoices[0].invoice.items[0].item_code.cell == "B11"
    assert candidate.packing_lists[0].packing_list.items[0].item_code.cell == "A10"
    assert candidate.packing_lists[0].weight_unit.cell == "B7"
    assert candidate.arrival_notices[0].gross_weight.page == 1

    dossier = checking.case(mode)
    dossier.scope = shipment
    for family in ("invoices", "packing_lists", "transports", "arrival_notices"):
        records = getattr(candidate, family)
        assert len(records) == 1
        record = records[0]
        record.meta.active_confirmed = True
        record.meta.hierarchy = "DIRECT"
        record.meta.active_evidence = "Operator compared all original synthetic documents and confirmed same lot"
        record.meta.requires_review = False
        setattr(dossier, family, records)
    for record in candidate.supporting_documents:
        record.meta.active_confirmed = True
        record.meta.hierarchy = "DIRECT"
        record.meta.active_evidence = "Operator confirmed reference and scope on the original synthetic supporting document"
    dossier.supporting_documents = candidate.supporting_documents
    if is_air:
        dossier.declaration.flight = checking.manual("XX123")
    else:
        dossier.declaration.containers = [checking.manual("CSQU3054383")]
    if seals:
        dossier.declaration.seals = [checking.manual("00027A")]
    return shipment, base, dossier, uploaded


def test_air_golden_dossier_from_native_files_through_correction_and_recheck(client):
    shipment, base, dossier, uploaded = native_dossier(client)
    dossier.declaration.gross_weight = checking.manual(checking.Decimal("108"))
    saved = workspace.save(client, shipment, dossier.model_dump(mode="json"))
    assert saved.status_code == 200, saved.text
    blocked = client.post(base + "/checks").json()
    assert blocked["report"]["readiness"] == "BLOCK"
    assert any(row["field_id"] == "DF-04" and row["lane"] == "B" and row["status"] == "ERROR"
               for row in blocked["report"]["checks"])

    correction = saved.json()["dossier"]
    correction["declaration"]["gross_weight"] = checking.manual(checking.Decimal("113")).model_dump(mode="json")
    saved = workspace.save(client, shipment, correction, version=1)
    assert saved.status_code == 200, saved.text
    assert client.get(base + "/report").json()["stale"] is True
    ready = client.post(base + "/checks").json()["report"]
    assert ready["readiness"] == "READY", [(row["field_id"], row["status"], row["reason"])
                                          for row in ready["checks"] if row["status"] in ("NOT_CHECKED", "ERROR")]
    assert client.get(base + "/export").json()["effective_readiness"] == "READY"
    for doc_id, original in uploaded.items():
        assert Path(SourceDocumentRepository().get_by_document_id(doc_id).stored_path).read_bytes() == original


def test_sea_native_files_require_correct_loading_place_and_export_saved_evidence(client):
    shipment, base, dossier, _ = native_dossier(client, mode="SEA", seals=True)
    dossier.declaration.loading_place_code = checking.manual("EXACT-B")
    data = dossier.model_dump(mode="json")
    data["declaration"]["item_identifiers"] = {
        "1": {"item_code": checking.manual("000P").model_dump(mode="json"),
              "model": checking.manual("000M").model_dump(mode="json")},
    }
    assert workspace.save(client, shipment, data).status_code == 200
    wrong = client.post(base + "/checks").json()
    location = next(row for row in wrong["report"]["checks"] if row["field_id"] == "DF-02" and row["lane"] == "B")
    assert location["status"] == "ERROR" and location["required_value"] == "EXACT-A"

    data["declaration"]["loading_place_code"] = checking.manual("EXACT-A").model_dump(mode="json")
    assert workspace.save(client, shipment, data, version=1).status_code == 200
    current = client.post(base + "/checks").json()
    assert current["report"]["readiness"] == "READY", current["report"]["coverage"]
    assert current["report"]["coverage"]["DF-10-SEALS"] == "PASS"
    report = client.get(base + "/export.xlsx")
    assert report.status_code == 200 and report.headers["content-disposition"].endswith('"customs-check-report.xlsx"')
    exported = load_workbook(BytesIO(report.content), read_only=True)
    assert exported.sheetnames == ["Tổng quan", "Kiểm tra", "Bằng chứng"]
    assert dict(exported["Tổng quan"].values)["Sẵn sàng hiện tại"] == "READY"
    assert any(row[1] == "invoice.xlsx" and row[5] == "000M" and row[10] == "I11" for row in exported["Bằng chứng"].values)
    exported.close()
    prior = load_workbook(BytesIO(client.get(base + "/export.xlsx", params={"report_id": wrong["report_id"]}).content), read_only=True)
    assert dict(prior["Tổng quan"].values)["Sẵn sàng hiện tại"] == "BLOCK"
    assert dict(prior["Tổng quan"].values)["Tình trạng báo cáo"].startswith("CŨ")
    prior.close()


@pytest.mark.parametrize("kind,title,label,requirement", [
    ("CERTIFICATE_OF_ORIGIN", "CERTIFICATE OF ORIGIN", "CERTIFICATE NO", "certificate_of_origin"),
    ("PERMIT", "IMPORT PERMIT", "PERMIT NO", "permits"),
])
def test_conditional_reference_links_to_real_uploaded_file(client, kind, title, label, requirement):
    shipment, base, dossier, _ = native_dossier(client, supporting=[title, f"{label}: 00057/AB"])
    record, = dossier.supporting_documents
    assert record.kind == kind
    reference, = record.references
    assert reference.normalized_value == "00057/AB" and reference.page == 1
    assert client.get(base + f"/documents/{record.meta.document_id}/evidence").json()["supporting"]["kind"] == kind
    dossier.conditional_requirements[requirement] = True
    dossier.applicability_evidence[requirement] = "Synthetic policy requires the original document for this goods line"
    draft = dossier.model_dump(mode="json")
    assert workspace.save(client, shipment, draft).status_code == 200
    assert client.post(base + "/checks").json()["report"]["readiness"] == "BLOCK"
    entered = [checking.manual("00057/AB").model_dump(mode="json")]
    if kind == "CERTIFICATE_OF_ORIGIN":
        draft["declaration"]["origin_certificate_references"] = entered
    else:
        draft["declaration"]["canonical"]["items"][0]["permit_references"] = entered
    assert workspace.save(client, shipment, draft, version=1).status_code == 200
    checked = client.post(base + "/checks").json()["report"]
    assert checked["readiness"] == "READY", checked["coverage"]
    finding = next(row for row in checked["checks"] if row["finding_key"] == f"conditional:{requirement}")
    assert finding["source_values"][0]["page"] == 1
    draft["supporting_documents"][0]["references"][0]["normalized_value"] = "FORGED-00057"
    assert workspace.save(client, shipment, draft, version=2).status_code == 422


@pytest.mark.parametrize("form,expected_references", [("FORM E", ["00057/AB"]), ("FORM D", [])])
def test_co_reference_no_is_scoped_to_form_e(client, form, expected_references):
    shipment, base, dossier, _ = native_dossier(client, supporting=[
        "CERTIFICATE OF ORIGIN", form, "Reference No.: 00057/AB",
    ])
    record, = dossier.supporting_documents
    assert [reference.normalized_value for reference in record.references] == expected_references
    assert record.meta.requires_review is (not expected_references)
    if expected_references:
        assert record.references[0].page == 1
        assert record.references[0].source_document_id == record.meta.document_id
        endpoint = base + f"/documents/{record.meta.document_id}/evidence"
        assert client.get(endpoint).json()["supporting"]["references"][0]["normalized_value"] == "00057/AB"
        assert workspace.save(client, shipment, dossier.model_dump(mode="json")).status_code == 200


def test_vietnamese_declaration_permit_fields_do_not_establish_a_standalone_permit(client):
    shipment = workspace.create(client)
    base = f"/v1/shipments/{shipment}"
    workbook = Workbook()
    workbook.active.append(["Tờ khai hàng hóa nhập khẩu (thông báo kết quả phân luồng)"])
    workbook.active.append(["Giấy phép nhập khẩu"])
    workbook.active.append(["PERMIT NO", "00057/AB"])
    buffer = BytesIO()
    workbook.save(buffer)
    response = client.post(f"/shipments/{shipment}/documents", files={
        "file": ("synthetic.xlsx", buffer.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    })
    assert response.status_code == 201
    document_id = response.json()["document_id"]
    processed = client.post(base + "/process").json()
    outcome, = processed["outcomes"]
    assert outcome["status"] == "NEEDS_REVIEW"
    assert outcome["kind"] != "PERMIT"
    assert processed["candidate"]["supporting_documents"] == []
    assert client.get(base + f"/documents/{document_id}/evidence").json()["supporting"] is None


def test_arrival_review_required_by_stored_result_blocks_readiness(client, monkeypatch):
    upload = workspace.upload

    def upload_with_ambiguous_arrival_weight(client, shipment, lines, filename):
        if filename == "an.pdf":
            lines = [*lines, "GROSS WEIGHT / CHARGEABLE WEIGHT: 113 / 120"]
        return upload(client, shipment, lines, filename)

    monkeypatch.setattr(workspace, "upload", upload_with_ambiguous_arrival_weight)
    shipment, base, dossier, _ = native_dossier(client)
    notice = dossier.arrival_notices[0]
    extracted = client.get(f"{base}/documents/{notice.meta.document_id}/evidence").json()["arrival"]
    assert extracted["status"] == "NEEDS_REVIEW"
    assert any(issue["code"] == "AMBIGUOUS_ARRIVAL_VALUE" for issue in extracted["issues"])
    assert not notice.meta.requires_review  # The fixture represents a draft with a cleared client flag.
    saved = workspace.save(client, shipment, dossier.model_dump(mode="json"))
    assert saved.status_code == 200
    assert saved.json()["dossier"]["arrival_notices"][0]["meta"]["requires_review"] is True
    assert client.post(base + "/checks").json()["report"]["readiness"] == "BLOCK"


@pytest.mark.parametrize("family", ["invoices", "packing_lists", "transports"])
def test_active_review_status_cannot_be_cleared_by_draft(client, family):
    from customs_ai.repositories.extraction_models import ExtractionReplacement

    shipment, dossier = seed(client)
    record = getattr(dossier, family)[0]
    stored = SourceDocumentRepository().get_by_document_id(record.meta.document_id)
    repository = DocumentExtractionRepository()
    active = repository.get_active(stored.document_id)
    review = active.result.model_copy(update={"status": ExtractionStatus.NEEDS_REVIEW})
    replacement = repository.replace_active(ExtractionReplacement(
        document_id=stored.document_id, source_file_hash=stored.file_hash,
        expected_processing_status=stored.processing_status, expected_active_extraction_id=active.extraction_id,
        result=review,
    ))
    record.meta.extraction_id = replacement.extraction_id
    record.meta.requires_review = False
    saved = workspace.save(client, shipment, dossier.model_dump(mode="json"))
    assert saved.status_code == 200
    assert saved.json()["dossier"][family][0]["meta"]["requires_review"] is True
    assert client.post(f"/v1/shipments/{shipment}/checks").json()["report"]["readiness"] == "BLOCK"


def test_legacy_extracted_xls_formula_cache_is_review_required(client, monkeypatch):
    from struct import pack
    import xlwt
    from customs_ai.domain.schema import CanonicalField, Invoice

    legacy_formula = xlwt.BIFFRecords.FormulaRecord

    class ExistingCache(legacy_formula):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self._rec_data = self._rec_data[:6] + pack("<d", 10.0) + self._rec_data[14:]

    monkeypatch.setattr(xlwt.BIFFRecords, "FormulaRecord", ExistingCache)
    book = xlwt.Workbook()
    sheet = book.add_sheet("Invoice")
    sheet.write(0, 0, "COMMERCIAL INVOICE")
    sheet.write(1, 0, "TOTAL AMOUNT")
    sheet.write(1, 1, xlwt.Formula("5+5"))
    buffer = BytesIO()
    book.save(buffer)
    shipment = workspace.create(client)
    response = client.post(f"/shipments/{shipment}/documents",
                           files={"file": ("cached.xls", buffer.getvalue(), "application/vnd.ms-excel")})
    assert response.status_code == 201
    document_id = response.json()["document_id"]
    sources = SourceDocumentRepository()
    sources.update_classification_metadata(document_id, "COMMERCIAL_INVOICE", 0.95, ProcessingStatus.CLASSIFIED)
    source = sources.get_by_document_id(document_id)
    old_value = CanonicalField[checking.Decimal](
        origin=ValueOrigin.EXTRACTED, normalized_value=checking.Decimal("10.0"),
        raw_value="10.0", sheet="Invoice", cell="B2", source_document_id=document_id,
    )
    DocumentExtractionRepository().save_attempt(ExtractionAttempt(
        document_id=document_id, source_file_hash=source.file_hash, expected_processing_status=source.processing_status,
        result=InvoiceHeaderExtractionResult(invoice=Invoice(total_amount=old_value), status=ExtractionStatus.EXTRACTED),
    ))
    candidate = workspace.candidate(client, shipment)
    assert candidate["invoices"][0]["meta"]["requires_review"] is True
    candidate["invoices"][0]["meta"]["requires_review"] = False
    saved = workspace.save(client, shipment, candidate)
    assert saved.status_code == 200
    assert saved.json()["dossier"]["invoices"][0]["meta"]["requires_review"] is True


@pytest.mark.parametrize("cross_verified", [True, False])
def test_scanned_awb_uses_only_cross_verified_persisted_source_context(client, monkeypatch, cross_verified):
    from PIL import Image, ImageDraw
    from customs_ai.application import composition
    from customs_ai.vision import factory
    from customs_ai.vision.enums import TextResolutionSource, VerificationLevel
    from customs_ai.vision.models import ResolvedPdfDocument, ResolvedPdfPage

    upload = workspace.upload
    scanned = {}

    def upload_scan(client, shipment, lines, filename):
        if filename != "transport.pdf":
            return upload(client, shipment, lines, filename)
        buffer = BytesIO()
        with Image.new("RGB", (700, 900), "white") as page:
            ImageDraw.Draw(page).multiline_text((40, 40), "\n".join(lines), fill="black")
            page.save(buffer, "PDF")
        pdf = buffer.getvalue()
        response = client.post(f"/shipments/{shipment}/documents",
                               files={"file": (filename, pdf, "application/pdf")})
        assert response.status_code == 201
        document_id = response.json()["document_id"]
        scanned[document_id] = "\n".join(lines)
        return document_id, pdf

    class VerifiedOcr:
        def resolve_document(self, document_id, parsed):
            if document_id not in scanned:
                return parsed
            source = TextResolutionSource.CROSS_VERIFIED_VISUAL if cross_verified else TextResolutionSource.OCR_LOCAL
            level = VerificationLevel.CROSS_VERIFIED if cross_verified else VerificationLevel.SINGLE_PROVIDER
            page = ResolvedPdfPage(page=1, text=scanned[document_id], confidence=0.99, agreement_score=1.0,
                                   source=source, verification_level=level, requires_review=False)
            return ResolvedPdfDocument(document_id=document_id, page_count=1, visual_pages=[1],
                                       pages=[page], requires_review=False)

    monkeypatch.setattr(workspace, "upload", upload_scan)
    monkeypatch.setattr(factory, "vision_service_factory", lambda repository: VerifiedOcr())
    monkeypatch.setattr(composition, "vision_service_factory", factory.vision_service_factory)
    shipment, base, dossier, _ = native_dossier(client)

    def no_rerun(repository):
        raise AssertionError("Dossier review should not restart OCR.")

    monkeypatch.setattr(factory, "vision_service_factory", no_rerun)
    tracked_bill = dossier.transports[0]
    assert not getattr(tracked_bill, "weight_unit") or tracked_bill.weight_unit.page == 1
    saved = workspace.save(client, shipment, dossier.model_dump(mode="json"))
    if cross_verified:
        assert saved.status_code == 200, saved.text
        assert saved.json()["dossier"]["transports"][0]["weight_unit"]["normalized_value"] == "KG"
        assert client.post(base + "/checks").json()["report"]["readiness"] == "READY"
    else:
        assert saved.status_code == 409


def test_native_packing_totals_conflict_keeps_both_original_values_and_blocks(client):
    shipment, base, dossier, _ = native_dossier(client, packing_pieces="7", packing_gross="999")
    assert workspace.save(client, shipment, dossier.model_dump(mode="json")).status_code == 200
    checked = client.post(base + "/checks").json()["report"]
    assert checked["readiness"] == "BLOCK" and checked["document_reconciliation"] == "OPEN"
    findings = {row["finding_key"]: row for row in checked["checks"]}
    assert findings["DF-03:packing-totals"]["status"] == "ERROR"
    weight = findings["DF-04:packing-totals"]
    assert weight["status"] == "ERROR"
    assert [(s["raw_value"].strip(), s["page"], s["cell"]) for s in weight["source_values"] if s["field_path"] == "gross_weight"] == [
        ("999", None, "B5"), ("113.00", 1, None),
    ]


def test_explicit_house_label_cannot_be_downgraded_to_direct_by_client(client):
    shipment, _, dossier, _ = native_dossier(client, house_marker=True)
    response = workspace.save(client, shipment, dossier.model_dump(mode="json"))
    assert response.status_code == 409, response.text
    assert "master or house Arrival Notice" in response.json()["detail"]


def test_source_proposal_requires_credential_and_cannot_erase_original_awb_an_conflict(client, monkeypatch):
    token = "synthetic-source-review-token-" + "1" * 32
    monkeypatch.setenv("CHECKER_REVIEWER_TOKENS", json.dumps({"Authenticated Reviewer": token}))
    shipment, base, dossier, _ = native_dossier(client, transport_gross="108.00")
    dossier.declaration.gross_weight = checking.manual(checking.Decimal("108"))
    first = workspace.save(client, shipment, dossier.model_dump(mode="json"))
    assert first.status_code == 200, first.text
    data = first.json()["dossier"]
    an = data["arrival_notices"][0]
    proposal = checking.manual(checking.Decimal("108")).model_dump(mode="json")
    proposal["source_document_id"] = an["meta"]["document_id"]
    an["gross_weight"] = {**proposal, "page": 1, "raw_value": "108"}
    auth = {"Authorization": "Bearer " + token}

    def save_proposal(headers):
        return client.put(base + "/draft", json={"expected_version": 1, "actor": "untrusted-name", "dossier": data}, headers=headers)

    assert save_proposal(auth).status_code == 422
    an["gross_weight"] = proposal
    assert save_proposal({}).status_code == 403
    assert client.get(base + "/draft").json()["version"] == 1
    accepted = save_proposal(auth)
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["actor"] == "Authenticated Reviewer"
    checked = client.post(base + "/checks").json()["report"]
    assert checked["readiness"] == "BLOCK" and checked["document_reconciliation"] == "OPEN"
    finding = next(row for row in checked["checks"] if row["field_id"] == "SOURCE-CORRECTION")
    assert finding["status"] == "NOT_CHECKED"
    assert finding["source_values"][0]["raw_value"].strip() == "113.00"
    assert finding["source_values"][0]["page"] == 1
    assert finding["calculation"]["proposed_value"] == "108"
    assert token not in client.get(base + "/export").text


def test_additional_unprocessed_document_stales_report_and_cannot_be_silently_ignored(client):
    shipment, checked = saved_checked(client)
    workspace.upload(client, shipment, workspace.AN, filename="new-arrival-revision.pdf")
    old = client.get(f"/v1/shipments/{shipment}/report").json()
    assert old["stale"] is True and old["effective_readiness"] == "BLOCK"
    rerun = client.post(f"/v1/shipments/{shipment}/checks")
    assert rerun.status_code in (200, 409, 422), rerun.text
    if rerun.status_code == 200:
        assert rerun.json()["report"]["readiness"] == "BLOCK", "New uploaded source was omitted from the saved dossier yet readiness became READY."


def test_policy_version_change_invalidates_old_report(client, monkeypatch):
    import customs_ai.rules.engine as policy
    shipment, _ = saved_checked(client)
    monkeypatch.setattr(policy, "POLICY_VERSION", "OP-AN-DECL:independent-test-revision")
    response = client.get(f"/v1/shipments/{shipment}/report")
    assert response.status_code == 200
    assert response.json()["stale"] is True and response.json()["effective_readiness"] == "BLOCK"


def test_authorized_acceptor_configuration_change_invalidates_old_report(client, monkeypatch):
    monkeypatch.delenv("CHECKER_AUTHORIZED_ACCEPTORS", raising=False)
    shipment, _ = saved_checked(client)
    monkeypatch.setenv("CHECKER_AUTHORIZED_ACCEPTORS", "Different authorized reviewer")
    response = client.get(f"/v1/shipments/{shipment}/export")
    assert response.status_code == 200
    assert response.json()["stale"] is True and response.json()["effective_readiness"] == "BLOCK"


def test_source_gate_code_change_invalidates_a_saved_ready_report(client, monkeypatch):
    shipment, _ = saved_checked(client)
    read_original = Path.read_bytes

    def read_changed(path):
        contents = read_original(path)
        return contents + b"\n# New source gate version" if path.name == "transport_safety.py" else contents

    monkeypatch.setattr(Path, "read_bytes", read_changed)
    report = client.get(f"/v1/shipments/{shipment}/report").json()
    assert report["stale"] is True and report["effective_readiness"] == "BLOCK"


def test_client_cannot_forge_extracted_transport_unit(client):
    shipment, dossier = seed(client)
    dossier.transports[0].weight_unit = checking.source("KG", "BILL")
    response = workspace.save(client, shipment, dossier.model_dump(mode="json"))
    assert response.status_code == 422


def test_client_cannot_relabel_chargeable_as_extracted_gross(client):
    shipment, dossier = seed(client)
    data = dossier.model_dump(mode="json")
    an = data["arrival_notices"][0]
    an["chargeable_weight"] = an["gross_weight"]
    an["gross_weight"] = None
    response = workspace.save(client, shipment, data)
    assert response.status_code == 422


def test_old_report_remains_stale_when_current_draft_changes_catalog(client):
    shipment, checked = saved_checked(client, "SEA")
    saved = client.get(f"/v1/shipments/{shipment}/draft").json()
    saved["dossier"]["location_catalog"]["AN PLACE A"] = "DIFFERENT-CODE"
    assert workspace.save(client, shipment, saved["dossier"], version=saved["version"]).status_code == 200
    old = client.get(f"/v1/shipments/{shipment}/report", params={"report_id": checked["report_id"]}).json()
    assert old["stale"] is True and old["effective_readiness"] == "BLOCK"


def test_claiming_allowlisted_acceptor_name_does_not_authenticate_exception(client, monkeypatch):
    monkeypatch.setenv("CHECKER_AUTHORIZED_ACCEPTORS", "Owner")
    shipment, dossier = seed(client, buyer_id="LEGITIMATELY-DIFFERENT-BUYER")
    first = workspace.save(client, shipment, dossier.model_dump(mode="json"))
    assert first.status_code == 200, first.text
    first_check = client.post(f"/v1/shipments/{shipment}/checks")
    assert first_check.status_code == 200, first_check.text
    finding = next(f for f in first_check.json()["report"]["checks"] if f["finding_key"] == "party-relationships")
    saved = client.get(f"/v1/shipments/{shipment}/draft").json()
    payload = DossierInput.model_validate(saved["dossier"])
    payload.exceptions.append(AcceptedException(exception_id="FORGED-AUTHORITY", finding_key=finding["finding_key"],
        field_ids=["DF-11"], document_ids=[v["document_id"] for v in finding["source_values"]],
        differing_values={v["document_id"] + ":" + v["field_path"]: str(v["value"]) for v in finding["source_values"]},
        reason="Client claims the allowlisted Owner name", evidence=["CLAIMED-AUTHORITY"], accepted_by="Owner",
        accepted_at=datetime.now(timezone.utc), policy_version=first_check.json()["report"]["policy_version"],
        input_hash=source_snapshot_hash(payload), authority_confirmed=True))
    saved_exception = workspace.save(client, shipment, payload.model_dump(mode="json"), version=saved["version"])
    assert saved_exception.status_code in (200, 403, 422), saved_exception.text
    if saved_exception.status_code == 200:
        rerun = client.post(f"/v1/shipments/{shipment}/checks")
        assert rerun.status_code == 200, rerun.text
        assert rerun.json()["report"]["readiness"] == "BLOCK"
        actual = next(f for f in rerun.json()["report"]["checks"] if f["finding_key"] == "party-relationships")
        assert actual["accepted_exception_id"] is None


@pytest.mark.parametrize("path,method,payload", [
    ("/v1/shipments", "post", {"title": "Injected write", "mode": "AIR"}),
    ("/v1/shipments/unknown/draft", "put", {}),
    ("/v1/shipments/unknown/checks", "post", {}),
])
def test_foreign_origin_browser_cannot_write_local_workspace(client, path, method, payload):
    response = getattr(client, method)(path, json=payload, headers={"Origin": "https://untrusted.example"})
    assert response.status_code == 403


def test_untrusted_host_cannot_access_internal_workspace(client):
    assert client.get("/v1/shipments", headers={"Host": "untrusted.example"}).status_code == 400


def test_json_error_responses_do_not_expose_server_paths_or_source_contents(client):
    response = client.get("/v1/shipments/unknown")
    assert response.status_code == 404
    assert str(settings.upload_root) not in response.text
    assert str(settings.db_path) not in response.text
    assert "Traceback" not in response.text


def test_transport_classified_for_other_mode_cannot_supply_current_dossier(client):
    shipment, dossier = seed(client, "SEA")
    source = SourceDocumentRepository()
    source.update_classification_metadata("BILL", "AIR_WAYBILL", 0.9, ProcessingStatus.CLASSIFIED)
    saved = workspace.save(client, shipment, dossier.model_dump(mode="json"))
    assert saved.status_code in (200, 409, 422), saved.text
    if saved.status_code == 200:
        checked = client.post(f"/v1/shipments/{shipment}/checks")
        assert checked.status_code in (200, 409, 422), checked.text
        if checked.status_code == 200:
            assert checked.json()["report"]["readiness"] == "BLOCK", "AIR_WAYBILL metadata was accepted as SEA Bill evidence."


def test_relabeling_old_transport_metadata_cannot_establish_air_waybill_evidence(client):
    shipment, dossier = seed(client, transport_title="BILL OF LADING")
    assert SourceDocumentRepository().get_by_document_id("BILL").detected_document_type == "AIR_WAYBILL"
    response = workspace.save(client, shipment, dossier.model_dump(mode="json"))
    assert response.status_code == 409, response.text
    assert "Original transport content" in response.json()["detail"]


def test_legacy_active_truck_waybill_requires_review_and_keeps_history(client):
    shipment, dossier = seed(client, mode="SEA", transport_title="TRUCK WAYBILL NO: QA-ROAD-1")
    storage = DocumentExtractionRepository()
    historic = storage.get_active("BILL")
    projected, = workspace.candidate(client, shipment)["transports"]
    assert projected["meta"]["requires_review"] is True
    assert workspace.save(client, shipment, dossier.model_dump(mode="json")).status_code == 409
    assert storage.get_active("BILL") == historic


def exception_request(client):
    """Save a genuine, otherwise eligible cross-role discrepancy request."""
    shipment, dossier = seed(client, buyer_id="BUYER-OTHER-ROLE")
    assert workspace.save(client, shipment, dossier.model_dump(mode="json")).status_code == 200
    checked = client.post(f"/v1/shipments/{shipment}/checks")
    assert checked.status_code == 200, checked.text
    finding = next(f for f in checked.json()["report"]["checks"] if f["finding_key"] == "party-relationships")
    saved = client.get(f"/v1/shipments/{shipment}/draft").json()
    payload = DossierInput.model_validate(saved["dossier"])
    values = {v["document_id"] + ":" + v["field_path"]: str(v["value"]) for v in finding["source_values"]}
    if finding["declaration_value"] is not None:
        values["declaration"] = str(finding["declaration_value"])
    payload.exceptions.append(AcceptedException(exception_id="ROLE-EXCEPTION", finding_key=finding["finding_key"],
        field_ids=["DF-11"], document_ids=[v["document_id"] for v in finding["source_values"]],
        differing_values=values, reason="Buyer and importer are evidenced distinct parties", evidence=["SIGNED-ROLE-RELATIONSHIP"],
        accepted_by="untrusted-client-name", accepted_at=datetime.now(timezone.utc),
        policy_version=checked.json()["report"]["policy_version"], input_hash=source_snapshot_hash(payload)))
    updated = workspace.save(client, shipment, payload.model_dump(mode="json"), version=saved["version"])
    assert updated.status_code == 200, updated.text
    return shipment, updated.json()


def test_exception_acceptance_requires_real_credential_and_records_authenticated_actor(client, monkeypatch):
    token = "synthetic-test-review-token-" + "1" * 32
    monkeypatch.setenv("CHECKER_REVIEWER_TOKENS", json.dumps({"Actual Owner": token}))
    shipment, saved = exception_request(client)
    url = f"/v1/shipments/{shipment}/exceptions/accept"
    body = {"expected_version": saved["version"], "exception_id": "ROLE-EXCEPTION"}
    for headers in ({}, {"Authorization": "Bearer wrong-token"}):
        response = client.post(url, json=body, headers=headers)
        assert response.status_code == 403
        assert client.get(f"/v1/shipments/{shipment}/draft").json()["version"] == saved["version"]
    accepted = client.post(url, json=body, headers={"Authorization": "Bearer " + token})
    assert accepted.status_code == 200, accepted.text
    exception = accepted.json()["dossier"]["exceptions"][0]
    assert exception["accepted_by"] == "Actual Owner" and exception["authority_confirmed"] is True
    checked = client.post(f"/v1/shipments/{shipment}/checks")
    assert checked.status_code == 200, checked.text
    assert checked.json()["report"]["readiness"] == "READY"
    actual = next(f for f in checked.json()["report"]["checks"] if f["finding_key"] == "party-relationships")
    assert actual["discrepancy_state"] == "OPEN" and actual["accepted_exception_id"] == "ROLE-EXCEPTION"
    events = client.get(f"/v1/shipments/{shipment}/history").json()["events"]
    assert any(e["action"] == "EXCEPTION_ACCEPTED" and e["actor"] == "Actual Owner" for e in events)
    assert token not in client.get(f"/v1/shipments/{shipment}/export").text


def test_exception_request_binds_current_report_and_requires_separate_acceptance(client, monkeypatch):
    token = "synthetic-review-credential-" + "3" * 32
    monkeypatch.setenv("CHECKER_REVIEWER_TOKENS", json.dumps({"Reviewer": token}))
    shipment, dossier = seed(client, buyer_id="DIFFERENT-BUYER")
    assert workspace.save(client, shipment, dossier.model_dump(mode="json")).status_code == 200
    base = f"/v1/shipments/{shipment}"
    report = client.post(base + "/checks").json()
    body = {"report_id": report["report_id"], "finding_key": "party-relationships", "actor": "operator",
            "reason": "Documented role difference", "evidence": "ROLE-EVIDENCE-01"}
    assert client.post(base + "/exceptions/request", json={**body, "finding_key": "bill-identity"}).status_code == 422
    raised = client.post(base + "/exceptions/request", json=body)
    assert raised.status_code == 200, raised.text
    draft = raised.json()
    request, = draft["dossier"]["exceptions"]
    assert request["authority_confirmed"] is False
    assert client.post(base + "/exceptions/request", json=body).status_code == 409
    assert client.post(base + "/checks").json()["report"]["readiness"] == "BLOCK"
    accepted = client.post(base + "/exceptions/accept", json={
        "expected_version": draft["version"], "exception_id": request["exception_id"]},
        headers={"Authorization": "Bearer " + token})
    assert accepted.status_code == 200, accepted.text
    assert client.post(base + "/checks").json()["report"]["readiness"] == "READY"


@pytest.mark.parametrize("mutation", ["changed_reason", "changed_fact", "revoked_authority"])
def test_attested_exception_cannot_be_replayed_after_payload_or_authority_changes(client, monkeypatch, mutation):
    token = "synthetic-test-review-token-" + "2" * 32
    monkeypatch.setenv("CHECKER_REVIEWER_TOKENS", json.dumps({"Actual Owner": token}))
    shipment, saved = exception_request(client)
    accepted = client.post(f"/v1/shipments/{shipment}/exceptions/accept", json={
        "expected_version": saved["version"], "exception_id": "ROLE-EXCEPTION"},
        headers={"Authorization": "Bearer " + token})
    assert accepted.status_code == 200, accepted.text
    ready = client.post(f"/v1/shipments/{shipment}/checks")
    assert ready.status_code == 200 and ready.json()["report"]["readiness"] == "READY", ready.text
    if mutation == "revoked_authority":
        monkeypatch.setenv("CHECKER_REVIEWER_TOKENS", "{}")
    else:
        saved = client.get(f"/v1/shipments/{shipment}/draft").json()
        if mutation == "changed_reason":
            saved["dossier"]["exceptions"][0]["reason"] = "Different rationale never attested by reviewer"
        else:
            saved["dossier"]["declaration"]["canonical"]["importer"]["tax_id"] = checking.manual("ANOTHER-IMPORTER").model_dump(mode="json")
        response = workspace.save(client, shipment, saved["dossier"], version=saved["version"])
        assert response.status_code == 200, response.text
    old = client.get(f"/v1/shipments/{shipment}/report").json()
    assert old["stale"] is True and old["effective_readiness"] == "BLOCK"
    rerun = client.post(f"/v1/shipments/{shipment}/checks")
    assert rerun.status_code == 200, rerun.text
    assert rerun.json()["report"]["readiness"] == "BLOCK"
    assert all(f["accepted_exception_id"] is None for f in rerun.json()["report"]["checks"])


def test_supplied_unsupported_tax_fields_cannot_inherit_arithmetic_pass(client):
    shipment, dossier = seed(client)
    dossier.declaration.canonical.items[0].tax_fields.append(checking.manual("VAT=UNVERIFIED-RATE"))
    saved = workspace.save(client, shipment, dossier.model_dump(mode="json"))
    assert saved.status_code == 200, saved.text
    result = client.post(f"/v1/shipments/{shipment}/checks")
    assert result.status_code == 200, result.text
    assert result.json()["report"]["readiness"] == "BLOCK"
    tax = next(f for f in result.json()["report"]["checks"] if f["field_id"] == "DF-26-TAX")
    assert tax["status"] == "NOT_CHECKED" and tax["critical"] is True


def test_rule_registry_byte_change_invalidates_existing_report(client, monkeypatch, tmp_path):
    import customs_ai.rules.engine as rules
    configured = tmp_path / "independent-rules.yaml"
    original = rules.DEFAULT_RULE_REGISTRY_PATH.read_bytes()
    configured.write_bytes(original)
    monkeypatch.setattr(rules, "DEFAULT_RULE_REGISTRY_PATH", configured)
    shipment, _ = saved_checked(client)
    assert client.get(f"/v1/shipments/{shipment}/report").json()["stale"] is False
    configured.write_bytes(original + b"\n# Changed active registry evidence after the check\n")
    old = client.get(f"/v1/shipments/{shipment}/report").json()
    assert old["stale"] is True and old["effective_readiness"] == "BLOCK", "A changed current rule registry reused the old readiness report."


@pytest.mark.parametrize("field", ["container_numbers", "seal_numbers"])
def test_explicit_bill_references_cannot_be_treated_as_inapplicable_air_coverage(client, field):
    shipment, dossier = seed(client, "AIR", reference_field=field)
    saved = workspace.save(client, shipment, dossier.model_dump(mode="json"))
    assert saved.status_code == 200, saved.text
    checked = client.post(f"/v1/shipments/{shipment}/checks")
    assert checked.status_code == 200, checked.text
    assert checked.json()["report"]["readiness"] == "BLOCK", f"Supplied Bill {field} were ignored rather than reconciled or marked unsupported."
    assert any(f["field_id"].startswith("DF-10") and f["status"] in ("ERROR", "NOT_CHECKED")
               for f in checked.json()["report"]["checks"])


@pytest.mark.parametrize("defect", ["unknown_procedure", "unknown_office", "missing_context_evidence", "missing_location_definition"])
def test_unknown_context_or_unproved_exact_location_catalog_blocks_http_readiness(client, defect):
    shipment, dossier = seed(client, "SEA")
    data = dossier.model_dump(mode="json")
    if defect == "unknown_procedure":
        data["declaration"]["canonical"]["declaration_type"]["normalized_value"] = "UNSUPPORTED-PROCEDURE"
    elif defect == "unknown_office":
        data["declaration"]["canonical"]["customs_office"]["normalized_value"] = "UNSUPPORTED-OFFICE"
    elif defect == "missing_context_evidence":
        data["context_catalog_evidence"] = None
    else:
        data["location_field_definition"] = None
    saved = workspace.save(client, shipment, data)
    assert saved.status_code in (200, 422), saved.text
    if saved.status_code == 200:
        checked = client.post(f"/v1/shipments/{shipment}/checks")
        assert checked.status_code == 200, checked.text
        assert checked.json()["report"]["readiness"] == "BLOCK", "Unapproved context or semantically unspecified location mapping became READY."


def test_client_cannot_relabel_all_evidence_as_an_unrelated_shipment_scope(client):
    shipment, dossier = seed(client)
    dossier.scope = "OTHER-LOT-NO-AUTHORITATIVE-RELATIONSHIP"
    for record in [*dossier.invoices, *dossier.packing_lists, *dossier.transports, *dossier.arrival_notices]:
        record.meta.shipment_scope = dossier.scope
    saved = workspace.save(client, shipment, dossier.model_dump(mode="json"))
    assert saved.status_code in (200, 409, 422), saved.text
    if saved.status_code == 200:
        checked = client.post(f"/v1/shipments/{shipment}/checks")
        assert checked.status_code in (200, 409, 422), checked.text
        if checked.status_code == 200:
            assert checked.json()["report"]["readiness"] == "BLOCK", "Matching client scope strings replaced the route's authoritative shipment identity."


def test_exporter_disagreement_with_explicit_seller_and_shipper_cannot_be_silent_pass(client):
    shipment, dossier = seed(client, exporter_disagrees=True)
    response = workspace.save(client, shipment, dossier.model_dump(mode="json"))
    assert response.status_code == 200, response.text
    checked = client.post(f"/v1/shipments/{shipment}/checks")
    assert checked.status_code == 200, checked.text
    assert checked.json()["report"]["readiness"] == "BLOCK", "Distinct seller/shipper/exporter roles were never reconciled."
    assert any(f["field_id"] == "DF-12" and f["status"] in ("ERROR", "NOT_CHECKED") for f in checked.json()["report"]["checks"])


def test_client_cannot_forge_extracted_declaration_provenance_without_an_intake_adapter(client):
    shipment, dossier = seed(client)
    field = dossier.declaration.canonical.items[0].hs_code
    field.origin = ValueOrigin.EXTRACTED
    field.raw_value = "00123456"
    field.source_document_id = "NO-SUCH-DECLARATION-SOURCE"
    field.page = 88
    saved = workspace.save(client, shipment, dossier.model_dump(mode="json"))
    assert saved.status_code == 422, saved.text
    assert client.get(f"/v1/shipments/{shipment}/draft").json()["version"] == 0
