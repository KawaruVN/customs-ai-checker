from datetime import datetime, timezone
from hashlib import sha256
import json

from openpyxl import Workbook
import pytest

from customs_ai.application.transport_extraction import build_transport_extraction_service
from customs_ai.config import settings
from customs_ai.extraction.enums import ExtractionStatus
from customs_ai.ingestion.enums import ProcessingStatus
from customs_ai.ingestion.models import SourceDocument
from customs_ai.repositories.document_extractions import DocumentExtractionRepository
from customs_ai.repositories.extraction_models import serialize_result
from customs_ai.repositories.source_documents import SourceDocumentRepository


def source(rows, kind="BILL_OF_LADING", doc_id="DOC-TRANSPORT"):
    path = settings.upload_root / "SHIP-TRANSPORT" / doc_id / "original.xlsx"
    path.parent.mkdir(parents=True, exist_ok=True)
    wb = Workbook()
    for row in rows:
        wb.active.append(row)
    wb.save(path)
    raw = path.read_bytes()
    item = SourceDocument(document_id=doc_id, shipment_id="SHIP-TRANSPORT", original_filename="synthetic.xlsx",
        file_type="xlsx", mime_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        file_hash=sha256(raw).hexdigest(), file_size=len(raw), stored_path=str(path.resolve()),
        upload_time=datetime.now(timezone.utc), processing_status=ProcessingStatus.CLASSIFIED,
        detected_document_type=kind, classification_confidence=0.9)
    repo = SourceDocumentRepository()
    repo.create(item)
    return repo, item, raw


def test_real_xlsx_service_v3_fresh_read_and_explicit_replacement():
    repo, item, raw = source([["BILL OF LADING"], ["B/L NO", "000001Ab"], ["SHIPPER", "Source Party"],
        ["GROSS WEIGHT", "113.00"], ["CONTAINER NO", "CSQU3054383"], ["SEAL NO", "00001a"]])
    service = build_transport_extraction_service(repo)
    outcome = service.extract_transport_document(item.document_id)
    assert outcome.persisted, outcome.result.issues
    assert outcome.result.status == ExtractionStatus.EXTRACTED
    assert outcome.result.transport_document.document_number.normalized_value == "000001Ab"
    assert outcome.result.transport_document.gross_weight.sheet == "Sheet"
    assert outcome.result.transport_document.gross_weight.cell == "B4"
    fresh = DocumentExtractionRepository().get_active(item.document_id)
    assert fresh.result == outcome.result
    assert json.loads(serialize_result(fresh.result))["format_version"] == 3
    assert not service.extract_transport_document(item.document_id).persisted
    replaced = service.extract_transport_document(item.document_id, expected_active_extraction_id=fresh.extraction_id)
    assert replaced.persisted and replaced.record.attempt_number == 2
    assert not service.extract_transport_document(item.document_id, expected_active_extraction_id=fresh.extraction_id).persisted
    assert len(DocumentExtractionRepository().list_history(item.document_id)) == 2
    assert item.file_hash == sha256(raw).hexdigest()
    assert open(item.stored_path, "rb").read() == raw


@pytest.mark.parametrize("title,kind", [("ARRIVAL NOTICE", "AIR_WAYBILL"), ("SEA WAYBILL", "BILL_OF_LADING"),
    ("SHIPPING MANIFEST", "BILL_OF_LADING"), ("AIR CARGO MANIFEST", "AIR_WAYBILL"), ("COMMERCIAL INVOICE", "AIR_WAYBILL")])
def test_kind_refusal_has_zero_extraction_history_or_metadata_mutation(title, kind):
    repo, item, _ = source([[title], ["AWB NO", "00112345678"], ["B/L NO", "000001"], ["SHIPPER", "Synthetic"]], kind)
    before = repo.get_by_document_id(item.document_id)
    outcome = build_transport_extraction_service(repo).extract_transport_document(item.document_id)
    assert not outcome.persisted
    assert any(i.code == "TRANSPORT_KIND_NOT_AUTHORIZED" for i in outcome.result.issues)
    assert DocumentExtractionRepository().list_history(item.document_id) == []
    assert repo.get_by_document_id(item.document_id) == before


def test_source_hash_change_and_wrong_current_kind_are_refused():
    repo, item, _ = source([["AIR WAYBILL"], ["AWB NO", "00112345678"], ["FLIGHT NO", "VN001"]], "AIR_WAYBILL")
    with open(item.stored_path, "ab") as handle:
        handle.write(b"changed")
    outcome = build_transport_extraction_service(repo).extract_transport_document(item.document_id)
    assert not outcome.persisted
    assert DocumentExtractionRepository().list_history(item.document_id) == []


def test_air_source_without_container_is_a_valid_extraction_not_missing_reference():
    repo, item, _ = source([["AIR WAYBILL"], ["AWB NO", "00112345678"], ["FLIGHT NO", "VN001"], ["GROSS WEIGHT", "0.00"]], "AIR_WAYBILL")
    outcome = build_transport_extraction_service(repo).extract_transport_document(item.document_id)
    assert outcome.persisted
    assert outcome.result.status == ExtractionStatus.EXTRACTED
    assert outcome.result.transport_document.container_numbers == []
    assert outcome.result.transport_document.flight.normalized_value == "VN001"


def pdf_source(pages):
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
    path = settings.upload_root / "SHIP-TRANSPORT" / "DOC-PDF" / "original.pdf"
    path.parent.mkdir(parents=True, exist_ok=True)
    writer = PdfWriter()
    for text in pages:
        page = writer.add_blank_page(width=612, height=792)
        font = DictionaryObject({NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"),
                                 NameObject("/BaseFont"): NameObject("/Helvetica")})
        page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): DictionaryObject({NameObject("/F1"): writer._add_object(font)})})
        stream = DecodedStreamObject()
        lines = [line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)") for line in text.splitlines()]
        stream.set_data(("BT /F1 12 Tf 14 TL 72 720 Td " + " T* ".join(f"({line}) Tj" for line in lines) + " ET").encode("ascii"))
        page[NameObject("/Contents")] = writer._add_object(stream)
    with path.open("wb") as handle:
        writer.write(handle)
    raw = path.read_bytes()
    item = SourceDocument(document_id="DOC-PDF", shipment_id="SHIP-TRANSPORT", original_filename="synthetic.pdf",
        file_type="pdf", mime_type="application/pdf", file_hash=sha256(raw).hexdigest(), file_size=len(raw), stored_path=str(path.resolve()),
        upload_time=datetime.now(timezone.utc), processing_status=ProcessingStatus.CLASSIFIED,
        detected_document_type="BILL_OF_LADING", classification_confidence=0.9)
    repo = SourceDocumentRepository()
    repo.create(item)
    return repo, item, raw


def test_real_two_page_native_pdf_uses_physical_page_and_zero_vision():
    from customs_ai.application.transport_extraction import TransportExtractionService
    repo, item, raw = pdf_source(["BILL OF LADING\nSHIPPER: Source Party", "BILL OF LADING\nB/L NO: 000009Ab\nGROSS WEIGHT: 113.00\nSEAL NO: 000001"])
    class ForbiddenVision:
        calls = 0
        def resolve_document(self, *args):
            self.calls += 1
            raise AssertionError("Native PDF must not invoke vision")
    vision = ForbiddenVision()
    outcome = TransportExtractionService(repo, vision_service=vision).extract_transport_document(item.document_id)
    assert outcome.persisted and outcome.result.status == ExtractionStatus.EXTRACTED
    assert outcome.result.transport_document.document_number.page == 2
    assert outcome.result.transport_document.shipper.name.page == 1
    assert outcome.result.transport_document.document_number.bounding_box is None
    assert vision.calls == 0
    assert open(item.stored_path, "rb").read() == raw


@pytest.mark.parametrize("road_heading", [
    "TRUCK WAYBILL NO: QA-ROAD-000001",
    "SHIPPER: Synthetic Party TRUCK WAYBILL NO: QA-ROAD-000001",
])
def test_truck_waybill_with_sea_bill_heading_is_not_classified_or_saved_as_a_bill(road_heading):
    from customs_ai.application.parsing import DocumentParsingService
    from customs_ai.classification.config import load_classification_config
    from customs_ai.classification.deterministic import DeterministicClassifier
    from customs_ai.classification.enums import DocumentType

    repo, item, _ = pdf_source([
        f"{road_heading}\nBILL OF LADING\nB/L NO: 000001\n"
        "SHIPPER: Synthetic\nGROSS WEIGHT: 113.00"
    ])
    parsed = DocumentParsingService(repo).parse_document_readonly(item.document_id)
    classification = DeterministicClassifier(load_classification_config()).classify(parsed)
    outcome = build_transport_extraction_service(repo).extract_transport_document(item.document_id)

    # The fixture intentionally starts with legacy metadata saying B/L.
    assert not outcome.persisted
    assert outcome.result.status == ExtractionStatus.NEEDS_REVIEW
    assert any(issue.code == "TRANSPORT_KIND_NOT_AUTHORIZED" for issue in outcome.result.issues)
    assert DocumentExtractionRepository().list_history(item.document_id) == []
    assert classification.document_type == DocumentType.UNKNOWN


@pytest.mark.parametrize("title", ["RAIL CONSIGNMENT NOTE", "MULTIMODAL TRANSPORT DOCUMENT"])
def test_other_transport_mode_with_bill_heading_is_not_authorized(title):
    from customs_ai.application.composition import build_classification_service
    from customs_ai.classification.enums import DocumentType

    repo, item, _ = pdf_source([
        f"{title}\nBILL OF LADING\nB/L NO: 000001\nSHIPPER: Synthetic\nGROSS WEIGHT: 113.00"
    ])
    outcome = build_transport_extraction_service(repo).extract_transport_document(item.document_id)
    assert not outcome.persisted
    assert any(issue.code == "TRANSPORT_KIND_NOT_AUTHORIZED" for issue in outcome.result.issues)
    assert build_classification_service(repo).classify_document(item.document_id).document_type == DocumentType.UNKNOWN


def test_real_bill_still_extracts_when_description_mentions_a_truck():
    repo, item, _ = pdf_source([
        "BILL OF LADING\nB/L NO: 000001\nSHIPPER: Synthetic\n"
        "DESCRIPTION OF GOODS: TRUCK SPARE PARTS\nREMARKS: Retain TRUCK WAYBILL NO: QA-RELATED"
    ])
    outcome = build_transport_extraction_service(repo).extract_transport_document(item.document_id)
    assert outcome.persisted and outcome.result.status == ExtractionStatus.EXTRACTED


def test_unusable_pdf_is_reviewable_without_fabricated_values():
    repo, item, _ = pdf_source([""])
    outcome = build_transport_extraction_service(repo).extract_transport_document(item.document_id)
    assert outcome.persisted and outcome.result.status == ExtractionStatus.NEEDS_REVIEW
    assert outcome.result.transport_document.document_number is None
    assert any(i.code == "UNSAFE_VISUAL_DOCUMENT" for i in outcome.result.issues)


def test_commit_abort_rolls_back_attempt_and_source_metadata():
    from customs_ai.repositories.database import get_connection
    repo, item, _ = source([["BILL OF LADING"], ["B/L NO", "000001"]])
    before = repo.get_by_document_id(item.document_id)
    connection = get_connection()
    try:
        connection.execute("CREATE TRIGGER refuse_transport BEFORE INSERT ON document_extractions BEGIN SELECT RAISE(ABORT, 'synthetic failure'); END;")
        connection.commit()
    finally:
        connection.close()
    outcome = build_transport_extraction_service(repo).extract_transport_document(item.document_id)
    assert not outcome.persisted and outcome.result.status == ExtractionStatus.FAILED
    assert DocumentExtractionRepository().list_history(item.document_id) == []
    assert repo.get_by_document_id(item.document_id) == before


def test_injected_wrong_role_output_is_failed_history_without_replacing_active():
    from customs_ai.application.transport_extraction import TransportExtractionService
    from customs_ai.extraction.transport_headers import DeterministicTransportHeaderExtractor
    repo, item, _ = source([["BILL OF LADING"], ["B/L NO", "000001"], ["SHIPPER", "Source Party"]])
    original = build_transport_extraction_service(repo).extract_transport_document(item.document_id)
    assert original.persisted
    class WrongRole:
        def extract(self, document):
            result = DeterministicTransportHeaderExtractor().extract(document)
            result.transport_document.shipper.name.normalized_value = "Invented role"
            return result
    outcome = TransportExtractionService(repo, header_extractor=WrongRole()).extract_transport_document(
        item.document_id, expected_active_extraction_id=original.record.extraction_id)
    assert outcome.persisted and outcome.result.status == ExtractionStatus.FAILED
    assert not outcome.record.is_active
    assert DocumentExtractionRepository().get_active(item.document_id).extraction_id == original.record.extraction_id
    assert len(DocumentExtractionRepository().list_history(item.document_id)) == 2


def test_source_mutation_during_processing_refuses_without_save():
    from customs_ai.application.parsing import DocumentParsingService
    from customs_ai.application.transport_extraction import TransportExtractionService
    repo, item, _ = source([["BILL OF LADING"], ["B/L NO", "000001"]])
    class MutatingParser:
        def parse_document_readonly(self, document_id):
            parsed = DocumentParsingService(repo).parse_document_readonly(document_id)
            with open(item.stored_path, "ab") as handle:
                handle.write(b"changed")
            return parsed
    outcome = TransportExtractionService(repo, parsing_service=MutatingParser()).extract_transport_document(item.document_id)
    assert not outcome.persisted
    assert any(i.code == "SOURCE_CHANGED_DURING_EXTRACTION" for i in outcome.result.issues)
    assert DocumentExtractionRepository().list_history(item.document_id) == []


def test_transport_v3_coexists_with_untouched_invoice_v1_and_packing_v2_records():
    from customs_ai.domain.enums import ValueOrigin
    from customs_ai.domain.schema import CanonicalField, Invoice, PackingList
    from customs_ai.extraction.models import InvoiceHeaderExtractionResult
    from customs_ai.extraction.packing_models import PackingListHeaderExtractionResult
    from customs_ai.repositories.extraction_models import ExtractionAttempt
    storage = DocumentExtractionRepository()
    old = []
    for doc_id, kind, model, field_name, result_model, key in [
        ("DOC-INVOICE", "COMMERCIAL_INVOICE", Invoice, "invoice_number", InvoiceHeaderExtractionResult, "invoice"),
        ("DOC-PACK", "PACKING_LIST", PackingList, "packing_list_number", PackingListHeaderExtractionResult, "packing_list"),
    ]:
        repo, item, _ = source([[kind], [field_name, "000001"]], kind, doc_id)
        field = CanonicalField(origin=ValueOrigin.EXTRACTED, source_document_id=doc_id, raw_value="000001", normalized_value="000001", sheet="Sheet", cell="B2")
        result = result_model(**{key: model(**{field_name: field}), "status": ExtractionStatus.EXTRACTED})
        record = storage.save_attempt(ExtractionAttempt(document_id=doc_id, source_file_hash=item.file_hash,
            expected_processing_status=item.processing_status, result=result))
        old.append(record)
    repo, item, _ = source([["BILL OF LADING"], ["B/L NO", "000001"]])
    outcome = build_transport_extraction_service(repo).extract_transport_document(item.document_id)
    assert outcome.persisted
    assert [json.loads(serialize_result(storage.get_by_extraction_id(r.extraction_id).result))["format_version"] for r in old] == [1, 2]
    assert [storage.get_by_extraction_id(r.extraction_id) for r in old] == old
